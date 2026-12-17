"""Validate and export Blender terrain meshes or track surfaces to a PMR mod."""

import argparse
from contextlib import redirect_stdout
import hashlib
import io
from math import floor
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET


PROGRAM_FILES = Path(os.environ.get("ProgramFiles", "C:/Program Files"))
DEFAULT_GAME = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / (
    "Steam/steamapps/common/Project Motor Racing"
)
MANAGED_LAYOUT = "Scene/TransformGroup[@name='track_root']/TransformGroup[@name='layouts']/TransformGroup[@name='default']"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
BARRIER_COLLISION_SUFFIX = "_barriers_csm"
MARSHAL_COLLISION_SUFFIX = "_marshal_posts_csm"
BUILDING_COLLISION_SUFFIX = "_buildings_csm"
SANDTRAP_COLLISION_SUFFIX = "_sandtraps_csm"
KERB_COLLISION_SUFFIX = "_kerbs_csm"


def find_scene_collection(scene, name):
    collection = scene.collection.children.get(name)
    if collection is not None:
        return collection
    return next((item for item in scene.collection.children_recursive if item.name == name), None)


def terrain_simple_modifiers(scene):
    terrain = find_scene_collection(scene, "terrain")
    if terrain is None:
        return []
    return [modifier for obj in terrain.all_objects if obj.visible_get() for modifier in obj.modifiers
            if modifier.type == "NODES" and modifier.node_group is not None
            and modifier.node_group.name.partition(".")[0] == "TERRAIN_SIMPLE"]


def enable_terrain_cutout(context):
    changed = [modifier for modifier in terrain_simple_modifiers(context.scene)
               if not modifier.show_viewport or not modifier.show_render]
    for modifier in changed:
        modifier.show_viewport = modifier.show_render = True
    if changed:
        context.view_layer.update()
        print("Enabled TERRAIN_SIMPLE for the build.", flush=True)


def xml_root(path):
    return ET.parse(path, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))).getroot()


def write_xml(root, path):
    ET.register_namespace("xsi", XSI)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def definition_path(mod):
    manifest = xml_root(mod / "modDesc.xml")
    definitions = manifest.findall("tracks/tdef")
    if manifest.get("titleId") != "pmr1" or len(definitions) != 1:
        raise ValueError("Use a PMR1 mod with one track definition.")
    tdef = (mod / definitions[0].attrib["path"].replace("\\", "/")).resolve()
    if not tdef.is_relative_to(mod):
        raise ValueError("The track definition points outside the mod folder.")
    return tdef


def master_scene(mod):
    tdef = definition_path(mod)
    track_file = xml_root(tdef).find("parameters/parameter[@name='TrackFile']")
    if track_file is None:
        raise ValueError(f"The track definition has no TrackFile entry: {tdef}")
    master = (tdef.parent / track_file.attrib["value"].replace("\\", "/")).resolve()
    if not master.is_relative_to(mod) or master.suffix.lower() != ".i3d" or not master.is_file():
        raise ValueError(f"TrackFile must point to an I3D inside the mod: {master}")
    return master


def terrain_group(root):
    path = f"{MANAGED_LAYOUT}/TransformGroup[@name='terrain']"
    group = root.find(path)
    if root.tag != "i3D" or group is None:
        raise ValueError("Master I3D needs a track_root/layouts/default/terrain group.")
    return group


def add_reference(root, relative_asset, asset, group=None):
    from pmr_i3d import next_node_id

    if group is None:
        group = terrain_group(root)
    files = root.find("Files")
    if files is None:
        files = ET.Element("Files")
        root.insert(1 if root.find("Asset") is not None else 0, files)
    for entry in files.findall("File"):
        filename = entry.attrib["filename"].replace("\\", "/")
        if filename.casefold() == relative_asset.casefold():
            file_id = entry.attrib["fileId"]
            break
    else:
        file_id = str(1 + max((int(node.attrib["fileId"]) for node in files.findall("File")), default=0))
        ET.SubElement(files, "File", fileId=file_id, filename=relative_asset)

    references = [node for node in group.findall("ReferenceNode") if node.get("referenceId") == file_id]
    if len(references) > 1:
        raise ValueError(f"Master I3D has duplicate references to {relative_asset} in {group.get('name')!r}.")
    if references:
        return
    if any(node.get("name") == asset for node in group):
        raise ValueError(f"The {group.get('name')} group already contains a different node named {asset!r}.")
    ET.SubElement(group, "ReferenceNode", name=asset, referenceId=file_id,
                  nodeId=next_node_id(root.find("Scene")))


def update_collision_reference(root, relative_asset, bundle):
    csm = root.find(f"{MANAGED_LAYOUT}/TransformGroup[@name='csm']")
    if (bundle / relative_asset.name).is_file():
        if csm is None:
            raise ValueError(f"Master I3D needs a csm group under the default layout for {relative_asset.name}.")
        add_reference(root, relative_asset.as_posix(), relative_asset.stem, csm)
    elif csm is not None:
        # A re-export without guides removes the companion asset with the old bundle.
        files = root.find("Files")
        for entry in root.findall("Files/File"):
            if entry.get("filename", "").replace("\\", "/").casefold() != relative_asset.as_posix().casefold():
                continue
            file_id = entry.get("fileId")
            for ref in csm.findall(f"ReferenceNode[@referenceId='{file_id}']"):
                csm.remove(ref)
            if root.find(f"Scene//ReferenceNode[@referenceId='{file_id}']") is None:
                files.remove(entry)


def publish(master, target, bundle, updated_master, replace):
    from pmr_i3d import ensure_directional_light

    lock = master.with_name(f".{master.name}.terrain-export.lock")
    try:
        lock.touch(exist_ok=False)
    except FileExistsError as error:
        raise ValueError(f"Another terrain export is using the master scene: {lock}") from error
    try:
        original = master.read_bytes()
        root = xml_root(master)
        relative_asset = (target / f"{target.name}.i3d").relative_to(master.parent).as_posix()
        add_reference(root, relative_asset, target.name)
        for suffix in (BARRIER_COLLISION_SUFFIX, MARSHAL_COLLISION_SUFFIX, BUILDING_COLLISION_SUFFIX,
                       SANDTRAP_COLLISION_SUFFIX, KERB_COLLISION_SUFFIX):
            collision = (target / f"{target.name}{suffix}.i3d").relative_to(master.parent)
            update_collision_reference(root, collision, bundle)
        ensure_directional_light(root.find("Scene"), root.find(MANAGED_LAYOUT))
        write_xml(root, updated_master)
        # Keep the previous bundle outside the staging directory so it also
        # survives a failed rollback (for example if the editor holds a file open).
        backup = bundle.parent.with_name(bundle.parent.name + "-previous")
        if target.exists() or target.is_symlink():
            if not replace or target.is_symlink() or not (target / f"{target.name}.i3d").is_file():
                raise FileExistsError(f"Terrain output already exists: {target}")
            target.rename(backup)
        try:
            bundle.rename(target)
            try:
                if master.read_bytes() != original:
                    raise ValueError("The master I3D changed during export. Close or save it in GIANTS Editor and retry.")
                updated_master.replace(master)
            except BaseException:
                target.rename(bundle)
                raise
        except BaseException:
            if backup.exists():
                try:
                    backup.rename(target)
                except OSError as error:
                    raise OSError(f"Could not restore the previous terrain. It is saved at {backup}.") from error
            raise
        if backup.exists():
            try:
                shutil.rmtree(backup)
            except OSError:
                print(f"Previous terrain backup retained at {backup}")
    finally:
        lock.unlink()


def image_source(bpy, image):
    path = image.filepath
    if path.startswith(("$data/", "$data\\")):
        return path.replace("\\", "/")
    return Path(bpy.path.abspath(path, library=image.library)).resolve() if path else None


def material_images(material):
    trees = [material.node_tree] if material.use_nodes and material.node_tree else []
    seen = set()
    while trees:
        tree = trees.pop()
        if tree in seen:
            continue
        seen.add(tree)
        for node in tree.nodes:
            if node.type == "TEX_IMAGE" and node.image:
                yield node.image
            elif node.type == "GROUP" and node.node_tree:
                trees.append(node.node_tree)


def is_brake_marker(obj):
    return (type(obj.get("pmr_brake_marker_distance_m")) is int
            and obj["pmr_brake_marker_distance_m"] > 0
            and obj.get("pmr_brake_marker_style") in {"Black", "White"})


def ensure_i3d_vertex_color(mesh):
    if "vertexcolor" in mesh.color_attributes:
        return
    color = mesh.color_attributes.new(name="vertexcolor", type="BYTE_COLOR", domain="CORNER")
    color.data.foreach_set("color", (0.0, 0.0, 0.0, 1.0) * len(mesh.loops))


def uv_outside_track_bounds(mesh):
    import numpy as np

    for layer in mesh.uv_layers:
        values = np.empty(len(layer.data) * 2, dtype=np.float32)
        layer.data.foreach_get("uv", values)
        if np.any(values < -32) or np.any(values > 32):
            return True
    return False


def bake_strip_uvs(mesh):
    from pmr_track_materials import KERB_UV_PROPERTY, PAINT_UV_PROPERTY

    mappings = {}
    for index, material in enumerate(mesh.materials):
        if material:
            mapping = material.get(PAINT_UV_PROPERTY, material.get(KERB_UV_PROPERTY))
            if mapping is not None:
                mappings[index] = mapping
    if not mappings:
        return
    layers = mesh.uv_layers
    legacy = layers.get("UVMap")
    primary = layers.get("UVMap00")
    if primary is None and legacy is not None and len(layers) == 1:
        legacy.name = "UVMap00"
        primary = legacy
    if primary is None:
        raise ValueError(f"{mesh.name!r} needs strip UVs in UVMap or UVMap00.")
    new_layers = []
    for name in ("UVMap01", "UVMap02"):
        if name not in layers:
            layers.new(name=name, do_init=False)
            new_layers.append(name)
    ensure_i3d_vertex_color(mesh)

    primary_uv = layers["UVMap00"].uv
    new_uvs = [layers[name].uv for name in new_layers]
    for face in mesh.polygons:
        mapping = mappings.get(face.material_index)
        raw_uv = [tuple(primary_uv[corner].vector) for corner in face.loop_indices]
        for uv in new_uvs:
            write_bounded_face_uv(uv, face.loop_indices, raw_uv)
        if mapping is not None:
            length_scale, width_scale, width_offset, along_v = mapping
            length_width = [(u * length_scale, v * width_scale + width_offset) for u, v in raw_uv]
            coordinates = [(width, -length) for length, width in length_width] if along_v else length_width
            write_bounded_face_uv(primary_uv, face.loop_indices, coordinates)


def write_bounded_face_uv(layer, loops, coordinates):
    # Unwrap cyclic-strip seam faces before shifting by whole texture repeats.
    coordinates = [list(coordinate) for coordinate in coordinates]
    for axis in range(2):
        values = [coordinate[axis] for coordinate in coordinates]
        if max(values) - min(values) > 64:
            reference = coordinates[0][axis]
            for coordinate in coordinates:
                coordinate[axis] -= round(coordinate[axis] - reference)
    du, dv = (floor((sum(axis) / len(coordinates) + 16) / 32) * 32 for axis in zip(*coordinates))
    for corner, (u, v) in zip(loops, coordinates):
        layer[corner].vector = (u - du, v - dv)


def bake_track_meshes(bpy, objects, asset):
    import bmesh
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    from pmr_track_materials import (
        GRID_MARKINGS_NAME, I3D_DECAL_LAYER_PROPERTY, PAINT_NAME, PAINT_UV_PROPERTY, TEXTURE_SLOTS,
        asset_surface, is_overlay_surface,
    )

    view_layer = bpy.context.view_layer
    depsgraph = bpy.context.evaluated_depsgraph_get()
    baked = []
    marking_surface = None
    marking_ray_height = 0.0
    marking_down = Vector((0, 0, -1))

    def build_marking_surface():
        vertices, triangles = [], []
        start = 0
        for collection_name in ("track", "pit"):
            collection = find_scene_collection(bpy.context.scene, collection_name)
            if collection is None:
                continue
            for road in collection.all_objects:
                if road.type not in {"CURVE", "MESH"} or not road.visible_get():
                    continue
                evaluated_road = road.evaluated_get(depsgraph)
                road_mesh = evaluated_road.to_mesh(depsgraph=depsgraph)
                try:
                    if not road_mesh.polygons:
                        continue
                    vertices.extend(evaluated_road.matrix_world @ vertex.co for vertex in road_mesh.vertices)
                    road_mesh.calc_loop_triangles()
                    triangles.extend(
                        tuple(index + start for index in triangle.vertices)
                        for triangle in road_mesh.loop_triangles
                    )
                    start += len(road_mesh.vertices)
                finally:
                    evaluated_road.to_mesh_clear()
        if not vertices or not triangles:
            raise ValueError("Grid markings need evaluated track or pit surfaces to conform to.")
        return BVHTree.FromPolygons(vertices, triangles, all_triangles=True), max(
            vertex.z for vertex in vertices
        ) + 100

    for source in objects:
        if source.type not in {"CURVE", "MESH"}:
            raise ValueError(f"{source.name!r} is a {source.type}. Use a mesh or a Track Tools curve that generates a mesh.")
        if view_layer.objects.get(source.name) is None or not source.visible_get():
            raise ValueError(f"{source.name!r} must be visible in the active view layer.")
        evaluated = source.evaluated_get(depsgraph)
        try:
            mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
        except RuntimeError as error:
            raise ValueError(f"Could not bake the evaluated track object {source.name!r}: {error}") from error
        if not mesh.polygons:
            raise ValueError(f"{source.name!r} has no mesh faces after its modifiers.")
        used_materials = [mesh.materials[index] if index < len(mesh.materials) else None
                          for index in {face.material_index for face in mesh.polygons}]
        material_surfaces = [
            asset_surface(
                material.get("customShader"), material.get("customShaderVariation"),
                [material.get(f"customTexture_{slot}") for slot in TEXTURE_SLOTS],
            ) if material else None
            for material in used_materials
        ]
        grid_materials = [surface == GRID_MARKINGS_NAME for surface in material_surfaces]
        paint_materials = [surface == PAINT_NAME for surface in material_surfaces]
        if any(paint_materials) and not all(paint_materials):
            raise ValueError(f"{source.name!r} mixes white edge line and non-paint materials; split it before export.")
        if any(grid_materials):
            if not all(grid_materials):
                raise ValueError(f"{source.name!r} mixes grid-marking and non-marking materials; split it before export.")
        project_marking = all(grid_materials) or all(paint_materials)
        if project_marking:
            if marking_surface is None:
                marking_surface, marking_ray_height = build_marking_surface()
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                # Grid panels have broad faces; paint ribbons are already dense along
                # their length, so one cut keeps their projected mesh practical.
                bmesh.ops.subdivide_edges(bm, edges=list(bm.edges),
                                          cuts=16 if all(grid_materials) else 1, use_grid_fill=True)
                bm.to_mesh(mesh)
            finally:
                bm.free()
            inverse = evaluated.matrix_world.inverted()
            for vertex in mesh.vertices:
                world = evaluated.matrix_world @ vertex.co
                hit, *_ = marking_surface.ray_cast(
                    Vector((world.x, world.y, marking_ray_height)), marking_down
                )
                if hit is None:
                    if all(grid_materials):
                        raise ValueError(f"{source.name!r} extends beyond the evaluated track and pit surfaces.")
                    nearest, _normal, _index, distance = marking_surface.find_nearest(world)
                    if nearest is None or distance > 0.1:
                        raise ValueError(
                            f"{source.name!r} extends more than 10 cm beyond the evaluated track and pit surfaces."
                        )
                    # White edge ribbons can overhang the road mesh edge slightly.
                    # Clamp only that narrow fringe to the nearest surface point.
                    projected = nearest
                else:
                    projected = Vector((world.x, world.y, hit.z))
                vertex.co = inverse @ Vector((projected.x, projected.y, projected.z + 0.01))
            mesh.update()
            ensure_i3d_vertex_color(mesh)
        bake_strip_uvs(mesh)
        baked.append((source.name, mesh, evaluated.matrix_world.copy()))

    # The master scene's I3D reference loads just the first root node.
    scene = bpy.context.scene.collection
    group = bpy.data.objects.new(asset, None)
    scene.objects.link(group)
    objects = []
    for name, mesh, matrix in baked:
        obj = bpy.data.objects.new(f"{name}_surface", mesh)
        scene.objects.link(obj)
        obj.parent = group
        obj.matrix_world = matrix
        source = bpy.data.objects[name]
        if is_brake_marker(source):
            obj["pmr_brake_marker_distance_m"] = source["pmr_brake_marker_distance_m"]
            obj["pmr_brake_marker_style"] = source["pmr_brake_marker_style"]
        used_materials = [mesh.materials[index] if index < len(mesh.materials) else None
                          for index in {face.material_index for face in mesh.polygons}]
        material_surfaces = [
            asset_surface(
                material.get("customShader"), material.get("customShaderVariation"),
                [material.get(f"customTexture_{slot}") for slot in TEXTURE_SLOTS],
            ) if material else None
            for material in used_materials
        ]
        source_decal_layer = source.get(I3D_DECAL_LAYER_PROPERTY)
        material_decal_layers = {
            material[I3D_DECAL_LAYER_PROPERTY]
            for material in used_materials
            if material is not None and I3D_DECAL_LAYER_PROPERTY in material
        }
        if len(material_decal_layers) > 1:
            raise ValueError(f"{source.name!r} uses materials with conflicting decal layers.")
        material_decal_layer = next(iter(material_decal_layers), None)
        if (source_decal_layer is not None and material_decal_layer is not None
                and source_decal_layer != material_decal_layer):
            raise ValueError(f"{source.name!r} has conflicting object and material decal layers.")
        decal_layer = source_decal_layer if source_decal_layer is not None else material_decal_layer
        if decal_layer is not None:
            if type(decal_layer) is not int or not 0 <= decal_layer <= 9:
                raise ValueError(f"{source.name!r} needs an integer I3D decal layer between 0 and 9.")
            obj[I3D_DECAL_LAYER_PROPERTY] = decal_layer
        if all(mat and (PAINT_UV_PROPERTY in mat or is_overlay_surface(surface))
               for mat, surface in zip(used_materials, material_surfaces)):
            obj["I3D_castsShadows"] = False
        objects.append(obj)
    view_layer.update()
    return objects


def preflight(bpy, collection, names, *, track=False, asset="track_surface", game=None, kerb_signatures=None):
    from pmr_fence import FENCE_COLLECTION, FENCE_MAPPINGS, FENCE_SLOTS, fence_surface
    from pmr_marshal_posts import MARSHAL_GUIDE
    from pmr_stock_buildings import BUILDING_GUIDE
    from pmr_stock_trees import TREE_GUIDE
    from pmr_sandtraps import SANDTRAP_COLLECTION

    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    kind = "Track" if track else "Terrain"
    meshes = sorted(obj.name for obj in scene.objects if obj.type == "MESH")
    available = "Mesh objects in this scene: " + (", ".join(repr(name) for name in meshes) or "none")
    if names:
        missing = [name for name in names if scene.objects.get(name) is None]
        if missing:
            raise ValueError(f"Object names must match exactly. Missing: {', '.join(map(repr, missing))}. {available}")
        objects = [scene.objects[name] for name in dict.fromkeys(names)]
    else:
        source = find_scene_collection(scene, collection)
        if source is None:
            if track:
                collections = ", ".join(repr(item.name) for item in scene.collection.children_recursive) or "none"
                raise ValueError(f"No collection named {collection!r} in the active scene. Collections: {collections}.")
            raise ValueError(f"No collection named {collection!r} in the active scene. Use --collection or --object. {available}")
        ignored_types = {"EMPTY", "CAMERA", "LIGHT"} if track else {"EMPTY"}
        objects = [obj for obj in source.all_objects if obj.type not in ignored_types]
        if track and collection == "track":
            pit = find_scene_collection(scene, "pit")
            kerbs = next((item for item in scene.collection.children_recursive if item.name == "kerbs"), None)
            markings = scene.collection.children.get("markings")
            fences = find_scene_collection(scene, FENCE_COLLECTION)
            sandtraps = find_scene_collection(scene, SANDTRAP_COLLECTION)
            for extra in (pit, kerbs, markings, fences, sandtraps):
                if extra:
                    objects.extend(obj for obj in extra.all_objects if obj.type not in ignored_types)
            objects = list(dict.fromkeys(objects))
    from pmr_stock_barriers import FENCE_GUIDE

    objects = [obj for obj in objects if not any(obj.get(key) for key in (MARSHAL_GUIDE, BUILDING_GUIDE, TREE_GUIDE, FENCE_GUIDE))]
    if not objects:
        if track:
            raise ValueError(f"Collection {collection!r} contains no track objects.")
        raise ValueError(f"Collection {collection!r} contains no terrain meshes. {available}")
    if track:
        from pmr_track_materials import (
            PAINT_MAPPINGS, SHADER, SHADER_MAPPINGS, TEXTURE_SLOTS, asset_surface, is_overlay_surface,
        )

        if game is None or any(not (game / path.removeprefix("$")).is_file()
                               for path in (SHADER, SHADER_MAPPINGS)):
            raise ValueError("Pass the Project Motor Racing installation with --game to resolve the track shaders.")
        objects = bake_track_meshes(bpy, objects, asset)

    selected = set(objects)
    errors = []
    images = set()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in objects:
        if obj.type != "MESH":
            errors.append(f"{obj.name!r} is a {obj.type}. Keep terrain meshes in this selection and move TrackTools objects out of it.")
            continue
        if view_layer.objects.get(obj.name) is None or not obj.visible_get() or obj.hide_select:
            errors.append(f"{obj.name!r} must be visible and selectable in the active view layer.")
            continue
        parent = obj.parent
        while parent is not None:
            if parent.type != "EMPTY" and parent not in selected:
                errors.append(f"{obj.name!r} has an unselected {parent.type} parent {parent.name!r}. The exporter includes parents.")
                break
            parent = parent.parent

        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            if not mesh.polygons:
                errors.append(f"{obj.name!r} has no faces after modifiers.")
                continue
            brake_marker = track and is_brake_marker(obj)
            if not mesh.uv_layers and not brake_marker:
                errors.append(f"{obj.name!r} has no UV map after modifiers.")
            if track and not brake_marker and uv_outside_track_bounds(mesh):
                errors.append(f"{obj.name!r} has UV coordinates outside [-32, 32]. Apply a PMR track asset to prepare its UVs.")
            slots = evaluated.material_slots
            used_slots = {poly.material_index for poly in mesh.polygons}
            textures = set()
            for index in sorted(used_slots):
                if index >= len(slots) or slots[index].material is None:
                    errors.append(f"{obj.name!r} has faces without a material in slot {index + 1}.")
                    continue
                material = slots[index].material
                if track:
                    if brake_marker:
                        custom_textures = [material[key] for key in material.keys()
                                           if key.startswith("customTexture_") and material[key]]
                        if (not material.name.startswith("PMR Brake Marker ")
                                or material.get("customShader") or custom_textures or any(material_images(material))):
                            errors.append(f"{obj.name!r} must use its solid-color PMR Brake Marker materials.")
                            continue
                        continue
                    maps = [material.get(f"customTexture_{slot}") for slot in TEXTURE_SLOTS]
                    surface = asset_surface(material.get("customShader"), material.get("customShaderVariation"),
                                            maps, kerb_signatures)
                    expected_mappings = PAINT_MAPPINGS if is_overlay_surface(surface) else SHADER_MAPPINGS
                    if not surface:
                        maps = [material.get(f"customTexture_{slot}") for slot in FENCE_SLOTS]
                        surface = fence_surface(material.get("customShader"), maps)
                        if surface:
                            expected_mappings = FENCE_MAPPINGS
                    if not surface:
                        from pmr_armco import ARMCO_MAPPINGS, ARMCO_SLOTS, armco_surface

                        maps = [material.get(f"customTexture_{slot}") for slot in ARMCO_SLOTS]
                        surface = armco_surface(material.get("customShader"), maps)
                        if surface:
                            expected_mappings = ARMCO_MAPPINGS
                    mappings = material.get("customMappings")
                    if (not surface or not isinstance(mappings, str)
                            or mappings.replace("\\", "/").casefold() != expected_mappings.casefold()):
                        errors.append(f"{obj.name!r} uses {material.name!r} on faces in slot {index + 1}. "
                                      "Assign a material from PMR Track Materials to the evaluated surface.")
                    else:
                        print(f"{obj.name!r} uses PMR {surface} in slot {index + 1}.", flush=True)
                material_textures = set(material_images(material))
                custom_textures = [material[key] for key in material.keys()
                                   if key.startswith("customTexture_") and isinstance(material[key], str) and material[key]]
                for filepath in custom_textures:
                    if filepath.startswith(("$data/", "$data\\")):
                        exists = not track or (game / filepath[1:].replace("\\", "/")).is_file()
                    else:
                        exists = Path(bpy.path.abspath(filepath, library=material.library)).is_file()
                    if not exists:
                        errors.append(f"{material.name!r} references a missing custom texture: {filepath}")
                textures.update(material_textures)
                textures.update(custom_textures)
                images.update(material_textures)
                shader = material.get("customShader", "")
                if isinstance(shader, str) and shader.replace("\\", "/").endswith("/str4_terrainShader.xml"):
                    if [layer.name for layer in mesh.uv_layers][:3] != ["UVMap00", "UVMap01", "UVMap02"]:
                        errors.append(f"{obj.name!r} uses str4_terrainShader and needs UVMap00, UVMap01 and UVMap02 in that order.")
                    color = mesh.color_attributes.get("vertexcolor")
                    if color is None or color.domain != "CORNER" or color.data_type != "BYTE_COLOR":
                        errors.append(f"{obj.name!r} uses str4_terrainShader and needs a Face Corner, Byte Color attribute named vertexcolor.")
            if not textures and not brake_marker:
                errors.append(f"{obj.name!r} has no image textures on its assigned materials.")
            print(f"{kind} mesh {obj.name!r} ({len(mesh.polygons):,} faces, {len(used_slots)} material slots)", flush=True)
            if max(obj.dimensions) > 200:
                print(f"Warning: {obj.name!r} spans more than 200 Blender units. Review {kind.lower()} chunking before release.", flush=True)
        finally:
            evaluated.to_mesh_clear()

    for image in sorted(images, key=lambda item: item.name):
        source = image_source(bpy, image)
        if image.source not in {"FILE", "GENERATED"} or len(image.packed_files) > 1:
            errors.append(f"{image.name!r} needs a single file texture. Bake tiled, sequence or movie textures before exporting.")
        elif not image.packed_file and not isinstance(source, str) and (source is None or not source.is_file()):
            errors.append(f"Missing image {image.name!r}: {source or '(no path)'}")
    if errors:
        raise ValueError(f"{kind} preflight failed:\n  " + "\n  ".join(dict.fromkeys(errors)))
    print(f"{kind} preflight passed for {len(objects)} mesh object(s).", flush=True)
    return objects, images


def prepare_images(bpy, images, folder):
    for index, image in enumerate(sorted(images, key=lambda item: item.name)):
        source = image_source(bpy, image)
        if image.packed_file:
            suffix = Path(image.filepath).suffix or {"JPEG": ".jpg", "TARGA": ".tga"}.get(
                image.file_format, "." + image.file_format.lower()
            )
            folder.mkdir(exist_ok=True)
            name = re.sub(r"[^a-zA-Z0-9_-]+", "_", Path(image.name).stem)
            source = folder / f"{index}_{name}{suffix}"
            source.write_bytes(image.packed_file.data)
            replacement = bpy.data.images.load(str(source), check_existing=False)
            replacement.colorspace_settings.name = image.colorspace_settings.name
            image.user_remap(replacement)
        elif image.library:
            image.filepath_raw = str(source)


def export_blender(bpy, args, objects, images, kerb_signatures=None, barrier_runs=(), marshal_posts=(), buildings=(),
                   trees=(), sandtraps=()):
    import addon_utils
    from pmr_marshal_posts import (
        HUT_ASSET, HUT_NAME, add_marshal_references, marshal_collision_scene, validate_marshal_collision,
        validate_marshal_references, write_stock_hut_source,
    )
    from pmr_stock_buildings import (
        add_building_references, building_collision_scene, validate_building_collision, validate_building_references,
        write_named_source,
    )
    kerb_surfaces = ()
    if args.track and kerb_signatures is not None:
        from pmr_kerb_collision import read_kerb_surfaces

        kerb_surfaces = read_kerb_surfaces(bpy, objects, kerb_signatures)

    addon_dir = args.exporter or Path(bpy.utils.user_resource("SCRIPTS")) / "addons/io_export_i3d"
    if not (addon_dir / "__init__.py").is_file():
        raise ValueError(f"PMR GIANTS exporter add-on was unavailable at {addon_dir}. Supply its folder with --exporter.")
    sys.path.insert(0, str(addon_dir.parent))
    with redirect_stdout(io.StringIO()) as startup_log:
        addon = addon_utils.enable(addon_dir.name, default_set=False)
    if addon is None or not hasattr(addon, "i3d_export"):
        print(startup_log.getvalue(), end="", flush=True)
        raise ValueError(f"Could not enable the PMR GIANTS exporter: {addon_dir}")
    print(f"Using Blender {bpy.app.version_string} and PMR GIANTS exporter at {addon_dir}", flush=True)

    view_layer = bpy.context.view_layer
    for obj in view_layer.objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    view_layer.objects.active = objects[0]
    if set(bpy.context.selected_objects) != set(objects):
        raise ValueError("Blender could not select exactly the validated terrain mesh objects.")
    prepare_images(bpy, images, args.output.parent.parent / "packed")

    settings = bpy.context.scene.I3D_UIexportSettings
    for key, value in {
        "I3D_exportUseSoftwareFileName": False,
        "I3D_exportFileLocation": str(args.output),
        "I3D_binaryFiles": False,
        "I3D_UIexportCopyFiles": False,
        "I3D_exportRelativePaths": False,
        "I3D_exportGameRelativePath": False,
        "I3D_exportShapes": True,
        "I3D_exportNormals": True,
        "I3D_exportTangents": True,
        "I3D_exportTangentsBinaryRecalc": False,
        "I3D_exportTexCoords": True,
        "I3D_export32bitposition": True,
        "I3D_exportNurbsCurves": False,
        "I3D_exportCameras": False,
        "I3D_exportLights": False,
        "I3D_exportAnimation": False,
        "I3D_exportMergeGroups": False,
        "I3D_UImaxMeshSizeX": 0.0,
        "I3D_UImaxMeshSizeY": 0.0,
        "I3D_UImaxMeshSizeZ": 0.0,
    }.items():
        setattr(settings, key, value)
    if args.game:
        # The PMR exporter resolves $data shader paths by appending data/... to this string.
        settings.I3D_gameLocationDisplay = args.game.as_posix() + "/"

    exporter = addon.i3d_export
    # Both PMR builds read selection and visibility from the UI. Supply their
    # equivalents from the validated selection and view layer in background mode.
    exporter.dcc.selectionUtil.getSelectedNodes = lambda: [obj.name for obj in objects]
    exporter.dcc.isNodeVisible = lambda name: bpy.data.objects[name].visible_get(view_layer=view_layer)
    result = exporter.I3DIOexport().export(exportSelection=True)
    for level, message in exporter.logUtil.ActionLog.message:
        if level & {"WARNING", "ERROR"} or result != 0:
            print(message, flush=True)
    if result != 0 or not args.output.is_file():
        raise ValueError("The PMR GIANTS exporter failed. See Blender's export log above.")
    package_assets(args.output, args.game, objects)
    converter = addon_dir / "util/i3dConverter.exe"
    if marshal_posts:
        source_dir = args.output.parent.parent / "marshal-source"
        source_dir.mkdir()
        hut_path = args.output.parent / HUT_ASSET
        hut_path.parent.mkdir()
        source = source_dir / hut_path.name
        write_stock_hut_source(args.game, source)
        hut = convert_asset(hut_path, converter, args.game, source=source)
        lods = hut.findall(f"Scene/TransformGroup[@name='{HUT_NAME}']/Shape")
        if len({lod.get("shapeId") for lod in lods}) != 3 or len(lods) != 3:
            raise ValueError("The converted Northampton marshal hut lost its three stock LODs.")
    for building in dict.fromkeys(item.asset for item in buildings if item.asset.node):
        target = args.output.parent / building.reference
        target.parent.mkdir(exist_ok=True)
        source_dir = args.output.parent.parent / f"src-{building.key}"
        source_dir.mkdir()
        source = source_dir / target.name
        write_named_source(args.game, building, source)
        model = convert_asset(target, converter, args.game, source=source)
        if model.find("Scene//Shape") is None:
            raise ValueError(f"The converted {building.name} lost its geometry.")
    if barrier_runs or marshal_posts or buildings:
        root = xml_root(args.output)
        if marshal_posts:
            add_marshal_references(root, marshal_posts)
        if buildings:
            add_building_references(root, buildings)
        if barrier_runs:
            from pmr_stock_barriers import add_barrier_references

            add_barrier_references(root, barrier_runs)
        write_xml(root, args.output)
    converted = convert_asset(args.output, converter, args.game)
    if args.track:
        validate_exported_track(converted, objects, kerb_signatures)
    if trees:
        from pmr_stock_trees import add_tree_references

        # PMR's runtime loads its stock wind-enabled trees from these references.
        # The standalone converter cannot compile the stock tree shader.
        add_tree_references(converted, trees)
        write_xml(converted, args.output)
        print(f"Exported {len(trees)} stock tree placement(s).", flush=True)
    if barrier_runs:
        from pmr_stock_barriers import (
            barrier_collision_scene, validate_barrier_collision, validate_barrier_references,
        )

        validate_barrier_references(converted, barrier_runs)
        collision_runs = [run for run in barrier_runs if run.stock.collision_material]
        if collision_runs:
            collision = args.output.with_name(f"{args.output.stem}{BARRIER_COLLISION_SUFFIX}.i3d")
            write_xml(barrier_collision_scene(collision.stem, collision_runs), collision)
            validate_barrier_collision(convert_asset(collision, converter, args.game), collision_runs)
            print(f"Exported {sum(len(run.joints) - 1 for run in collision_runs)} stock barrier modules "
                  f"with static collision across {len(collision_runs)} run(s).", flush=True)
        fence_bays = sum(len(run.joints) - 1 for run in barrier_runs if run.fenced or run.fence_only)
        if fence_bays:
            print(f"Exported {fence_bays} PMR chain-link fence panel(s) across curve-based fence runs.", flush=True)
    if marshal_posts:
        validate_marshal_references(converted, marshal_posts)
        collision = args.output.with_name(f"{args.output.stem}{MARSHAL_COLLISION_SUFFIX}.i3d")
        write_xml(marshal_collision_scene(collision.stem, marshal_posts), collision)
        validate_marshal_collision(convert_asset(collision, converter, args.game), marshal_posts)
        print(f"Exported {len(marshal_posts)} Northampton marshal post(s) with static collision.", flush=True)
    if buildings:
        validate_building_references(converted, buildings)
        solid = [item for item in buildings if item.collider]
        if solid:
            collision = args.output.with_name(f"{args.output.stem}{BUILDING_COLLISION_SUFFIX}.i3d")
            write_xml(building_collision_scene(collision.stem, solid), collision)
            validate_building_collision(convert_asset(collision, converter, args.game), solid)
        print(f"Exported {len(buildings)} stock building placement(s), with {len(solid)} solid colliders.", flush=True)
    if sandtraps:
        from pmr_sandtraps import sandtrap_collision_scene, validate_sandtrap_collision

        collision = args.output.with_name(f"{args.output.stem}{SANDTRAP_COLLISION_SUFFIX}.i3d")
        write_xml(sandtrap_collision_scene(collision.stem, sandtraps), collision)
        validate_sandtrap_collision(convert_asset(collision, converter, args.game), sandtraps)
        print(f"Exported {len(sandtraps)} gravel sand-trap collision surface(s).", flush=True)
    if kerb_surfaces:
        from pmr_kerb_collision import kerb_collision_scene, validate_kerb_collision

        collision = args.output.with_name(f"{args.output.stem}{KERB_COLLISION_SUFFIX}.i3d")
        write_xml(kerb_collision_scene(collision.stem, kerb_surfaces), collision)
        validate_kerb_collision(convert_asset(collision, converter, args.game), kerb_surfaces)
        print(f"Exported {len(kerb_surfaces)} concrete kerb collision mesh(es).", flush=True)


def convert_asset(path, converter, game, *, source=None):
    command = [str(converter), "-in", str(source or path), "-out", str(path)]
    if game:
        command.extend(["-gamePath", game.as_posix() + "/"])
    conversion = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding="utf-8", errors="replace")
    print("\n".join(dict.fromkeys(conversion.stdout.splitlines())), flush=True)
    shape_file = path.with_suffix(".i3d.shapes")
    if (conversion.returncode or re.search(r"^\s*error\b", conversion.stdout, re.I | re.M)
            or not shape_file.is_file() or not shape_file.stat().st_size):
        raise ValueError(f"GIANTS i3dConverter failed to create shapes for {path.name}. See the output above.")
    converted = xml_root(path)
    shapes = converted.find("Shapes")
    if shapes is None or shapes.get("externalShapesFile") != shape_file.name:
        raise ValueError(f"The converted {path.name} does not reference its generated shapes file.")
    return converted


def validate_exported_track(root, objects, kerb_signatures=None):
    from pmr_fence import FENCE_ALPHA_PARAMS, FENCE_SLOTS, WIRE, fence_surface
    from pmr_track_materials import TEXTURE_SLOTS, asset_surface, is_overlay_surface

    scene = root.find("Scene")
    shapes = scene.findall(".//Shape")
    if len(scene) != 1 or {shape.get("name") for shape in shapes} != {obj.name for obj in objects}:
        raise ValueError("The track I3D needs all selected surfaces under a single scene root.")
    brake_markers = {obj.name for obj in objects if is_brake_marker(obj)}
    files = {entry.get("fileId"): entry.get("filename") for entry in root.findall("Files/File")}
    materials = {entry.get("materialId"): entry for entry in root.findall("Materials/Material")}
    for shape in shapes:
        for material_id in re.split(r"[\s,]+", shape.get("materialIds", "").strip()):
            material = materials.get(material_id)
            if material is not None:
                maps = {item.get("name"): files.get(item.get("fileId")) for item in material.findall("Custommap")}
                shader = files.get(material.get("customShaderId"))
                surface = asset_surface(shader, material.get("customShaderVariation"),
                                        [maps.get(slot) for slot in TEXTURE_SLOTS], kerb_signatures)
                if is_overlay_surface(surface) and material.get("alphaBlending") != "true":
                    raise ValueError(f"The converted overlay material on {shape.get('name')!r} lost alpha blending.")
                if surface:
                    continue
                fence = fence_surface(shader, [maps.get(slot) for slot in FENCE_SLOTS])
                if fence == WIRE:
                    params = {item.get("name"): item.get("value") for item in material.findall("CustomParameter")}
                    if material.get("doubleSided") != "true" or any(
                        float(params.get(key, 0)) != float(value) for key, value in FENCE_ALPHA_PARAMS.items()
                    ):
                        raise ValueError(f"The converted wire mesh on {shape.get('name')!r} lost its two-sided alpha cutout.")
                if fence:
                    continue
                if (shape.get("name") in brake_markers and material.get("diffuseColor")
                        and not material.get("customShaderId")):
                    continue
            raise ValueError(f"The converted track shape {shape.get('name')!r} is missing a PMR asset pack material.")


def package_assets(output, game, objects):
    root = xml_root(output)
    shape_names = {shape.get("name") for shape in root.findall("Scene//Shape")}
    missing = sorted({obj.name for obj in objects} - shape_names)
    if missing:
        raise ValueError(f"The selected terrain meshes are missing from the export: {', '.join(missing)}")
    if not any(node.tag in {"Texture", "Custommap"} for node in root.iter()):
        raise ValueError("The exporter wrote no image maps. Check that the terrain textures are connected to the material inputs.")

    data_dir = (game / "data").resolve() if game else None
    copied = {}
    texture_count = 0
    for entry in root.findall("Files/File"):
        filename = entry.attrib["filename"].replace("\\", "/")
        if filename.startswith("$data/"):
            entry.set("filename", filename)
            continue
        source = (output.parent / filename).resolve()
        if data_dir and source.is_relative_to(data_dir):
            entry.set("filename", "$data/" + source.relative_to(data_dir).as_posix())
        else:
            if not source.is_file():
                raise ValueError(f"The exported I3D references a missing file: {source}")
            if source not in copied:
                folder = "shaders" if source.suffix.lower() == ".xml" else "textures"
                name = re.sub(r"[^a-zA-Z0-9_.-]+", "_", source.name)
                relative = Path(folder) / name
                destination = output.parent / relative
                if destination.exists():
                    digest = hashlib.sha256(str(source).encode()).hexdigest()[:10]
                    relative = relative.with_name(f"{relative.stem}_{digest}{relative.suffix}")
                    destination = output.parent / relative
                destination.parent.mkdir(exist_ok=True)
                shutil.copyfile(source, destination)
                copied[source] = relative.as_posix()
                texture_count += folder == "textures"
            entry.set("filename", copied[source])
        entry.set("relativePath", "true")
    write_xml(root, output)
    print(f"Bundled {texture_count} local texture file(s).", flush=True)


def worker(argv):
    import bpy

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    parser = argparse.ArgumentParser()
    parser.add_argument("--collection", required=True)
    parser.add_argument("--object", action="append", default=[])
    parser.add_argument("--track", action="store_true")
    parser.add_argument("--enable-terrain-cutout", action="store_true")
    parser.add_argument("--asset", default="track_surface")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--exporter", type=Path)
    parser.add_argument("--game", type=Path)
    args = parser.parse_args(argv)
    if args.enable_terrain_cutout:
        enable_terrain_cutout(bpy.context)
    kerb_signatures = None
    barrier_runs = ()
    marshal_posts = ()
    buildings = ()
    trees = ()
    sandtraps = ()
    if args.track:
        from pmr_marshal_posts import read_marshal_posts
        from pmr_stock_barriers import read_barrier_runs
        from pmr_stock_buildings import read_buildings
        from pmr_stock_trees import read_tree_placements
        from pmr_sandtraps import read_sandtraps
        from pmr_track_materials import TEST_TEXTURES, game_kerbs, material_signature, test_kerbs

        kerbs = test_kerbs(TEST_TEXTURES, require_files=False)
        if args.game and (args.game / "data/tracks").is_dir():
            installed, _ = game_kerbs(args.game)
            kerbs.extend(installed)
        kerb_signatures = {material_signature([str(path) for path in kerb.paths]):
                           kerb.name for kerb in reversed(kerbs)}
        if args.collection == "track":
            barrier_runs = read_barrier_runs(bpy, args.game)
            from pmr_armco import build_armco_runs
            from pmr_fence import build_fence_runs

            build_fence_runs(bpy, args.game, barrier_runs)
            build_armco_runs(bpy, args.game, barrier_runs)
            marshal_posts = read_marshal_posts(bpy, args.game)
            buildings = read_buildings(bpy, args.game)
            trees = read_tree_placements(bpy, args.game)
            sandtraps = read_sandtraps(bpy)
    objects, images = preflight(bpy, args.collection, args.object, track=args.track, asset=args.asset, game=args.game,
                                kerb_signatures=kerb_signatures)
    if args.output:
        export_blender(bpy, args, objects, images, kerb_signatures, barrier_runs, marshal_posts, buildings, trees,
                       sandtraps)


def run_blender(args, output=None):
    blender = args.blender or PROGRAM_FILES / f"Blender Foundation/Blender {args.blender_version}/blender.exe"
    command = [str(blender), "--background", "--factory-startup", "--disable-autoexec", str(args.blend),
               "--python-exit-code", "1", "--python", str(Path(__file__).resolve()), "--", "--worker",
               "--collection", args.collection, "--asset", args.asset]
    if args.track:
        command.append("--track")
    if args.enable_terrain_cutout:
        command.append("--enable-terrain-cutout")
    for name in args.object or []:
        command.extend(["--object", name])
    for option, value in (("--output", output), ("--exporter", args.exporter), ("--game", args.game)):
        if value is not None:
            command.extend([option, str(value)])
    result = subprocess.run(command)
    if result.returncode:
        raise ValueError(f"Blender exited with code {result.returncode}. See the export diagnostics above.")


def main(argv=None, *, build_terrain_cutout=False, announce=True):
    from pmr_staging import staging_directory

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blend", required=True, type=Path, help="Saved Blender file")
    parser.add_argument("--mod", type=Path, help="PMR mod folder containing modDesc.xml")
    parser.add_argument("--track", action="store_true", help="Bake and export the track surfaces in a collection")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--collection", help="Exact Blender collection name (default: terrain, or track with --track)")
    selection.add_argument("--object", action="append", help="Exact terrain mesh object name. Repeat for multiple meshes.")
    blender = parser.add_mutually_exclusive_group()
    blender.add_argument("--blender-version", choices=("4.5", "4.0"), default="4.5", help="Installed Blender version (default: 4.5)")
    blender.add_argument("--blender", type=Path, help="Path to a specific Blender executable")
    parser.add_argument("--exporter", type=Path, help="PMR GIANTS exporter folder. Defaults to Blender's io_export_i3d add-on.")
    parser.add_argument("--game", type=Path, help="PMR install folder. Defaults to the standard Steam location if present.")
    parser.add_argument("--asset", help="Asset name in the mod (default: terrain_mesh, or track_surface with --track)")
    parser.add_argument("--validate-only", action="store_true", help="Check the Blender selection without writing any files")
    parser.add_argument("--replace", action="store_true", help="Replace a previous export with this asset name")
    args = parser.parse_args(argv)
    args.enable_terrain_cutout = build_terrain_cutout
    kind = "track" if args.track else "terrain"
    if args.track and args.object:
        parser.error("--track requires a collection. Use --collection to override the default name 'track'.")
    args.collection = args.collection or kind
    if args.asset is None:
        args.asset = "track_surface" if args.track else "terrain_mesh"
    if not args.validate_only and args.mod is None:
        parser.error("--mod is required for an export.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_]*", args.asset) or re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", args.asset):
        parser.error("--asset must be a valid Windows folder name using lowercase letters, digits and underscores.")
    args.blend = args.blend.resolve()
    if args.blend.suffix.lower() != ".blend" or not args.blend.is_file():
        parser.error(f"Pass a saved .blend file: {args.blend}")
    if args.game is None and (DEFAULT_GAME / "data").is_dir():
        args.game = DEFAULT_GAME
    try:
        for option in ("game", "exporter", "blender"):
            path = getattr(args, option)
            if path is not None:
                setattr(args, option, path.resolve(strict=True))
        if args.validate_only:
            run_blender(args)
            return
        master = master_scene(args.mod.resolve())
        terrain_group(xml_root(master))
        terrain = master.parent / "terrain"
        if terrain.resolve() != terrain:
            raise ValueError(f"Terrain directory must be inside the mod: {terrain}")
        target = terrain / args.asset
        if (target.exists() or target.is_symlink()) and not args.replace:
            raise FileExistsError(f"Terrain output already exists: {target}. Use --replace to re-export it.")
        terrain.mkdir(exist_ok=True)
        with staging_directory(terrain, ".terrain-export-") as directory:
            bundle = directory / args.asset
            bundle.mkdir()
            run_blender(args, bundle / f"{args.asset}.i3d")
            with staging_directory(master.parent, ".terrain-master-") as master_stage:
                publish(master, target, bundle, master_stage / "master.i3d", args.replace)
    except (OSError, ValueError, KeyError, ET.ParseError) as error:
        parser.exit(1, f"{kind.capitalize()} export failed. {error}\n")
    if announce:
        print(f"Exported {kind} asset: {target / (args.asset + '.i3d')}")
        print(f"Open the lit track scene in GIANTS Editor: {master}")


if __name__ == "__main__":
    if "--" in sys.argv and sys.argv[sys.argv.index("--") + 1:][:1] == ["--worker"]:
        try:
            worker(sys.argv[sys.argv.index("--") + 2:])
        except (OSError, ValueError, KeyError, ET.ParseError) as error:
            print(error, file=sys.stderr, flush=True)
            sys.exit(1)
    else:
        main()
