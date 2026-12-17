"""Build a local PMR test ZIP from Blender gameplay guides and an editable mod."""

import argparse
from contextlib import contextmanager
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_pmr_terrain import (
    DEFAULT_GAME, MANAGED_LAYOUT, PROGRAM_FILES, SANDTRAP_COLLISION_SUFFIX, convert_asset, definition_path,
    enable_terrain_cutout, find_scene_collection, master_scene, terrain_simple_modifiers, write_xml, xml_root,
)
from export_pmr_terrain import main as export_surface
from pmr_i3d import find_directional_light, next_node_id
from pmr_grass import GROUND as GRASS_GROUND, PLACEMENT as GRASS_PLACEMENT
from pmr_editor import EDITOR_SHADERS, prepare_editor_shaders, restore_stock_references
from pmr_grass import DENSITY_GROUP, SOURCE_NAME, add_grass_source, grass_source, strip_grass_sources
from pmr_grass_bake import BAKE_SUFFIXES, bake_files, restore_stock_distribution
from pmr_staging import staging_directory


BLENDER = PROGRAM_FILES / "Blender Foundation/Blender 4.5/blender.exe"
GUIDES = "pmr_gameplay"
CONFORMED_TERRAIN = "pmr_terrain_conformed"
LOCATOR = "$data/core/vehiclePlacement/grid_locator.i3d"
SIDES = ("centre_spline", "left_spline", "right_spline")
GROUND = "csm/preview_ground.i3d"
EDITOR_BUILD_MARKER = ".pmr-build-output"
GAME_LAYOUT = "Scene/TransformGroup[@name='game_data']/TransformGroup[@name='layouts']/TransformGroup[@name='default']"
CONCRETE_COLLISION_PROPERTY = "PMR_collision_surface"
CONCRETE_COLLISION_VALUE = "concrete"


def game_position(point):
    return point[0], point[2], -point[1]


def uses_conformed_terrain(scene):
    return bool(scene.get(CONFORMED_TERRAIN)) or any(mod.show_viewport for mod in terrain_simple_modifiers(scene))


def vector(values):
    return " ".join(f"{v:.8g}" for v in values)


def route_segments(points, closed):
    return list(zip(points, points[1:] + ([points[0]] if closed else [])))


def closest_station(points, point, closed):
    best = (float("inf"), 0)
    travelled = 0.0
    for a, b in route_segments(points, closed):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.dist(a, b)
        size = dx * dx + dy * dy
        if size > 0:
            t = min(1, max(0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / size))
            gap = math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy)
            best = min(best, (gap, travelled + t * length))
        travelled += length
    return best


def curve_points(obj, closed):
    if obj is None or obj.type != "CURVE" or len(obj.data.splines) != 1:
        raise ValueError("Each gameplay spline needs one Blender Curve with a single Poly spline.")
    spline = obj.data.splines[0]
    if spline.type != "POLY" or spline.use_cyclic_u != closed or len(spline.points) < (3 if closed else 2):
        form = "closed" if closed else "open"
        raise ValueError(f"{obj.name!r} must be a {form} Poly spline.")
    points = [tuple(obj.matrix_world @ point.co.to_3d()) for point in spline.points]
    if any(math.dist(a, b) < 0.01 for a, b in route_segments(points, closed)):
        raise ValueError(f"{obj.name!r} has duplicate or nearly coincident control points.")
    return points


def read_guides(scene):
    from mathutils import Vector

    guides = scene.collection.children.get(GUIDES)
    if guides is None:
        raise ValueError(f"The Blender scene needs a collection named {GUIDES!r}.")

    def collection(name):
        items = guides.children.get(name)
        if items is None:
            raise ValueError(f"Missing collection {GUIDES}/{name}.")
        return items.objects

    def empty(obj, name):
        if obj is None or obj.type != "EMPTY":
            raise ValueError(f"Expected a Blender Empty named {name!r}.")
        return tuple(obj.matrix_world.translation)

    def route(kind, markers):
        items = collection(f"{kind}_spline")
        closed = kind == "track"
        paths = {}
        for name in SIDES:
            obj = items.get(f"{kind}_{name}")
            if obj is None:
                raise ValueError(f"Missing {kind}_{name} in {GUIDES}/{kind}_spline. Complete the Blender guides and refresh splines.")
            paths[name] = curve_points(obj, closed)
        centre = paths[SIDES[0]]
        distances = []
        for marker in markers:
            gap, distance = closest_station(centre, empty(items.get(marker), marker), closed)
            if gap > 2:
                raise ValueError(f"{marker!r} is {gap:.1f} m from its centre spline. Keep it within 2 m.")
            distances.append(distance)
        if any(a >= b for a, b in zip(distances, distances[1:])):
            raise ValueError(f"{kind.capitalize()} markers are out of order along the centre spline.")
        length = sum(math.dist(a, b) for a, b in route_segments(centre, closed))
        return {"paths": paths, "markers": distances, "length": length}

    def spawns(group, prefix):
        slots = {}
        for obj in collection(group):
            match = re.fullmatch(rf"{prefix}_([0-9]+)", obj.name)
            if not match:
                raise ValueError(f"Unexpected object {obj.name!r} in {GUIDES}/{group}.")
            number = int(match[1])
            if number in slots:
                raise ValueError(f"Duplicate {prefix} number {number}.")
            position = empty(obj, obj.name)
            forward = obj.matrix_world.to_3x3() @ Vector((1, 0, 0))
            if math.hypot(forward.x, forward.y) < 0.01:
                raise ValueError(f"{obj.name!r} needs a horizontal local +X heading.")
            slots[number] = (position, math.degrees(math.atan2(forward.y, forward.x)))
        if not slots or sorted(slots) != list(range(1, len(slots) + 1)):
            raise ValueError(f"Use consecutive {prefix}_01, {prefix}_02, ... placeholders.")
        return [slots[i] for i in sorted(slots)]

    track = route("track", ("start_finish", "sector_1", "sector_2"))
    pit = route("pit", ("pit_entry", "pit_exit"))
    grids, pits = spawns("grids", "grid"), spawns("pits", "pit")
    if len(grids) != len(pits):
        raise ValueError("The preview needs one numbered pit stall per grid position.")
    return {"track": track, "pit": pit, "grids": grids, "pits": pits}


def write_collision(bpy, guides, destination):
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from pmr_grass import blocker_tree, excludes_grass, terrain_grass_weights, write_grass_assets

    scene = bpy.context.scene
    depsgraph = bpy.context.evaluated_depsgraph_get()

    def geometry(name, *, collect_grass=False, objects=None):
        if objects is None:
            group = find_scene_collection(scene, name)
            if not group:
                raise ValueError(f"Missing {name!r} collection for ground collision.")
            objects = group.all_objects
        vertices, triangles = [], []
        weights, grass_faces = [], []
        start = 0
        for obj in objects:
            if obj.type not in {"MESH", "CURVE"} or not obj.visible_get():
                continue
            source = obj.evaluated_get(depsgraph)
            mesh = source.to_mesh(preserve_all_data_layers=collect_grass, depsgraph=depsgraph)
            try:
                if not mesh.polygons:
                    continue
                # Read Blender's mesh buffers in bulk; per-vertex Python access dominates
                # collision generation on dense terrain meshes.
                verts = np.empty((len(mesh.vertices), 3), dtype=np.float32)
                mesh.vertices.foreach_get("co", verts.ravel())
                matrix = np.asarray(source.matrix_world, dtype=np.float64)
                verts = verts.astype(np.float64) @ matrix[:3, :3].T + matrix[:3, 3]
                mesh.calc_loop_triangles()
                faces = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
                mesh.loop_triangles.foreach_get("vertices", faces.ravel())
                vertices.append(verts)
                triangles.append(faces + start)
                if collect_grass:
                    group_weights = terrain_grass_weights(source, mesh)
                    weights.append(group_weights if group_weights is not None else np.zeros(len(verts), dtype=np.float32))
                    eligible = {i for i, slot in enumerate(source.material_slots) if not excludes_grass(slot.material)}
                    grass_faces.extend(group_weights is not None and (
                        not source.material_slots or mesh.polygons[tri.polygon_index].material_index in eligible)
                        for tri in mesh.loop_triangles)
                start += len(verts)
            finally:
                source.to_mesh_clear()
        if not vertices:
            raise ValueError(f"No evaluated mesh geometry in {name!r}.")
        combined = np.concatenate(vertices), np.concatenate(triangles)
        if collect_grass:
            return *combined, np.concatenate(weights), np.asarray(grass_faces, dtype=bool)
        return combined

    cut_collection = find_scene_collection(scene, "terrain_cut")
    concrete_objects = [
        obj for obj in cut_collection.all_objects
        if obj.get(CONCRETE_COLLISION_PROPERTY) == CONCRETE_COLLISION_VALUE
    ] if cut_collection else []
    terrain_collection = find_scene_collection(scene, "terrain")
    painted = terrain_collection is not None and any(
        obj.type == "MESH" and obj.visible_get() and obj.vertex_groups.get(DENSITY_GROUP) is not None
        for obj in terrain_collection.all_objects)
    land, triangles, *grass = geometry("terrain", collect_grass=painted)
    road, road_triangles = geometry("track")
    if concrete_objects:
        concrete_vertices, concrete_triangles = geometry("concrete collision", objects=concrete_objects)
        concrete_centres = concrete_vertices[concrete_triangles].mean(axis=1)
    terrain = BVHTree.FromPolygons(land.tolist(), triangles.tolist(), all_triangles=True)
    main_road = BVHTree.FromPolygons(road.tolist(), road_triangles.tolist(), all_triangles=True)
    asphalt = main_road
    pit_collection = find_scene_collection(scene, "pit")
    if pit_collection and pit_collection.objects:
        pit_vertices, pit_triangles = geometry("pit")
        road_triangles = np.concatenate((road_triangles, pit_triangles + len(road)))
        road = np.concatenate((road, pit_vertices))
        asphalt = BVHTree.FromPolygons(road.tolist(), road_triangles.tolist(), all_triangles=True)
    down = Vector((0, 0, -1))
    ray_height = float(max(land[:, 2].max(), road[:, 2].max()) + 100)

    def ray(tree, xy):
        return tree.ray_cast(Vector((xy[0], xy[1], ray_height)), down)[0]

    conformed = uses_conformed_terrain(scene)
    road_centres = road[road_triangles].mean(axis=1)
    if conformed:
        for point in road_centres:
            if ray(terrain, point) is not None:
                raise ValueError(f"The conformed terrain still covers the road at {point[:2]}.")
        surface_report = f"Validated {len(road_triangles):,} asphalt collision triangles over the terrain cutout"
    else:
        gaps = []
        for point in road[::max(1, len(road) // 3000)]:
            hit = ray(terrain, point)
            if hit is None:
                raise ValueError(f"The track leaves the collision terrain at {point[:2]}.")
            gaps.append(point[2] - hit.z)
        if min(gaps) < -0.03 or max(gaps) > 0.25:
            raise ValueError(f"The road needs clearance above the terrain. Sampled clearance is "
                             f"{min(gaps):.3f} to {max(gaps):.3f} m. Aim for about 0.05 m.")
        surface_report = f"Validated road clearance ({min(gaps):.3f} to {max(gaps):.3f} m)"

    for group in ("grids", "pits"):
        for i, (location, _) in enumerate(guides[group], 1):
            road_hit = ray(asphalt, location)
            hit = road_hit if conformed and road_hit is not None else ray(terrain, location)
            if hit is None or abs(hit.z - location[2]) > 0.20:
                raise ValueError(f"{group} slot {i} must sit on the collision surface.")
            if group == "grids" and ray(main_road, location) is None:
                raise ValueError(f"Grid slot {i} is outside the rendered road.")
    missed = [p for p in guides["track"]["paths"][SIDES[0]] if ray(main_road, p) is None]
    if missed:
        raise ValueError(f"The track centre spline leaves the road at {len(missed)} sample points.")

    centres = land[triangles].mean(axis=1)
    kinds = np.ones(len(triangles), dtype=np.int8)
    pit = guides["pit"]["paths"]
    polygon = np.asarray(pit["left_spline"] + pit["right_spline"][::-1])[:, :2]
    pmin, pmax = polygon.min(axis=0), polygon.max(axis=0)
    nearby = np.flatnonzero(((centres[:, :2] >= pmin) & (centres[:, :2] <= pmax)).all(axis=1))
    x, y = centres[nearby, :2].T
    inside = np.zeros(len(nearby), dtype=bool)
    for (ax, ay), (bx, by) in zip(polygon, np.roll(polygon, -1, axis=0)):
        if by != ay:
            inside ^= ((ay > y) != (by > y)) & (x < ax + (y - ay) * (bx - ax) / (by - ay))
    kinds[nearby[inside]] = 3
    # Include the paved box apron between the pit lane and stall positions.
    for location, heading in guides["pits"]:
        delta = centres[:, :2] - location[:2]
        angle = math.radians(heading)
        along = delta @ (math.cos(angle), math.sin(angle))
        across = delta @ (-math.sin(angle), math.cos(angle))
        kinds[(abs(along) <= 6) & (abs(across) <= 9)] = 3
    if not conformed:
        rmin, rmax = road[:, :2].min(axis=0), road[:, :2].max(axis=0)
        for i in np.flatnonzero(((centres[:, :2] >= rmin) & (centres[:, :2] <= rmax)).all(axis=1)):
            if ray(asphalt, centres[i]) is not None:
                kinds[i] = 2

    root = ET.Element("i3D", name=destination.name, version="1.6")
    materials = ET.SubElement(root, "Materials")
    # GIANTS merges equivalent materials even when their names identify different physics surfaces.
    for i, (name, color) in enumerate((("grass_csm", "0.25 0.4 0.2 1"),
                                       ("road_csm", "0.2 0.2 0.2 1"),
                                       ("concs_csm", "0.65 0.65 0.65 1")), 1):
        ET.SubElement(materials, "Material", name=name, materialId=str(i), diffuseColor=color)
    shapes = ET.SubElement(root, "Shapes")
    scene_node = ET.SubElement(ET.SubElement(root, "Scene"), "TransformGroup", name="preview_ground", nodeId="1")

    def write_tile(name, vertices, faces, face_kinds):
        i = len(shapes) + 1
        bounds = vertices[np.unique(faces)]
        middle = (bounds.min(axis=0) + bounds.max(axis=0)) / 2
        shape = ET.SubElement(shapes, "IndexedTriangleSet", name=name, shapeId=str(i),
                              bvCenter=vector(game_position(middle)),
                              bvRadius=f"{np.linalg.norm(bounds - middle, axis=1).max():.8g}")
        v = ET.SubElement(shape, "Vertices")
        t = ET.SubElement(shape, "Triangles", count=str(len(faces)))
        materials_used = np.unique(face_kinds)
        subsets = ET.SubElement(shape, "Subsets", count=str(len(materials_used)))
        for kind in materials_used:
            indices, remap = np.unique(faces[face_kinds == kind], return_inverse=True)
            first_vertex, first_triangle = len(v), len(t)
            for coords in vertices[indices]:
                ET.SubElement(v, "v", p=vector(game_position(coords)))
            for face in remap.reshape(-1, 3) + first_vertex:
                ET.SubElement(t, "t", vi=" ".join(map(str, face)))
            ET.SubElement(subsets, "Subset", firstVertex=str(first_vertex), numVertices=str(len(indices)),
                          firstIndex=str(first_triangle * 3), numIndices=str(len(remap)))
        v.set("count", str(len(v)))
        ET.SubElement(scene_node, "Shape", name=name, shapeId=str(i), nodeId=str(i + 1), static="true",
                      collisionFilterGroup="0x1", collisionFilterMask="0x1c", castsShadows="false",
                      receiveShadows="false", materialIds=",".join(map(str, materials_used)))

    surfaces = [("ground", land, triangles, kinds, centres)]
    if conformed:
        road_kinds = np.full(len(road_triangles), 2, dtype=np.int8)
        surfaces.append(("road", road, road_triangles, road_kinds, road_centres))
    if concrete_objects:
        concrete_kinds = np.full(len(concrete_triangles), 3, dtype=np.int8)
        surfaces.append(("concrete", concrete_vertices, concrete_triangles, concrete_kinds, concrete_centres))
    for name, vertices, faces, face_kinds, face_centres in surfaces:
        tiles = np.floor(face_centres[:, :2] / 150).astype(int)
        for tile in np.unique(tiles, axis=0):
            select = (tiles == tile).all(axis=1)
            write_tile(f"{name}_{tile[0]}_{tile[1]}", vertices, faces[select], face_kinds[select])
    destination.parent.mkdir(parents=True, exist_ok=True)
    write_xml(root, destination)
    guides["bounds"] = [land.min(axis=0).tolist(), land.max(axis=0).tolist()]
    if conformed:
        guides["road_collision_tiles"] = sum(shape.get("name").startswith("road_") for shape in scene_node)
    if concrete_objects:
        guides["concrete_collision_tiles"] = sum(
            shape.get("name").startswith("concrete_") for shape in scene_node
        )
    if painted:
        weights, grass_faces = grass
        grass_faces &= (kinds != 3) & weights[triangles].any(axis=1)
        if grass_faces.any():
            blockers = blocker_tree(bpy, depsgraph, road, road_triangles)
            guides["grass"] = write_grass_assets(destination.parent.parent, land, triangles[grass_faces], weights, blockers)
    print(f"{surface_report}, {len(guides['grids'])} grid slots and "
          f"{len(guides['pits'])} pit stalls. Built {len(scene_node)} collision tiles.", flush=True)


def populate_scene(master, guides):
    root = xml_root(master)
    scene = root.find("Scene")
    files = root.find("Files")
    shapes = root.find("Shapes")
    layout = root.find(GAME_LAYOUT)
    csm = root.find(f"{MANAGED_LAYOUT}/TransformGroup[@name='csm']")
    if any(node is None for node in (scene, files, shapes, layout, csm)) or len(shapes) or shapes.attrib:
        raise ValueError("Use the editable scaffold master scene with an empty Shapes section.")
    attributes = root.find("UserAttributes")
    if attributes is None:
        attributes = ET.SubElement(root, "UserAttributes")
    node_id = int(next_node_id(scene))
    file_id = 1 + max((int(f.get("fileId")) for f in files), default=0)

    def file(path):
        nonlocal file_id
        entry = ET.SubElement(files, "File", filename=path, fileId=str(file_id))
        file_id += 1
        return entry.attrib["fileId"]

    def node(parent, tag, name, **values):
        nonlocal node_id
        result = ET.SubElement(parent, tag, name=name, nodeId=str(node_id), **values)
        node_id += 1
        return result

    def attrs(item, *values):
        entry = ET.SubElement(attributes, "UserAttribute", nodeId=item.attrib["nodeId"])
        for name, kind, value in values:
            ET.SubElement(entry, "Attribute", name=name, type=kind, value=str(value))

    def group(name):
        result = layout.find(f"TransformGroup[@name='{name}']")
        if result is None or len(result):
            raise ValueError(f"Scaffold gameplay group {name!r} must be empty.")
        return result

    locator = file(LOCATOR)
    csm.set("visibility", "false")
    node(csm, "ReferenceNode", "preview_ground", referenceId=file(GROUND))
    for kind, marker_names in (("track", ("startline", "sector_1", "sector_2")),
                               ("pit", ("startline", "sector_1"))):
        parent = group(f"{kind}_spline")
        for name, points in guides[kind]["paths"].items():
            shape_id = str(len(shapes) + 1)
            curve = ET.SubElement(shapes, "NurbsCurve", name=f"{kind}_{name}", shapeId=shape_id,
                                  type="linear", degree="1", form="closed" if kind == "track" else "open")
            for point in points:
                ET.SubElement(curve, "cv", c=vector(game_position(point)))
            item = node(parent, "Shape", name, shapeId=shape_id, castsShadows="false", receiveShadows="false")
            if name == SIDES[0]:
                markers = [(key, "float", round(distance, 3))
                           for key, distance in zip(marker_names, guides[kind]["markers"])]
                attrs(item, ("gameplay_type", "string", f"{kind}spline"), *markers)
    for name, prefix in (("grids", "grid"), ("pits", "pit")):
        parent = group(name)
        for i, (position, yaw) in enumerate(guides[name], 1):
            item = node(parent, "TransformGroup", f"{prefix}_{i}", translation=vector(game_position(position)),
                        rotation=f"0 {yaw:.8g} 0")
            node(item, "ReferenceNode", "grid_locator", referenceId=locator)
            attrs(item, ("number", "integer", i))
    ET.indent(root, space="  ")
    write_xml(root, master)


def stage_project(source, destination):
    definition = definition_path(source)
    track = definition.parent.parent
    if track.parent != source or not master_scene(source).is_relative_to(track):
        raise ValueError("Put the track definition and master I3D in a single asset folder under the project root.")
    destination.mkdir()
    shutil.copy2(source / "modDesc.xml", destination / "modDesc.xml")
    shutil.copytree(track, destination / track.name, ignore=shutil.ignore_patterns(".*"))
    icon = xml_root(source / "modDesc.xml").findtext("iconFilename")
    if icon:
        path = (source / icon.replace("\\", "/")).resolve()
        if not path.is_relative_to(source) or path.suffix.lower() != ".dds" or not path.is_file():
            raise ValueError(f"The mod icon must be a DDS file inside the project: {icon}")
        output = destination / path.relative_to(source)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, output)


def update_parameter(parameters, name, kind, value):
    item = parameters.find(f"parameter[@name='{name}']")
    if item is None:
        item = ET.SubElement(parameters, "parameter", name=name)
    item.attrib.update(type=kind, value=str(value))


def build_metadata(mod, source, guides, name, identity):
    from PIL import Image, ImageDraw

    definition = definition_path(mod)
    source_definition = definition_path(source)
    track_dir = definition.parent.parent
    source_dir = source_definition.parent.parent
    if source != mod:
        manifest = xml_root(mod / "modDesc.xml")
        manifest.find("title/en").text = name
        manifest.find("description/en").text = "Local Blender track and gameplay test build."
        icon = manifest.find("iconFilename")
        if icon is None:
            icon = ET.SubElement(manifest, "iconFilename")
        icon.text = "icon.dds"
        shutil.copyfile(source / "icon.dds", mod / "icon.dds")
        write_xml(manifest, mod / "modDesc.xml")

    settings = xml_root(source_definition)
    parameters = settings.find("parameters")
    lower, upper = guides["bounds"]
    game_min = (lower[0] - 32, lower[2] - 32, -upper[1] - 32)
    game_max = (upper[0] + 32, upper[2] + 32, -lower[1] + 32)
    for key, kind, value in (
        ("Name", "string", name), ("Active", "boolean", "true"),
        ("globalEnvMapPos", "string", vector(game_position(guides["grids"][0][0]))),
        ("cullingGridMin", "string", vector(game_min)), ("cullingGridMax", "string", vector(game_max)),
    ):
        update_parameter(parameters, key, kind, value)
    if source != mod:
        update_parameter(parameters, "ID", "string", f"ID_{identity}")
        update_parameter(parameters, "TrackFile", "string", "../" + master_scene(mod).name)
    write_xml(settings, definition)
    if source != mod:
        shutil.copytree(source_dir / "environment", track_dir / "environment", dirs_exist_ok=True)
        shutil.copyfile(source_definition.parent / "trackLogo.dds", definition.parent / "trackLogo.dds")

    layouts = definition.parent / "layouts"
    layout = xml_root(source_definition.parent / "layouts" / f"{source_definition.stem}_1.xml")
    parameters = layout.find("parameters")
    for key, kind, value in (
        ("Length", "number", round(guides["track"]["length"] / 1000, 3)),
        ("GridSize", "number", len(guides["grids"])), ("TrackMapSettings", "string", "../minimaps/preview.xml"),
        ("TrackLayoutIcons", "string", "preview.dds"), ("LayoutNodeName", "string", "default"),
    ):
        update_parameter(parameters, key, kind, value)
    write_xml(layout, layouts / f"{definition.stem}_1.xml")

    points = [game_position(p) for p in guides["track"]["paths"][SIDES[0]]]
    x, _, z = zip(*points)
    span = max(max(x) - min(x), max(z) - min(z)) + 90
    origin_x, origin_z = (min(x) + max(x) - span) / 2, (min(z) + max(z) - span) / 2
    image = Image.new("RGBA", (512, 512))
    draw = ImageDraw.Draw(image)
    pixels = [((a - origin_x) * 512 / span, (c - origin_z) * 512 / span) for a, _, c in points]
    draw.line(pixels + [pixels[0]], fill="white", width=5, joint="curve")
    minimaps = track_dir / "data/minimaps"
    minimaps.mkdir(parents=True, exist_ok=True)
    for path in (layouts / "preview.dds", minimaps / "preview.dds"):
        image.save(path, pixel_format="DXT5")
    settings = ET.Element("table", name="settings", type="table")
    parameters = ET.SubElement(settings, "parameters")
    update_parameter(parameters, "minimapImage", "string", (minimaps / "preview.dds").relative_to(mod).as_posix())
    for key, value in zip(("zeroCoordinateX", "zeroCoordinateY", "xMaxCoordinateX", "xMaxCoordinateY",
                           "yMaxCoordinateX", "yMaxCoordinateY"),
                          (origin_x, origin_z, origin_x + span, origin_z, origin_x, origin_z + span)):
        update_parameter(parameters, key, "number", round(value, 4))
    write_xml(settings, minimaps / "preview.xml")


def use_dds_textures(track):
    from PIL import Image

    for path in track.rglob("*.i3d"):
        root = xml_root(path)
        changed = False
        for entry in root.findall("Files/File"):
            filename = entry.attrib["filename"]
            if filename.startswith("$") or Path(filename).suffix.lower() != ".png":
                continue
            source = (path.parent / filename).resolve()
            if not source.is_relative_to(track):
                raise ValueError(f"Texture points outside the package: {source}")
            dds = source.with_suffix(".dds")
            if not dds.is_file():
                with Image.open(source) as image:
                    alpha = "A" in image.getbands()
                    size = tuple(min(4096, max(4, 2 ** round(math.log2(pixels)))) for pixels in image.size)
                    image = image.convert("RGBA" if alpha else "RGB").resize(size, Image.Resampling.LANCZOS)
                    image.save(dds, pixel_format="DXT5" if alpha else "DXT1")
            entry.set("filename", Path(filename).with_suffix(".dds").as_posix())
            changed = True
        if changed:
            write_xml(root, path)


def convert(path, converter, game):
    result = subprocess.run([str(converter), "-in", str(path), "-out", str(path),
                             "-gamePath", game.as_posix() + "/"], check=True, capture_output=True, text=True,
                            errors="replace")
    if re.search(r"^\s*Error\b", result.stdout + result.stderr, re.I | re.M):
        raise ValueError(f"GIANTS conversion failed for {path.name}\n{result.stdout}{result.stderr}")
    reference = xml_root(path).find("Shapes").get("externalShapesFile")
    if not reference or not (path.parent / reference).stat().st_size:
        raise ValueError(f"Missing binary shapes for {path.name}.")


def verify_package(mod, game, guides):
    master = master_scene(mod)
    root = xml_root(master)
    track_layout = root.find(MANAGED_LAYOUT)
    sun = find_directional_light(track_layout) if track_layout is not None else None
    if sun is None or sun.get("scattering") != "true":
        raise ValueError("The converted track layout is missing a directional sun with Light Scattering enabled.")
    layout = root.find(GAME_LAYOUT)
    for name in ("track_spline", "pit_spline", "grids", "pits"):
        expected = 3 if name.endswith("spline") else len(guides[name])
        if len(layout.find(f"TransformGroup[@name='{name}']")) != expected:
            raise ValueError(f"Unexpected converted gameplay node count in {name!r}.")
    if "road_collision_tiles" in guides:
        collision = xml_root(master.parent / GROUND)
        asphalt = collision.find("Materials/Material[@name='road_csm']")
        road_tiles = [tile for tile in collision.findall("Scene//Shape") if tile.get("name", "").startswith("road_")]
        if (asphalt is None or len(road_tiles) != guides["road_collision_tiles"]
                or any(tile.get("materialIds") != asphalt.get("materialId") for tile in road_tiles)):
            raise ValueError("The converted road collision must use road_csm on every road tile.")
    if "concrete_collision_tiles" in guides:
        collision = xml_root(master.parent / GROUND)
        concrete = collision.find("Materials/Material[@name='concs_csm']")
        concrete_tiles = [
            tile for tile in collision.findall("Scene//Shape") if tile.get("name", "").startswith("concrete_")
        ]
        if (concrete is None or len(concrete_tiles) != guides["concrete_collision_tiles"]
                or any(tile.get("materialIds") != concrete.get("materialId") for tile in concrete_tiles)):
            raise ValueError("The converted concrete collision must use concs_csm on every concrete tile.")
    if guides.get("sandtrap_count"):
        relative = Path("terrain/track_surface/track_surface" + SANDTRAP_COLLISION_SUFFIX + ".i3d")
        collision_path = master.parent / relative
        if not collision_path.is_file():
            raise ValueError("The build is missing the sand-trap collision I3D.")
        collision = xml_root(collision_path)
        shapes = collision.findall("Scene/TransformGroup/Shape")
        if len(shapes) != guides["sandtrap_count"]:
            raise ValueError("The build has the wrong number of sand-trap collision shapes.")

        file_ids = {item.get("fileId") for item in root.findall("Files/File")
                    if item.get("filename", "").replace("\\", "/").casefold() == relative.as_posix().casefold()}
        csm = root.find(f"{MANAGED_LAYOUT}/TransformGroup[@name='csm']")
        if not file_ids or csm is None or not any(item.get("referenceId") in file_ids
                                                   for item in csm.findall("ReferenceNode")):
            raise ValueError("The master I3D does not reference the sand-trap collision in its csm group.")


def verify_assets(mod, game):
    for path in mod.rglob("*.i3d"):
        data = xml_root(path)
        for entry in data.findall("Files/File"):
            filename = entry.attrib["filename"]
            local = (path.parent / filename).resolve()
            if filename.startswith("$data/"):
                local = game / filename[1:]
            elif not local.is_relative_to(mod):
                raise ValueError(f"Reference outside the packaged mod: {path.name} → {filename}")
            if not (local.is_file() or (filename.startswith("$data/") and local.with_suffix(".dds").is_file())):
                raise ValueError(f"Missing packaged reference: {path.name} → {filename}")
        shapes = data.find("Shapes")
        if shapes is not None and shapes.get("externalShapesFile"):
            if not (path.parent / shapes.attrib["externalShapesFile"]).is_file():
                raise ValueError(f"Missing shape payload for {path.name}.")


@contextmanager
def publish_lock(output):
    lock = output.with_name(f".{output.stem}.publish.lock")
    try:
        lock.touch(exist_ok=False)
    except FileExistsError as error:
        raise ValueError(f"Another build is publishing {output.name}: {lock}") from error
    try:
        yield
    finally:
        lock.unlink()


def write_package(mod, pending, *, overrides=None, grass_master=None):
    suffixes = {".xml", ".dds", ".i3d", ".shapes", ".tdef"} | BAKE_SUFFIXES
    baked = bool(overrides)
    overrides = overrides or {}
    editor_shaders = mod / EDITOR_SHADERS
    has_editor_shaders = editor_shaders.is_dir()
    editor_only = set()
    if grass_master is not None:
        for asset in (GRASS_PLACEMENT, GRASS_GROUND):
            scene = grass_master.parent / asset
            editor_only.update((scene, scene.with_suffix(".i3d.shapes")))
    with zipfile.ZipFile(pending, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        for path in sorted(mod.rglob("*")):
            if (not path.is_file() or path.suffix.lower() not in suffixes or path in overrides or path in editor_only
                    or path.is_relative_to(editor_shaders)):
                continue
            if grass_master is not None and path.parent == grass_master.parent and path.name.startswith(SOURCE_NAME):
                continue
            name = path.relative_to(mod).as_posix()
            if path == grass_master or (has_editor_shaders and path.suffix.lower() == ".i3d"):
                root = xml_root(path)
                restored = has_editor_shaders and restore_stock_references(root, path, mod)
                if path == grass_master:
                    strip_grass_sources(root, baked=baked)
                if restored or path == grass_master:
                    archive.writestr(name, ET.tostring(root, encoding="utf-8", xml_declaration=True))
                    continue
            archive.write(path, name)
        for path, source in overrides.items():
            archive.write(source, path.relative_to(mod).as_posix())
    with zipfile.ZipFile(pending) as archive:
        if archive.testzip() is not None:
            raise ValueError("The test ZIP failed its integrity check.")


def package_grass(output, editor_mod, game):
    if not (editor_mod / EDITOR_BUILD_MARKER).is_file():
        raise ValueError("Run build to create the unpacked track for GIANTS Editor.")
    with publish_lock(output):
        if editor_mod.resolve() != editor_mod:
            raise ValueError(f"The unpacked build path must be inside the build folder: {editor_mod}")
        master = master_scene(editor_mod)
        if grass_source(xml_root(master)) is None:
            raise ValueError("The unpacked track has no generated grass. Paint Grass Density in Blender and run build.")
        verify_assets(editor_mod, game)
        with staging_directory(output.parent, ".pmr-grass-package-") as stage:
            baked = bake_files(master.parent, stage, game)
            editor_atlases = [(path, master.parent / name) for name, path in baked.items() if path.parent == stage]
            if (editor_mod / EDITOR_SHADERS).is_dir():
                distribution = f"{SOURCE_NAME}.ppgdis"
                baked[distribution] = restore_stock_distribution(
                    baked[distribution], stage / distribution, EDITOR_SHADERS)
            overrides = {master.parent / name: source for name, source in baked.items()}
            pending = stage / output.name
            write_package(editor_mod, pending, overrides=overrides, grass_master=master)
            for source, destination in editor_atlases:
                source.replace(destination)
            pending.replace(output)
    print(f"Built and verified {output} with PPGrass.")


def publish_build(mod, pending, output, editor_mod, *, replace):
    """Publish the verified ZIP and its unpacked scene, restoring the prior scene on failure."""
    editor_mod.parent.mkdir(exist_ok=True)
    if editor_mod.resolve() != editor_mod:
        raise ValueError(f"The unpacked build path must be inside the build folder: {editor_mod}")

    # Keep the previous scene outside staging so it survives a failed rollback.
    backup = mod.parent.with_name(mod.parent.name + "-earlier-editor-build")
    with publish_lock(output):
        if (output.exists() or editor_mod.exists()) and not replace:
            raise FileExistsError("The build output exists. Use --replace to rebuild it.")
        if editor_mod.exists():
            if not (editor_mod / EDITOR_BUILD_MARKER).is_file():
                raise FileExistsError(f"The unpacked build folder already contains a different mod: {editor_mod}")
            editor_mod.rename(backup)
        try:
            mod.rename(editor_mod)
            try:
                pending.replace(output)
            except BaseException:
                editor_mod.rename(mod)
                raise
        except BaseException:
            if backup.exists():
                try:
                    backup.rename(editor_mod)
                except OSError as error:
                    raise OSError(f"Could not restore the previous unpacked build. It is saved at {backup}.") from error
            raise
        if backup.exists():
            if backup.resolve() != backup:
                raise OSError(f"Previous unpacked build path changed: {backup}")
            try:
                shutil.rmtree(backup)
            except OSError:
                print(f"Previous unpacked build retained at {backup}")


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blend", type=Path)
    parser.add_argument("--mod", type=Path, help="Editable scaffold with exported terrain and track")
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--metadata-mod", type=Path, help="Existing mod with complete track metadata and climate")
    inputs.add_argument("--project-root", action="store_true", help="Read the manifest and assets directly from --mod")
    inputs.add_argument("--package-grass", action="store_true", help="Package the PPGrass bake from the unpacked build")
    parser.add_argument("--output", type=Path, required=True, help="Output ZIP named PMR1_<name>.zip")
    parser.add_argument("--name", help="Track name for the legacy build mode")
    parser.add_argument("--game", type=Path, default=DEFAULT_GAME)
    parser.add_argument("--blender", type=Path, default=BLENDER)
    parser.add_argument("--exporter", type=Path, default=Path.home() / "AppData/Roaming/Blender Foundation/Blender/4.5/scripts/addons/io_export_i3d")
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args(argv)
    if not args.package_grass and (args.blend is None or args.mod is None):
        parser.error("Building a track requires --blend and --mod.")
    if args.metadata_mod and not args.name:
        parser.error("--metadata-mod requires --name.")
    output = args.output.resolve()
    if output.suffix.lower() != ".zip" or not re.fullmatch(r"PMR1_[A-Za-z0-9_]+", output.stem):
        parser.error("--output must be named PMR1_<name>.zip.")
    if output.exists() and not args.replace and not args.package_grass:
        parser.error("The ZIP exists. Use --replace to rebuild it.")
    editor_mod = output.parent / "editor" / output.stem
    try:
        from PIL import Image  # noqa: F401
        if args.package_grass:
            package_grass(output, editor_mod, args.game.resolve(strict=True))
            return
        options = {name: getattr(args, name).resolve(strict=True) for name in
                   ("blend", "mod", "game", "blender", "exporter")}
        source = options["mod"]
        metadata_source = args.metadata_mod.resolve(strict=True) if args.metadata_mod else source
        if any(path.is_relative_to(editor_mod) for path in (*options.values(), metadata_source)):
            raise ValueError(f"Keep build inputs outside {editor_mod}.")
        if not args.project_root and any(path.is_relative_to(source) for path in (output, editor_mod)):
            raise ValueError("Write the ZIP beside or outside the editable mod.")
        if args.project_root and any(path.is_relative_to(definition_path(source).parent.parent)
                                     for path in (output, editor_mod)):
            raise ValueError("Write the ZIP outside the track asset folder.")
        converter = (options["exporter"] / "util/i3dConverter.exe").resolve(strict=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        with staging_directory(output.parent, ".pmr-playtest-") as stage:
            mod = stage / "mod"
            if args.project_root:
                stage_project(source, mod)
                metadata = mod
                name = xml_root(mod / "modDesc.xml").findtext("title/en")
                if not name:
                    raise ValueError("The project modDesc.xml needs a title/en.")
                identity = None
            else:
                shutil.copytree(source, mod)
                metadata = metadata_source
                name = args.name
                identity = output.stem.removeprefix("PMR1_").lower()
            master = master_scene(mod)
            master_relative = master.relative_to(mod)
            report = stage / "guides.json"
            worker = [str(options["blender"]), "--background", "--factory-startup", "--disable-autoexec",
                      str(options["blend"]), "--python-exit-code", "1", "--python", str(Path(__file__).resolve()),
                      "--", "--worker", str(report), str(master.parent / GROUND)]
            subprocess.run(worker, check=True)
            guides = json.loads(report.read_text(encoding="utf-8"))
            exporter = ["--blend", str(options["blend"]), "--mod", str(mod), "--blender", str(options["blender"]),
                        "--game", str(options["game"]), "--exporter", str(options["exporter"]), "--replace"]
            export_surface(exporter, build_terrain_cutout=True, announce=False)
            export_surface([*exporter, "--track"], build_terrain_cutout=True, announce=False)
            populate_scene(master, guides)
            build_metadata(mod, metadata, guides, name, identity)
            use_dds_textures(master.parent)
            convert(master.parent / GROUND, converter, options["game"])
            from pmr_stock_trees import without_tree_references

            track_surface = master.parent / "terrain/track_surface/track_surface.i3d"
            with without_tree_references(track_surface):
                convert(master, converter, options["game"])
            if guides.get("grass"):
                for asset in (GRASS_PLACEMENT, GRASS_GROUND):
                    result = convert_asset(master.parent / asset, converter, options["game"])
                    if asset == GRASS_PLACEMENT:
                        scene = result.find("Scene")
                        shapes = result.findall("Scene//Shape")
                        if (scene is None or len(scene) != 1 or not shapes
                                or any(shape.get("grassMetaDataProvider") != "true" for shape in shapes)):
                            raise ValueError("The converted grass placement needs one reference root and metadata provider shapes.")
                add_grass_source(master)
            verify_package(mod, options["game"], guides)
            verify_assets(mod, options["game"])
            pending = stage / output.name
            write_package(mod, pending, grass_master=master if guides.get("grass") else None)
            prepare_editor_shaders(mod, options["game"])
            (mod / EDITOR_BUILD_MARKER).touch()
            publish_build(mod, pending, output, editor_mod, replace=args.replace)
    except ImportError as error:
        parser.exit(1, f"The packager needs Pillow. Use the LidarToolbox Python environment. {error}\n")
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"PMR preview build failed. {error}\n")
    print(f"Built and verified {output}")
    print(f"Open or reload in GIANTS Editor: {editor_mod / master_relative}")
    if guides.get("grass"):
        print("Compile PPGrass_Inner in the unpacked scene, then run package-grass to add the bake to the ZIP.")


if __name__ == "__main__":
    if "--" in sys.argv and sys.argv[sys.argv.index("--") + 1] == "--worker":
        import bpy

        report, collision = map(Path, sys.argv[sys.argv.index("--") + 2:])
        enable_terrain_cutout(bpy.context)
        guides = read_guides(bpy.context.scene)
        from pmr_sandtraps import read_sandtraps

        guides["sandtrap_count"] = len(read_sandtraps(bpy))
        write_collision(bpy, guides, collision)
        report.write_text(json.dumps(guides), encoding="utf-8")
    else:
        main(sys.argv[1:])
