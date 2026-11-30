"""Set up a Track Tools road and seed or refresh its PMR gameplay guides."""

import argparse
from collections import Counter, defaultdict
from hashlib import file_digest
import os
from pathlib import Path
from shutil import copy2
import sys
from uuid import uuid4

import bpy
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree
import numpy as np


TRACK_GUIDE_LIFT = 0.95
LIDAR_SAMPLER = "Sample LiDAR Road Heights"
PIT_CONFORM = "Conform Pit to Track"
TERRAIN_CONFORM = "Conform Terrain to Road"
TERRAIN_DRAPE = "Terrain drape"
TERRAIN_ROADS = "pmr_terrain_roads"
BLENDER_GUIDES = "pmr_blender_guides"
PATH_NAMES = ("centre_spline", "left_spline", "right_spline")
TIMING_NAMES = ("start_finish", "sector_1", "sector_2")


def fingerprint(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").digest()


def remap_material_paths(source_dir, destination_dir):
    # Blender remaps Image paths and library references itself. Exporter paths
    # stored as material custom properties are plain strings, so handle them here.
    for material in bpy.data.materials:
        if material.library is not None:
            continue
        for key, value in material.items():
            if key not in {"customShader", "customMappings"} and not key.startswith("customTexture_"):
                continue
            if not isinstance(value, str) or not value or value.startswith("$"):
                continue
            blender_relative = value.startswith("//")
            path = Path(value[2:] if blender_relative else value)
            if path.is_absolute() or not path.suffix:
                continue
            absolute = (source_dir / path).resolve()
            try:
                relative = Path(os.path.relpath(absolute, destination_dir)).as_posix()
            except ValueError:
                material[key] = absolute.as_posix()
            else:
                material[key] = "//" + relative if blender_relative else relative


def save_scene(source, destination, original=None):
    token = uuid4().hex[:12]
    staged = destination.with_name(f".{destination.stem}-{token}.blend")
    different_directory = source.parent != destination.parent
    if different_directory:
        remap_material_paths(source.parent, destination.parent)
    try:
        saved = bpy.ops.wm.save_as_mainfile(filepath=str(staged), copy=True,
                                            relative_remap=different_directory)
        if saved != {"FINISHED"} or not staged.is_file() or not staged.stat().st_size:
            raise OSError(f"Blender did not save {destination}.")
        if destination == source:
            if fingerprint(source) != original:
                raise ValueError(f"{source} changed while Blender was running. Retry on the latest save.")
            backup = source.with_name(f"{source.stem}.backup-{token}.blend")
            copy2(source, backup)
            if fingerprint(backup) != original or fingerprint(source) != original:
                raise ValueError(f"{source} changed before replacement. Previous copy at {backup}.")
            staged.replace(source)
            print(f"Previous save: {backup}")
        else:
            if destination.exists() or destination.is_symlink():
                raise FileExistsError(destination)
            staged.rename(destination)
        print(f"Saved {destination}")
    finally:
        staged.unlink(missing_ok=True)


def stations(points):
    return np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]


def interpolate(points, distances, at):
    return np.stack([np.interp(at, distances, axis) for axis in points.T], axis=-1)


def fit_survey(survey, centre):
    def sample(loop):
        points = np.vstack((loop, loop[0]))[:, :2]
        distance = stations(points)
        return interpolate(points, distance, np.arange(0, distance[-1], 3))

    old, current = sample(survey), sample(centre)
    mean = old.mean(axis=0)
    a = old - mean
    matrix = np.eye(2)
    offset = current.mean(axis=0) - mean
    for _ in range(30):
        distances = np.sum((old[:, None, :] @ matrix + offset - current[None, :, :]) ** 2, axis=2)
        matches = current[distances.argmin(axis=1)]
        b = matches - matches.mean(axis=0)
        u, _, v = np.linalg.svd(a.T @ b)
        rotation = u @ np.diag([1, np.linalg.det(u @ v)]) @ v
        matrix = rotation * (np.sum((a @ rotation) * b) / np.sum(a * a))
        offset = matches.mean(axis=0) - mean @ matrix
    error = np.sqrt(distances.min(axis=1))
    if np.percentile(error, 95) > 3:
        raise ValueError("The surveyed GP circuit does not line up with this Blender road.")
    print(f"Aligned the pit survey to the Blender road (95th percentile: {np.percentile(error, 95):.2f} m).")
    return lambda points: np.asarray(points) @ matrix + offset


def road_edges(road, depsgraph):
    evaluated = road.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        positions = np.asarray([evaluated.matrix_world @ v.co for v in mesh.vertices])
        counts = Counter()
        face_neighbours = defaultdict(set)
        for face in mesh.polygons:
            vertices = tuple(face.vertices)
            if len(vertices) != 4:
                raise ValueError("Expected the evaluated Track Tools road to be a continuous quad strip.")
            counts.update(face.edge_keys)
            for i, vertex in enumerate(vertices):
                previous, following = vertices[i - 1], vertices[(i + 1) % 4]
                face_neighbours[vertex, previous].add(following)
                face_neighbours[vertex, following].add(previous)
    finally:
        evaluated.to_mesh_clear()
    neighbours = defaultdict(list)
    connected = defaultdict(set)
    for (a, b), count in counts.items():
        connected[a].add(b)
        connected[b].add(a)
        if count == 1:
            neighbours[a].append(b)
            neighbours[b].append(a)
    if not neighbours or any(len(items) != 2 for items in neighbours.values()):
        raise ValueError("Expected two continuous boundaries on the Track Tools road.")
    remaining = set(neighbours)
    loops = []
    while remaining:
        first = min(remaining)
        loop = [first]
        at = neighbours[first][0]
        while at != first:
            following = next(i for i in neighbours[at] if i != loop[-1])
            loop.append(at)
            at = following
        remaining.difference_update(loop)
        points = positions[loop]
        area = np.cross(points[:, :2], np.roll(points[:, :2], -1, axis=0)).sum()
        loops.append(loop if area > 0 else loop[::-1])
    if len(loops) != 2 or len(loops[0]) != len(loops[1]):
        raise ValueError("Expected a continuous road with matching left and right boundaries.")
    first_edge, second_edge = loops
    opposite = set(second_edge)
    pairs = []
    # Follow each row across the quads to find the matching edge vertex.
    # Geometric proximity can pair the wrong stations when road width varies.
    for start in first_edge:
        across = connected[start].difference(neighbours[start])
        if len(across) != 1:
            raise ValueError("Could not locate a unique cross-section on the Track Tools road.")
        previous, vertex = start, next(iter(across))
        visited = {start}
        while vertex not in opposite:
            if vertex in visited or vertex in neighbours:
                raise ValueError("A Track Tools road cross-section does not reach the opposite edge.")
            visited.add(vertex)
            across = connected[vertex].difference(face_neighbours[vertex, previous], (previous,))
            if len(across) != 1:
                raise ValueError("A Track Tools road cross-section branches across the mesh.")
            previous, vertex = vertex, next(iter(across))
        pairs.append(vertex)
    if set(pairs) != opposite or any(b not in neighbours[a] for a, b in zip(pairs, pairs[1:] + pairs[:1])):
        raise ValueError("The two Track Tools road boundaries do not pair in order.")
    left, right = positions[first_edge], positions[pairs]
    centre = (left + right) / 2
    direction = np.roll(centre[:, :2], -1, axis=0) - centre[:, :2]
    if np.median(np.cross(direction, left[:, :2] - centre[:, :2])) < 0:
        left, right = right, left
    return centre, left, right


def linked_collection(parent, name):
    group = bpy.data.collections.new(name)
    parent.children.link(group)
    return group


def set_curve(obj, points, cyclic):
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    obj.data.splines.clear()
    spline = obj.data.splines.new("POLY")
    spline.use_cyclic_u = cyclic
    spline.points.add(len(points) - 1)
    to_local = obj.matrix_world.inverted()
    for point, xyz in zip(spline.points, points):
        point.co = (*(to_local @ Vector(xyz)), 1)


def add_curve(group, name, points, cyclic):
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions = "3D"
    obj = bpy.data.objects.new(name, data)
    obj.show_in_front = True
    group.objects.link(obj)
    set_curve(obj, points, cyclic)


def add_empty(group, name, point, heading, size=1.5):
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "ARROWS"
    obj.empty_display_size = size
    obj.show_in_front = True
    obj.location = point
    obj.rotation_euler.z = np.arctan2(heading[1], heading[0])
    group.objects.link(obj)


def node_modifiers(obj, group_name):
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group
            and m.node_group.name.partition(".")[0] == group_name]


def modifier_input(modifier, name, *, required=True):
    for item in modifier.node_group.interface.items_tree:
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name.lower() == name.lower():
            return item.identifier
    if required:
        raise ValueError(f"{modifier.name} needs the {name!r} input.")


def new_lidar_sampler():
    group = bpy.data.node_groups.new(LIDAR_SAMPLER, "GeometryNodeTree")
    group.is_modifier = True
    group.description = "Sample survey elevations after curve subdivision and before ROAD_SIMPLE smoothing."
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    survey = group.interface.new_socket(name="LiDAR Surface", in_out="INPUT", socket_type="NodeSocketObject")
    survey.description = "Original survey mesh from the terrain_source collection."
    spacing = group.interface.new_socket(name="Sample Spacing", in_out="INPUT", socket_type="NodeSocketFloat")
    spacing.description = "Distance between survey elevation samples along the road curve."
    spacing.subtype = "DISTANCE"
    spacing.default_value = 1.0
    spacing.min_value = 0.25
    spacing.max_value = 50.0
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    def node(type_name, x, y, label=""):
        item = group.nodes.new(type_name)
        item.label = label
        item.location = (x, y)
        item.width = 170
        return item

    def link(source, output, target, socket):
        group.links.new(source.outputs[output], target.inputs[socket])

    inputs = node("NodeGroupInput", 0, 390)
    resample = node("GeometryNodeResampleCurve", 320, 390, "Sample along the shaped curve")
    resample.mode = "LENGTH"
    link(inputs, "Geometry", resample, "Curve")
    link(inputs, "Sample Spacing", resample, "Length")

    target = node("GeometryNodeObjectInfo", 570, 140, "Original survey in road coordinates")
    target.transform_space = "RELATIVE"
    link(inputs, "LiDAR Surface", target, "Object")

    # The curve object is tilted. Transform the world vertical into its local coordinates.
    self_object = node("GeometryNodeSelfObject", -230, -380, "Road object")
    transform = node("GeometryNodeObjectInfo", 0, -380, "Road transform")
    transform.transform_space = "ORIGINAL"
    link(self_object, "Self Object", transform, "Object")
    inverse = node("FunctionNodeInvertMatrix", 220, -380, "World to road coordinates")
    link(transform, "Transform", inverse, "Matrix")
    up = node("FunctionNodeTransformDirection", 430, -380, "World up in road coordinates")
    up.inputs["Direction"].default_value = (0, 0, 1)
    link(inverse, "Matrix", up, "Transform")

    def scale_up(factor, x, y, label):
        scaled = node("ShaderNodeVectorMath", x, y, label)
        scaled.operation = "SCALE"
        scaled.inputs["Scale"].default_value = factor
        link(up, "Direction", scaled, 0)
        return scaled

    above = scale_up(20, 650, -380, "Start 20 m above the road")
    down = scale_up(-1, 870, -415, "Cast vertically down")
    clearance = scale_up(0.035, 1090, -390, "35 mm above the survey")
    position = node("GeometryNodeInputPosition", 650, -195)
    origin = node("ShaderNodeVectorMath", 870, -200, "Ray start")
    origin.operation = "ADD"
    link(position, "Position", origin, 0)
    link(above, "Vector", origin, 1)

    ray = node("GeometryNodeRaycast", 1090, 145, "Read the LiDAR elevation")
    ray.inputs["Ray Length"].default_value = 60
    link(target, "Geometry", ray, "Target Geometry")
    link(origin, "Vector", ray, "Source Position")
    link(down, "Vector", ray, "Ray Direction")

    height = node("GeometryNodeSetPosition", 1330, 390, "Set elevation where the survey is present")
    link(resample, "Curve", height, "Geometry")
    link(ray, "Is Hit", height, "Selection")
    link(ray, "Hit Position", height, "Position")
    link(clearance, "Vector", height, "Offset")
    output = node("NodeGroupOutput", 1570, 390)
    link(height, "Geometry", output, "Geometry")
    return group


def setup_lidar_road(road, survey, *, preserve_smoothing=False):
    subdivide = node_modifiers(road, "SUBD_CURVE")
    surface = node_modifiers(road, "ROAD_SIMPLE")
    if len(subdivide) != 1 or len(surface) != 1:
        raise ValueError("LiDAR setup needs one SUBD_CURVE and one ROAD_SIMPLE modifier on the road.")
    subdivision, = subdivide
    profile, = surface
    profile_index = road.modifiers.find(profile.name)
    if road.modifiers.find(subdivision.name) >= profile_index:
        raise ValueError("Put SUBD_CURVE before ROAD_SIMPLE on the road.")
    for modifier in road.modifiers:
        if modifier.type == "SHRINKWRAP" and (modifier.show_viewport or modifier.show_render):
            raise ValueError(f"Disable {road.name}'s Shrinkwrap modifier before setting up LiDAR sampling.")
    smoothing = modifier_input(profile, "Z smooth curve")
    target = modifier_input(profile, "shrinkwrap target")

    samplers = node_modifiers(road, LIDAR_SAMPLER)
    if len(samplers) > 1:
        raise ValueError("Keep one Sample LiDAR Road Heights modifier on the road.")
    if samplers:
        sampler, = samplers
    else:
        sampler = road.modifiers.new(LIDAR_SAMPLER, "NODES")
        sampler.node_group = bpy.data.node_groups.get(LIDAR_SAMPLER) or new_lidar_sampler()
        if not preserve_smoothing or not profile.get(smoothing, 0):
            profile[smoothing] = 6
    spacing = modifier_input(sampler, "Sample Spacing")
    sampler[modifier_input(sampler, "LiDAR Surface")] = survey
    sampler.show_viewport = sampler.show_render = True
    profile[target] = None
    sampler_index = road.modifiers.find(sampler.name)
    destination = profile_index - 1 if sampler_index < profile_index else profile_index
    if sampler_index != destination:
        road.modifiers.move(sampler_index, destination)

    road.update_tag()
    print(f"Configured {road.name} LiDAR sampling at {sampler[spacing]:g} m with {profile[smoothing]} smoothing passes.")
    return profile


def setup_pit_merge(pit, profile, road, conform):
    # Each surface samples the original survey. The pit can then meet the
    # evaluated GP edge before the terrain is cut around both surfaces.
    merge = pit.modifiers.get(PIT_CONFORM)
    if merge is None:
        merge = pit.modifiers.new(PIT_CONFORM, "NODES")
    if merge.type != "NODES":
        raise ValueError(f"{pit.name} needs a Geometry Nodes modifier for {PIT_CONFORM}.")
    merge.node_group = conform.node_group
    settings = {"mode": 0, "road object": road, "road collection": None,
                "flatten min": 0.25, "flatten max": 2.0}
    for name, value in settings.items():
        merge[modifier_input(merge, name)] = value
    merge.show_viewport = merge.show_render = True
    index = pit.modifiers.find(merge.name)
    surface = pit.modifiers.find(profile.name)
    destination = surface if index < surface else surface + 1
    if index != destination:
        pit.modifiers.move(index, destination)

    # Reuse the library's UV and vertex-colour preparation and keep the
    # material selected in ROAD_SIMPLE.
    channels = bpy.data.node_groups.get("PMR Terrain Mesh Attributes")
    if channels is not None and not any(
        modifier.type == "NODES" and modifier.node_group and (
            modifier.node_group == channels or
            any(node.type == "GROUP" and node.node_tree == channels for node in modifier.node_group.nodes)
        )
        for modifier in pit.modifiers
    ):
        attributes = pit.modifiers.new("Prepare PMR Surface Attributes", "NODES")
        attributes.node_group = channels
    pit.update_tag()


def survey_mesh(scene, terrain, *, required=True):
    source = scene.collection.children.get("terrain_source")
    if source is None and not required:
        return terrain
    meshes = [obj for obj in source.objects if obj.type == "MESH" and obj != terrain] if source else []
    if len(meshes) != 1:
        raise ValueError("Terrain setup needs one original survey mesh in terrain_source.")
    return meshes[0]


def setup_lidar_profile(scene, road, terrain, pit=None):
    survey = survey_mesh(scene, terrain)

    conform = terrain.modifiers.get(TERRAIN_CONFORM)
    if conform is None or conform.type != "NODES" or conform.node_group is None:
        raise ValueError("LiDAR setup needs the terrain's Conform Terrain to Road modifier.")
    boolean = conform.node_group.nodes.get("Mesh Boolean")
    if boolean is None or boolean.bl_idname != "GeometryNodeMeshBoolean":
        raise ValueError("Conform Terrain to Road needs its Mesh Boolean node for the road cutout.")

    drape = road.modifiers.get(TERRAIN_DRAPE)
    if drape is not None and drape.type == "SHRINKWRAP":
        drape.show_viewport = drape.show_render = False
    setup_lidar_road(road, survey)
    collection_input = modifier_input(conform, "road collection", required=pit is not None)
    roads = conform.get(collection_input) if collection_input else None
    managed = roads is not None and roads.get(TERRAIN_ROADS)
    use_self_intersection = pit is not None
    check_intersection = use_self_intersection or managed
    remove_uvs_name = "Remove Road Cutter UVs"
    needs_uv_removal = pit is not None and conform.node_group.nodes.get(remove_uvs_name) is None
    if boolean.solver != "EXACT" or (
        check_intersection and boolean.inputs["Self Intersection"].default_value != use_self_intersection
    ) or needs_uv_removal:
        if conform.node_group.users > 1:
            conform.node_group = conform.node_group.copy()
            boolean = conform.node_group.nodes[boolean.name]
        boolean.solver = "EXACT"
        if check_intersection:
            boolean.inputs["Self Intersection"].default_value = use_self_intersection
        if needs_uv_removal:
            group = conform.node_group
            cutter = boolean.inputs["Mesh 2"]
            if len(cutter.links) != 1:
                raise ValueError("Connect the road cutter to Mesh 2 in Conform Terrain to Road.")
            output = cutter.links[0].from_socket
            group.links.remove(cutter.links[0])
            remove_uvs = group.nodes.new("GeometryNodeRemoveAttribute")
            remove_uvs.name = remove_uvs.label = remove_uvs_name
            remove_uvs.location = boolean.location + Vector((-190, -200))
            remove_uvs.pattern_mode = "WILDCARD"
            remove_uvs.inputs["Name"].default_value = "UVMap*"
            group.links.new(output, remove_uvs.inputs["Geometry"])
            group.links.new(remove_uvs.outputs["Geometry"], cutter)
    if pit is not None:
        for modifier in pit.modifiers:
            if modifier.type == "SHRINKWRAP":
                modifier.show_viewport = modifier.show_render = False
        for modifier in node_modifiers(pit, "SNAP_TO"):
            modifier.show_viewport = modifier.show_render = False
        profile = setup_lidar_road(pit, survey, preserve_smoothing=True)
        setup_pit_merge(pit, profile, road, conform)
        if not managed:
            roads = bpy.data.collections.new("PMR Terrain Roads")
            roads[TERRAIN_ROADS] = True
        for obj in list(roads.objects):
            if obj not in (road, pit):
                roads.objects.unlink(obj)
        for obj in (road, pit):
            if roads.objects.get(obj.name) is None:
                roads.objects.link(obj)
        conform[collection_input] = roads
        conform[modifier_input(conform, "road object")] = None
        conform[modifier_input(conform, "mode")] = 1
        print(f"Configured {pit.name} to meet the GP road and included both in the terrain cutout.")
    elif managed:
        conform[collection_input] = None
        conform[modifier_input(conform, "road object")] = road
        conform[modifier_input(conform, "mode")] = 0
    conform.show_viewport = conform.show_render = True
    terrain.update_tag()


def setup_terrain_drape(road, terrain, *, configure, offset=0.05, drape=None):
    if drape is None:
        drape = next((modifier for modifier in road.modifiers if modifier.type == "SHRINKWRAP"), None)
    if configure or drape is None or drape.target is None:
        if drape is None:
            drape = road.modifiers.new(TERRAIN_DRAPE, "SHRINKWRAP")
        drape.target = terrain
        drape.wrap_method = "PROJECT"
        drape.wrap_mode = "ABOVE_SURFACE"
        drape.use_project_x = drape.use_project_y = False
        drape.use_project_z = drape.use_positive_direction = drape.use_negative_direction = True
        drape.offset = offset


def setup_shrinkwrap_profile(scene, road, terrain, pit=None):
    conform = terrain.modifiers.get(TERRAIN_CONFORM)
    ground = survey_mesh(scene, terrain, required=conform is not None)
    if conform is not None:
        # The modifier can retain depsgraph relations even while disabled.
        conform.show_viewport = conform.show_render = False
        terrain.update_tag()
    if pit is not None:
        merge = pit.modifiers.get(PIT_CONFORM)
        if merge is not None:
            merge.show_viewport = merge.show_render = False

    surfaces = ((road, 0.05), (pit, 0.025)) if pit is not None else ((road, 0.05),)
    for obj, offset in surfaces:
        for modifier in node_modifiers(obj, LIDAR_SAMPLER):
            modifier.show_viewport = modifier.show_render = False
        for profile in node_modifiers(obj, "ROAD_SIMPLE"):
            profile[modifier_input(profile, "shrinkwrap target")] = None

        # The lower pit offset helps the GP pavement stay visible where the
        # untrimmed strips overlap. Both project onto the same uncut terrain.
        drape = obj.modifiers.get(TERRAIN_DRAPE)
        if drape is None:
            drape = obj.modifiers.new(TERRAIN_DRAPE, "SHRINKWRAP")
        elif drape.type != "SHRINKWRAP":
            raise ValueError(f"{obj.name}: {TERRAIN_DRAPE!r} must be a Shrinkwrap modifier.")
        for modifier in obj.modifiers:
            if modifier.type == "SHRINKWRAP":
                modifier.show_viewport = modifier.show_render = modifier == drape
        setup_terrain_drape(obj, ground, configure=True, offset=offset, drape=drape)
        obj.update_tag()
        print(f"Set up {obj.name} with a {offset * 100:g} cm Shrinkwrap offset on the uncut terrain.")


def set_road_width(road, args):
    if args.width is None and not args.survey_widths:
        return
    modifiers = node_modifiers(road, "ROAD_SIMPLE")
    if len(modifiers) != 1:
        raise ValueError("Width adjustment needs one ROAD_SIMPLE modifier on the GP curve.")
    modifier, = modifiers
    width_socket = modifier_input(modifier, "road width")
    if args.width is not None:
        if not np.isfinite(args.width) or args.width <= 0:
            raise ValueError("Use a positive road width in metres.")
        modifier[width_socket] = args.width
        road.update_tag()
        return

    splines = road.data.splines
    if len(splines) != 1 or splines[0].type != "POLY" or not splines[0].use_cyclic_u:
        raise ValueError("Applying the GP width survey needs one closed Poly Track Tools curve.")
    points = splines[0].points
    control = np.asarray([tuple(road.matrix_world @ p.co.to_3d())[:2] for p in points])
    place = fit_survey(np.loadtxt(args.survey), control)
    with np.load(args.pit_cache) as cache:
        edges = [place(cache[key]) for key in ("left_edge", "right_edge")]

    def offset(point, normal, edge, side):
        delta = edge - point
        segments = np.diff(edge, axis=0)
        divisor = np.cross(normal, segments)
        eligible = abs(divisor) > 1e-8
        divisor = divisor[eligible]
        u = np.cross(delta[:-1][eligible], normal) / divisor
        t = np.cross(delta[:-1][eligible], segments[eligible]) / divisor
        hits = abs(t[(0 <= u) & (u <= 1) & (side * t > 0)])
        if not len(hits):
            raise ValueError(f"Could not measure a surveyed road edge at {point}.")
        return float(hits.min())

    widths = []
    directions = np.roll(control, -1, axis=0) - np.roll(control, 1, axis=0)
    area = np.cross(control, np.roll(control, -1, axis=0)).sum()
    for point, direction in zip(control, directions):
        normal = (1 if area > 0 else -1) * np.array([-direction[1], direction[0]]) / np.linalg.norm(direction)
        widths.append(offset(point, normal, edges[0], 1) + offset(point, normal, edges[1], -1))
    base_width = float(modifier[width_socket])
    if base_width <= 0 or min(widths) < 4 or max(widths) > 30:
        raise ValueError(f"Survey width fit is out of range ({min(widths):.1f} to {max(widths):.1f} m).")
    points.foreach_set("radius", [width / base_width for width in widths])
    road.data.update_tag()
    print(f"Applied surveyed cross-sections at {len(widths)} controls ({min(widths):.1f}–{max(widths):.1f} m).")


def seed_track_guides(scene, edges, timing):
    centre = edges[0]
    timing_index = np.linalg.norm(centre[:, :2] - timing, axis=1).argmin()
    wrapped = np.roll(centre, -int(timing_index), axis=0)
    timing_distances = stations(np.vstack((wrapped, wrapped[0])))
    length = timing_distances[-1]
    seam_distance = min(24, length / 12)
    seam = (timing_index + int(np.searchsorted(timing_distances, length - seam_distance))) % len(centre)
    paths = [np.roll(path, -seam, axis=0) for path in edges]
    paths = [np.vstack((path, path[0])) for path in paths]
    distance = stations(paths[0])
    timing_station = distance[np.linalg.norm(paths[0][:, :2] - timing, axis=1).argmin()]

    root = linked_collection(scene.collection, "pmr_gameplay")
    track = linked_collection(root, "track_spline")
    for name in ("pit_spline", "grids", "pits"):
        linked_collection(root, name)
    for name, path in zip(PATH_NAMES, paths):
        positions = path[:-1].copy()
        positions[:, 2] += TRACK_GUIDE_LIFT
        add_curve(track, f"track_{name}", positions, True)
    for name, station in zip(TIMING_NAMES, (timing_station, timing_station + length / 3,
                                            timing_station + 2 * length / 3)):
        position = interpolate(paths[0], distance, station)
        add_empty(track, name, (*position[:2], position[2] + TRACK_GUIDE_LIFT), (1, 0), 3)
    return root, paths, timing_station, length


def seed_blender_guides(scene, road, edges):
    timing = edges[0][0, :2]
    if road.type == "CURVE" and len(road.data.splines) == 1:
        spline = road.data.splines[0]
        points = spline.bezier_points if spline.type == "BEZIER" else spline.points
        if spline.use_cyclic_u and len(points) >= 3:
            xy = np.asarray([tuple(road.matrix_world @ point.co.to_3d())[:2] for point in points])
            timing = xy[0]
            if np.cross(xy, np.roll(xy, -1, axis=0)).sum() < 0:
                edges = [edges[0][::-1], edges[2][::-1], edges[1][::-1]]
    root, _, _, _ = seed_track_guides(scene, edges, timing)
    root[BLENDER_GUIDES] = True
    print("Created GP splines with provisional timing markers. Check start_finish and both sectors in Blender.")
    return root


def prepare_blender_pits(root, lift, width):
    from export_pmr_gameplay import closest_station, curve_points

    pit = root.children["pit_spline"]
    stalls = root.children["pits"].objects
    required = ["pit_centre_spline", "pit_entry", "pit_exit"]
    if width is None:
        required.extend(("pit_left_spline", "pit_right_spline"))
    missing = [name for name in required if pit.objects.get(name) is None]
    if not stalls:
        missing.append("at least one pit stall Empty in pits")
    if missing:
        print("GP guides are ready. Before building, add " + ", ".join(missing) + " and refresh again.")
        return False

    centre_obj = pit.objects["pit_centre_spline"]
    centre = np.asarray(curve_points(centre_obj, False))
    paths = [centre]
    if width is None:
        paths.extend(np.asarray(curve_points(pit.objects[f"pit_{name}"], False)) for name in PATH_NAMES[1:])
    else:
        # Offset each open segment along its normal and intersect the offsets at bends.
        tangents = np.diff(centre[:, :2], axis=0)
        lengths = np.linalg.norm(tangents, axis=1)
        if (lengths < 0.01).any():
            raise ValueError("Draw the pit centre spline with distinct XY points.")
        tangents /= lengths[:, None]
        normals = tangents[:, [1, 0]] * [-1, 1]
        den = 1 + np.sum(normals[:-1] * normals[1:], axis=1)
        if (den < 0.25).any():
            raise ValueError("Smooth the sharp turn in the pit centre spline before generating its edges.")
        directions = np.vstack((normals[0], (normals[:-1] + normals[1:]) / den[:, None], normals[-1]))
        paths.extend(centre[:, :2] + side * width / 2 * directions for side in (1, -1))

    elevated = [[lift(point[:2], TRACK_GUIDE_LIFT) for point in path] for path in paths]
    for name, positions in zip(PATH_NAMES, elevated):
        obj = pit.objects.get(f"pit_{name}")
        if obj is None:
            add_curve(pit, f"pit_{name}", positions, False)
        else:
            set_curve(obj, positions, False)
    elevated_centre = elevated[0]
    centre_points = np.asarray(elevated_centre)
    distance = stations(centre_points)
    for name in ("pit_entry", "pit_exit"):
        obj = pit.objects[name]
        if obj.type != "EMPTY":
            raise ValueError(f"{name} must be an Empty.")
        transform = obj.matrix_world.copy()
        gap, at = closest_station(elevated_centre, transform.translation, False)
        if gap > 2:
            raise ValueError(f"Keep {name} within 2 m of the pit centre spline.")
        transform.translation = Vector(interpolate(centre_points, distance, at))
        obj.matrix_world = transform
    for stall in stalls:
        if stall.type != "EMPTY":
            raise ValueError("Pit stalls must be Empties.")
        transform = stall.matrix_world.copy()
        transform.translation = Vector(lift(transform.translation[:2]))
        stall.matrix_world = transform
    return True


def refresh_guides(scene, root, road, paths, lift, pit_width=None):
    # Use the same projection and validation as the actual PMR exporter.
    from export_pmr_gameplay import closest_station, curve_points, read_guides

    group = root.children["track_spline"]
    grid = root.children["grids"]
    names = tuple(f"track_{name}" for name in PATH_NAMES)
    old_centre = curve_points(group.objects[names[0]], True)
    old_points = np.asarray(old_centre)
    if np.cross(old_points[:, :2], np.roll(old_points[:, :2], -1, axis=0)).sum() < 0:
        paths = [paths[0][::-1], paths[2][::-1], paths[1][::-1]]
    centre = paths[0]
    markers = [group.objects[name] for name in TIMING_NAMES]
    marker_positions = [tuple(obj.matrix_world.translation) for obj in markers]
    old_path = np.vstack((old_points, old_points[0]))
    old_distance = stations(old_path)
    _, old_start = closest_station(old_centre, marker_positions[0], True)

    new_path = np.vstack((centre, centre[0]))
    raw_distance = stations(new_path)
    new_length = raw_distance[-1]
    _, new_start = closest_station(centre.tolist(), marker_positions[0], True)
    seam_station = (new_start - min(24, new_length / 12)) % new_length
    seam = np.searchsorted(raw_distance, seam_station, side="right") - 1
    locations = [np.roll(path, -seam, axis=0) for path in paths]
    for name, positions in zip(names, locations):
        positions[:, 2] += TRACK_GUIDE_LIFT
        set_curve(group.objects[name], positions, True)

    new_points = locations[0]
    new_closed = np.vstack((new_points, new_points[0]))
    distance = stations(new_closed)
    centre_points = new_points.tolist()
    timing = []
    for old_position in marker_positions:
        _, at = closest_station(centre_points, old_position, True)
        timing.append(at)
    if not 0 < timing[0] < timing[1] < timing[2] < distance[-1]:
        raise ValueError("The edited road changes the order of the timing markers. Move them onto the intended sections and retry.")

    for obj, at in zip(markers, timing):
        transform = obj.matrix_world.copy()
        transform.translation = Vector(interpolate(new_closed, distance, at))
        obj.matrix_world = transform

    left_path, right_path = (np.vstack((edge, edge[0])) for edge in locations[1:])

    def grid_pose(at, lateral):
        xy = interpolate(new_closed, distance, at)[:2]
        heading = interpolate(new_closed, distance, (at + 1) % distance[-1])[:2] - xy
        heading /= np.linalg.norm(heading)
        normal = np.array([-heading[1], heading[0]])
        left = interpolate(left_path, distance, at)[:2]
        right = interpolate(right_path, distance, at)[:2]
        lateral = np.clip(lateral, min(0, (right - xy) @ normal + 1), max(0, (left - xy) @ normal - 1))
        return lift(xy + normal * lateral), heading

    for obj in grid.objects:
        if obj.type != "EMPTY":
            continue
        position = tuple(obj.matrix_world.translation)
        _, at = closest_station(old_centre, position, True)
        old_xy = interpolate(old_path, old_distance, at)[:2]
        old_heading = interpolate(old_path, old_distance, (at + 1) % old_distance[-1])[:2] - old_xy
        old_heading /= np.linalg.norm(old_heading)
        lateral = np.cross(old_heading, np.asarray(position[:2]) - old_xy)
        from_line = (at - old_start + old_distance[-1] / 2) % old_distance[-1] - old_distance[-1] / 2
        at = (timing[0] + from_line) % distance[-1]
        position, heading = grid_pose(at, lateral)
        _, _, scale = obj.matrix_world.decompose()
        yaw = Quaternion((0, 0, 1), np.arctan2(heading[1], heading[0]))
        obj.matrix_world = Matrix.LocRotScale(Vector(position), yaw, scale)

    if root.get(BLENDER_GUIDES) or pit_width is not None:
        if not prepare_blender_pits(root, lift, pit_width):
            return
        if not grid.objects:
            stalls = len(root.children["pits"].objects)
            if 12 + (stalls - 1) * 8 >= distance[-1]:
                raise ValueError("The default starting grid is longer than the track. Place the grid Empties in Blender.")
            for i in range(stalls):
                at = (timing[0] - 12 - i * 8) % distance[-1]
                position, heading = grid_pose(at, 1.55 if i % 2 == 0 else -1.55)
                add_empty(grid, f"grid_{i + 1:02d}", position, heading)

    bpy.context.view_layer.update()
    guides = read_guides(scene)
    pit_ends = guides["pit"]["paths"]["centre_spline"]
    for name, point in (("entry approach", pit_ends[0]), ("exit merge", pit_ends[-1])):
        gap, _ = closest_station(centre_points, point, True)
        if gap > 4:
            print(f"Review the pit {name}. It is {gap:.1f} m from the refreshed track centre.")
    widths = np.linalg.norm(locations[1][:, :2] - locations[2][:, :2], axis=1)
    print(f"Refreshed {road.name}: {distance[-1]:.1f} m lap, road width {widths.min():.1f}–{widths.max():.1f} m, "
          f"{len(guides['grids'])} grid positions and 3 timing markers.")


def main(*, survey=None, pit_cache=None):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from export_pmr_gameplay import CONFORMED_TERRAIN, uses_conformed_terrain
    from export_pmr_terrain import find_scene_collection

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        help="Save to a new file. Relative paths are based on the input .blend directory.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--refresh", action="store_true",
                       help="Refresh pmr_gameplay in the input .blend unless --output is supplied")
    modes.add_argument("--setup-only", action="store_true", help="Configure the road and terrain before guide authoring")
    parser.add_argument("--seed-missing", action="store_true",
                        help="Allow refresh to seed or import gameplay guides if the collection is missing")
    parser.add_argument("--guides-from", type=Path, help="Append pmr_gameplay from this blend before refreshing")
    parser.add_argument("--pit-width", type=float, help="Generate pit edges for a Blender-authored pit centreline")
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--setup-lidar", action="store_true",
                         help="Set up LiDAR road sampling and the terrain cutout")
    profile.add_argument("--setup-shrinkwrap", action="store_true",
                         help="Use regular Shrinkwrap on the uncut terrain for iteration")
    widths = parser.add_mutually_exclusive_group()
    widths.add_argument("--width", type=float, help="Set the ROAD_SIMPLE base width in metres")
    widths.add_argument("--survey-widths", action="store_true", help="Seed per-point widths from the Ruapuna survey")
    parser.add_argument("--survey", type=Path, default=survey)
    parser.add_argument("--pit-cache", type=Path, default=pit_cache)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if not bpy.data.filepath:
        parser.error("Open a saved input .blend file.")
    if args.seed_missing and not args.refresh:
        parser.error("--seed-missing requires --refresh.")
    if args.pit_width is not None and (not np.isfinite(args.pit_width) or args.pit_width <= 0):
        parser.error("--pit-width must be a positive width in metres.")
    if not (args.refresh or args.setup_only) and args.output is None:
        parser.error("Seeding requires --output. Refresh saves to the input file by default.")
    source = Path(bpy.data.filepath).resolve(strict=True)
    destination = source if args.output is None else (source.parent / args.output).resolve()
    if destination.suffix.lower() != ".blend":
        parser.error("The output must end with .blend.")
    overwrite = (args.refresh or args.setup_only) and destination == source
    if not overwrite and (destination.exists() or destination.is_symlink()):
        raise FileExistsError(destination)
    if not destination.parent.is_dir():
        raise FileNotFoundError(destination.parent)
    original = fingerprint(source) if overwrite else None
    scene = bpy.context.scene
    terrain_group = scene.collection.children.get("terrain")
    track_group = find_scene_collection(scene, "track")
    if terrain_group is None or len(terrain_group.objects) != 1 or terrain_group.objects[0].type != "MESH":
        parser.error("Put one terrain mesh in the scene's terrain collection.")
    if track_group is None or len(track_group.objects) != 1 or track_group.objects[0].type not in {"CURVE", "MESH"}:
        parser.error("Put one road curve or mesh in the scene's track collection.")
    terrain, = terrain_group.objects
    road, = track_group.objects
    pit = None
    pit_collection = find_scene_collection(scene, "pit")
    if pit_collection and pit_collection.objects:
        if len(pit_collection.objects) != 1:
            parser.error("Put one open Track Tools road curve in the pit collection.")
        pit, = pit_collection.objects
        if (pit == road or pit.type != "CURVE" or len(pit.data.splines) != 1
                or pit.data.splines[0].use_cyclic_u):
            parser.error("Put one separate open Track Tools road curve in the pit collection.")
    root = scene.collection.children.get("pmr_gameplay")
    if args.guides_from is not None:
        if not args.refresh or (root is not None and not args.seed_missing):
            raise ValueError("Use --guides-from with --refresh on a file that has no pmr_gameplay collection.")
        if root is None:
            with bpy.data.libraries.load(str(args.guides_from.resolve(strict=True)), link=False) as (src, dst):
                if "pmr_gameplay" not in src.collections:
                    raise ValueError("--guides-from must contain pmr_gameplay.")
                dst.collections = ["pmr_gameplay"]
            root, = dst.collections
            scene.collection.children.link(root)
    if args.refresh and root is None and not args.seed_missing:
        raise ValueError("Refresh needs pmr_gameplay. Seed the guides first or pass --guides-from.")
    if not (args.refresh or args.setup_only) and root is not None:
        raise ValueError("This file already has pmr_gameplay. Use --refresh.")
    legacy_inputs = args.survey is not None or args.pit_cache is not None
    legacy_seed = root is None and not args.setup_only and (not args.seed_missing or legacy_inputs)
    if (args.survey_widths or legacy_seed) and not (args.survey and args.pit_cache):
        parser.error("The legacy survey workflow needs both a survey and a pit cache.")
    if args.setup_lidar:
        setup_lidar_profile(scene, road, terrain, pit)
        scene[CONFORMED_TERRAIN] = True
    elif args.setup_shrinkwrap:
        setup_shrinkwrap_profile(scene, road, terrain, pit)
        scene[CONFORMED_TERRAIN] = False
    conformed = uses_conformed_terrain(scene)
    set_road_width(road, args)
    if not conformed and not args.setup_shrinkwrap:
        ground = survey_mesh(scene, terrain, required=False)
        for surface in (road, pit) if pit is not None else (road,):
            setup_terrain_drape(surface, ground, configure=not (args.refresh or args.setup_only))
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    centre, left, right = road_edges(road, depsgraph)
    if args.setup_only:
        print(f"Checked {road.name}: {len(centre):,} road stations.")
        if pit is not None:
            evaluated = pit.evaluated_get(depsgraph)
            try:
                mesh = evaluated.to_mesh()
                if mesh is None or not mesh.polygons:
                    raise ValueError(f"{pit.name} needs a Track Tools modifier that generates the pit mesh.")
                print(f"Checked {pit.name}: {len(mesh.polygons):,} pit surface faces.")
            finally:
                evaluated.to_mesh_clear()
        save_scene(source, destination, original)
        return

    paved = (road, pit) if pit is not None else (road,)
    surfaces = [(obj.matrix_world.copy(), obj.matrix_world.inverted(), BVHTree.FromObject(obj, depsgraph))
                for obj in (*paved, terrain) if conformed or obj != road]

    def lift(xy, height=0):
        for to_world, to_local, surface in surfaces:
            down = to_local.to_3x3() @ Vector((0, 0, -1))
            hit, *_ = surface.ray_cast(to_local @ Vector((*xy, 2000)), down)
            if hit is not None:
                return (*xy, (to_world @ hit).z + height)
        raise ValueError(f"No collision surface under placeholder at {xy}")

    if args.refresh and not legacy_seed:
        if root is None:
            root = seed_blender_guides(scene, road, [centre, left, right])
            bpy.context.view_layer.update()
        refresh_guides(scene, root, road, [centre, left, right], lift, args.pit_width)
        save_scene(source, destination, original)
        return

    place = fit_survey(np.loadtxt(args.survey), centre)
    timing = place((151.11817055, 45.58850274))
    root, paths, timing_station, length = seed_track_guides(scene, [centre, left, right], timing)
    distance = stations(paths[0])
    pit, grids, pits = (root.children[name] for name in ("pit_spline", "grids", "pits"))

    with np.load(args.pit_cache) as cache:
        pit_paths = [place(cache[name]) for name in ("pit_centre", "pit_left", "pit_right")]
        stalls = place(cache["pit_stalls"])
        entry, exit_ = (place(cache[name][:, :2].mean(axis=0))
                        for name in ("pit_entry_mark_vertices", "pit_exit_mark_vertices"))
    for side in (0, -1):
        nearest = np.linalg.norm(paths[0][:, :2] - pit_paths[0][side], axis=1).argmin()
        gap = np.linalg.norm(paths[0][nearest, :2] - pit_paths[0][side])
        if gap > 30:
            raise ValueError(f"Surveyed pit lane is {gap:.1f} m from the GP road at a merge point.")
        if gap > 0.5:
            for i, path in enumerate(pit_paths):
                end = paths[i][nearest, :2]
                pit_paths[i] = np.vstack((end, path)) if side == 0 else np.vstack((path, end))
    pit_distance = stations(pit_paths[0])
    samples = np.r_[np.arange(0, pit_distance[-1], 3), pit_distance[-1]]
    for name, path in zip(("centre_spline", "left_spline", "right_spline"), pit_paths):
        add_curve(pit, f"pit_{name}", [lift(p, 1) for p in interpolate(path, pit_distance, samples)], False)
    for name, point in (("pit_entry", entry), ("pit_exit", exit_)):
        closest = pit_paths[0][np.linalg.norm(pit_paths[0] - point, axis=1).argmin()]
        add_empty(pit, name, lift(closest, 1), (1, 0), 3)

    for i, stall in enumerate(stalls):
        at = (timing_station - 12 - i * 8) % length
        xy = interpolate(paths[0], distance, at)[:2]
        heading = interpolate(paths[0], distance, (at + 1) % length)[:2] - xy
        heading /= np.linalg.norm(heading)
        xy += np.array([-heading[1], heading[0]]) * (1.55 if i % 2 == 0 else -1.55)
        add_empty(grids, f"grid_{i + 1:02d}", lift(xy), heading)
        closest = min(max(int(np.argmin(np.linalg.norm(pit_paths[0] - stall, axis=1))), 1), len(pit_paths[0]) - 2)
        pit_heading = pit_paths[0][closest + 1] - pit_paths[0][closest - 1]
        add_empty(pits, f"pit_{i + 1:02d}", lift(stall), pit_heading)

    print(f"Seeded a {length:.1f} m lap, {len(stalls)} grid positions and pit stalls, and the pit entry/exit.")
    save_scene(source, destination, original)


if __name__ == "__main__":
    main()
