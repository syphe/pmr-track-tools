"""Render local PMR stock geometry for the Blender Asset Browser."""

import argparse
from functools import cache
import json
from math import radians
from pathlib import Path
import struct
import sys
from xml.etree import ElementTree as ET

import bpy
from mathutils import Euler, Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pmr_marshal_posts import HUT_NAME, STOCK_HUT, STOCK_SCENE
from pmr_stock_buildings import BUILDINGS, PREVIEW_DIR, Building
from pmr_track_materials import DEFAULT_GAME


def file_path(data, scene, name):
    path = data / name[6:] if name.startswith("$data/") else scene.parent / name
    if path.suffix.lower() == ".png" and not path.is_file() and path.with_suffix(".dds").is_file():
        return path.with_suffix(".dds")
    return path.resolve(strict=True)


@cache
def xml_scene(path):
    root = ET.parse(path).getroot()
    files = {entry.get("fileId"): entry.get("filename") for entry in root.findall("Files/File")}
    materials = {entry.get("materialId"): entry for entry in root.findall("Materials/Material")}
    return root, files, materials


@cache
def shape_records(path):
    from i3d_shapes_reader import RawEntity, parse_shapes_bytes

    raw = path.read_bytes()
    if raw[0] != 12:
        raise ValueError(f"Expected PMR version 12 shapes at {path}")
    # PMR shares the v10 container and adds a word before each shape's subsets.
    records = parse_shapes_bytes(b"\x0a" + raw[1:]).entities
    shapes = {}
    for record in records:
        if record.entity_type.name != "SHAPE":
            continue
        name_length = struct.unpack_from("<I", record.data)[0]
        shape_header = (name_length + 7) & ~3
        shape_id = str(struct.unpack_from("<I", record.data, shape_header)[0])
        offset = shape_header + 40
        shapes[shape_id] = RawEntity(record.type, record.data[:offset] + record.data[offset + 4:])
    return shapes


def transform(node):
    position = Vector(map(float, node.get("translation", "0 0 0").split()))
    rotation = Euler(tuple(radians(float(angle)) for angle in node.get("rotation", "0 0 0").split()), "XYZ")
    scale = Vector(map(float, node.get("scale", "1 1 1").split()))
    return Matrix.LocRotScale(position, rotation, scale)


def model_parts(data, source, node_name, *, strip_hut_rotation=False):
    root, _, _ = xml_scene(source)
    scene = root.find("Scene")
    model = next((node for node in scene.iter() if node.get("name") == node_name), None) if node_name else scene
    if model is None:
        raise ValueError(f"Missing {node_name!r} in {source}")

    def walk(path, node, parent, ignore_transform=False):
        name = node.get("name", "").lower()
        if node.get("visibility") == "false" or node.get("static") == "true" or any(
                marker in name for marker in ("occluder", "shadowbox", "_csm")):
            return
        frame = parent if ignore_transform else parent @ transform(node)
        if node.tag == "Shape":
            yield path, node, frame
        elif node.tag == "ReferenceNode":
            _, files, _ = xml_scene(path)
            reference = file_path(data, path, files[node.attrib["referenceId"]])
            referenced_root, _, _ = xml_scene(reference)
            yield from walk(reference, referenced_root.find("Scene"), frame)
        elif node.tag in {"Scene", "TransformGroup"}:
            children = list(node)[:1] if node.get("lodDistance") else node
            for child in children:
                yield from walk(path, child, frame, strip_hut_rotation and node is model)

    return walk(source, model, Matrix.Identity(4), bool(node_name))


def preview_material(data, source, files, item):
    name = f"{source.stem}/{item.get('name')}"
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    tree = material.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = tuple(map(float, item.get("diffuseColor", "0.55 0.55 0.55 1").split()))
    shader.inputs["Roughness"].default_value = 0.72
    texture_id = next((node.get("fileId") for node in item.findall("Custommap")
                       if node.get("name", "").casefold() == "base_color"), None)
    if texture_id is None:
        texture = item.find("Texture")
        texture_id = texture.get("fileId") if texture is not None else None
    if texture_id:
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.load(str(file_path(data, source, files[texture_id])), check_existing=True)
        tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
        cutout = item.find("CustomParameter[@name='use_alpha']")
        if cutout is not None and cutout.get("value") == "1":
            cutoff = tree.nodes.new("ShaderNodeMath")
            cutoff.operation = "GREATER_THAN"
            cutoff.inputs[1].default_value = 0.5
            tree.links.new(texture.outputs["Alpha"], cutoff.inputs[0])
            tree.links.new(cutoff.outputs[0], shader.inputs["Alpha"])
    return material


def preview_mesh(data, path, node, frame):
    from i3d_shapes_models import parse_shape_entity

    root, files, materials = xml_scene(path)
    shapes_path = path.parent / root.find("Shapes").attrib["externalShapesFile"]
    shape = parse_shape_entity(shape_records(shapes_path)[node.attrib["shapeId"]], 10)
    xyz = [frame @ Vector((v.x, v.y, v.z)) for v in shape.positions]
    points = [Vector((p.x, -p.z, p.y)) for p in xyz]
    faces = [(t.p1 - 1, t.p2 - 1, t.p3 - 1) for t in shape.triangles]
    if not faces or not points or max(max(face) for face in faces) >= len(points):
        raise ValueError(f"Invalid preview mesh {shape.name} in {path}")
    mesh = bpy.data.meshes.new(shape.name)
    mesh.from_pydata(points, [], faces)
    if shape.normals:
        for polygon in mesh.polygons:
            polygon.use_smooth = True
        normal_matrix = frame.to_3x3().inverted().transposed()
        normals = [normal_matrix @ Vector((v.x, v.y, v.z)) for v in shape.normals]
        mesh.normals_split_custom_set_from_vertices([(n.x, -n.z, n.y) for n in normals])
    if shape.uv_sets[0]:
        uv = mesh.uv_layers.new(name="UVMap")
        values = [(u.u, u.v) for u in shape.uv_sets[0]]
        for loop, entry in zip(mesh.loops, uv.uv, strict=True):
            entry.vector = values[loop.vertex_index]
    ids = node.get("materialIds", "").replace(",", " ").split()
    for mid in ids:
        mesh.materials.append(preview_material(data, path, files, materials[mid]))
    for index, subset in enumerate(shape.subsets[:len(ids)]):
        for polygon in mesh.polygons[subset.first_index // 3:(subset.first_index + subset.num_indices) // 3]:
            polygon.material_index = index
    obj = bpy.data.objects.new(shape.name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj, points


def render(data, folder, building):
    source = data / "tracks" / building.source
    parts = [preview_mesh(data, *part) for part in model_parts(
        data, source, building.node, strip_hut_rotation=building.key == HUT_NAME)]
    points = [point for _, vertices in parts for point in vertices]
    if not points:
        raise ValueError(f"No renderable geometry for {building.name}")
    low = Vector(tuple(min(coordinates) for coordinates in zip(*points)))
    high = Vector(tuple(max(coordinates) for coordinates in zip(*points)))
    centre = (low + high) / 2
    size = high - low
    if building.key == HUT_NAME and (size - Vector((2.63276, 2.29622, 3.07222))).length > 0.025:
        raise ValueError(f"Northampton hut decode did not match the measured geometry: {tuple(size)}")

    scene = bpy.context.scene
    camera = scene.camera
    view = Vector(building.view).normalized()
    camera.rotation_euler = (-view).to_track_quat("-Z", "Y").to_euler()
    inverse = camera.rotation_euler.to_matrix().transposed()
    extent = [inverse @ (point - centre) for point in points]
    left, right = min(p.x for p in extent), max(p.x for p in extent)
    bottom, top = min(p.y for p in extent), max(p.y for p in extent)
    offset = camera.rotation_euler.to_matrix() @ Vector(((left + right) / 2, (bottom + top) / 2, 0))
    camera.location = centre + offset + view * (size.length * 2 + 3)
    camera.data.ortho_scale = max(right - left, top - bottom) * 1.14
    scene.render.filepath = str(folder / f"{building.key}.png")
    bpy.ops.render.render(write_still=True)
    for obj, _ in parts:
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
    # Export uses GIANTS axes and shifts the stock base to the guide origin.
    return [[low.x, low.z, -high.y], [high.x, high.z, -low.y]]


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decoder", type=Path, required=True, help="Folder containing i3d_shapes_reader.py")
    parser.add_argument("--game", type=Path, default=DEFAULT_GAME)
    parser.add_argument("--output-dir", type=Path, default=PREVIEW_DIR)
    parser.add_argument("--asset", action="append", help="Render just these keys for review")
    args = parser.parse_args(argv)
    sys.path.insert(0, str(args.decoder.resolve(strict=True)))
    folder = args.output_dir.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    building_list = (*BUILDINGS, Building(HUT_NAME, "Northampton Marshal Tower", "", STOCK_SCENE[7:], STOCK_HUT))
    if args.asset and set(args.asset) - {building.key for building in building_list}:
        parser.error("Unknown building key")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 12
    scene.cycles.use_denoising = True
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = True
    scene.view_settings.exposure = 0.8
    scene.world = bpy.data.worlds.new("Preview ambient light")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs[0].default_value = (0.48, 0.55, 0.7, 1)
    scene.world.node_tree.nodes["Background"].inputs[1].default_value = 0.6
    for heading, strength in (((-22, -32, -26), 2.5), ((41, 33, 125), 0.85)):
        light = bpy.data.lights.new("Preview sun", "SUN")
        light.energy = strength
        light.angle = radians(16)
        lamp = bpy.data.objects.new(light.name, light)
        lamp.rotation_euler = tuple(map(radians, heading))
        scene.collection.objects.link(lamp)
    view = bpy.data.cameras.new("Building preview")
    view.type = "ORTHO"
    scene.camera = bpy.data.objects.new(view.name, view)
    scene.collection.objects.link(scene.camera)

    bounds = {}
    bounds_file = folder / "bounds.json"
    if args.asset and bounds_file.is_file():
        bounds = json.loads(bounds_file.read_text(encoding="utf-8"))
    for building in building_list:
        if not args.asset or building.key in args.asset:
            bounds[building.key] = [[round(value, 6) for value in corner]
                                    for corner in render(args.game.resolve() / "data", folder, building)]
            print(f"{building.key}: {bounds[building.key]}", flush=True)
    bounds_file.write_text(json.dumps(bounds, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:])
