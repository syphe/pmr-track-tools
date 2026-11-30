"""Build the Blender Asset Browser library from the local PMR game and Test Track data."""

import argparse
from array import array
from pathlib import Path
import sys
from uuid import UUID, uuid5

import bpy


TRACKS = Path(__file__).resolve().parent
sys.path.insert(0, str(TRACKS))
from pmr_track_materials import (
    DEFAULT_GAME, KERB_UV_PROPERTY, PAINT_MAPPINGS, PAINT_NAME, PAINT_SHADER, PAINT_TEXTURES, PAINT_UV,
    PAINT_UV_PROPERTY, SHADER, SHADER_MAPPINGS, SURFACES, TEST_TEXTURES, TEXTURE_SLOTS, game_kerbs,
    kerb_texture_files, test_kerbs,
)
from pmr_kerb_index import write_kerb_index
from pmr_marshal_posts import BOX_EDGES, HUT_NAME, MARSHAL_COLOR, MARSHAL_GUIDE, hut_vertices, stock_hut_scene
from pmr_stock_barriers import STOCK_BARRIERS, STOCK_MODEL
from pmr_stock_buildings import BUILDING_GUIDE, BUILDINGS, GUIDE_COLOR, PREVIEW_DIR, building_bounds, guide_geometry

DEFAULT_LIBRARY = TRACKS / "PMR Track Materials"
CATALOG_NAMESPACE = UUID("c61dc814-2edc-4f8f-bfeb-dae4c601ab30")
MATERIALS = "Surface Materials"
CURVES = "Drag onto Track Tools"
KERB_MATERIALS = MATERIALS + "/Kerbs"
PAINT_MATERIALS = MATERIALS + "/Road Markings"
KERB_CURVES = CURVES + "/Kerbs"
BARRIER_GUIDES = "Barrier Placement"
MARSHAL_GUIDES = "Trackside Placement"

def add_node(tree, node_type, label, x, y):
    node = tree.nodes.new(node_type)
    node.label = label
    node.location = (x, y)
    return node


def catalog_id(name):
    return str(uuid5(CATALOG_NAMESPACE, name))


def mark_asset(data, catalog, description, surface):
    data.asset_mark()
    metadata = data.asset_data
    metadata.catalog_id = catalog_id(catalog)
    metadata.description = description
    metadata.tags.new("PMR")
    metadata.tags.new(surface)


def strip_coordinates(tree, uv, mapping):
    length_scale, width_scale, width_offset, along_v = mapping
    axes = add_node(tree, "ShaderNodeSeparateXYZ", "Strip length (U) and width (V)", -1040, 150)
    tree.links.new(uv, axes.inputs[0])
    length = add_node(tree, "ShaderNodeMath", "Repeats along the strip", -850, 270)
    length.operation = "MULTIPLY"
    length.inputs[1].default_value = -length_scale if along_v else length_scale
    tree.links.new(axes.outputs["X"], length.inputs[0])
    width = add_node(tree, "ShaderNodeMath", "Painted strip across the profile", -850, 60)
    width.operation = "MULTIPLY_ADD"
    width.inputs[1].default_value = width_scale
    width.inputs[2].default_value = width_offset
    tree.links.new(axes.outputs["Y"], width.inputs[0])
    result = add_node(tree, "ShaderNodeCombineXYZ", "Strip texture UV", -670, 220)
    tree.links.new(length.outputs[0], result.inputs["Y" if along_v else "X"])
    tree.links.new(width.outputs[0], result.inputs["X" if along_v else "Y"])
    return result.outputs[0]


def build_material(surface, paths, metres, *, catalog=MATERIALS, note="", strip_uv=None, paint=False):
    material = bpy.data.materials.new(f"PMR {surface}")
    material.use_nodes = True
    tree = material.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.location = (600, 160)
    tree.nodes.get("Material Output").location = (930, 160)

    if metres is None:
        x = -1240 if strip_uv else -880
        coordinates = add_node(tree, "ShaderNodeTexCoord", "Mesh UVs", x, 150).outputs["UV"]
    else:
        position = add_node(tree, "ShaderNodeNewGeometry", "World position", -1050, 150)
        scale = add_node(tree, "ShaderNodeVectorMath", f"Repeat every {metres:g} m", -830, 150)
        scale.operation = "SCALE"
        scale.inputs["Scale"].default_value = 1 / metres
        tree.links.new(position.outputs["Position"], scale.inputs[0])
        coordinates = scale.outputs["Vector"]

    if strip_uv:
        coordinates = strip_coordinates(tree, coordinates, strip_uv)
        material[PAINT_UV_PROPERTY if paint else KERB_UV_PROPERTY] = strip_uv

    material["customShader"] = PAINT_SHADER if paint else SHADER
    material["customMappings"] = PAINT_MAPPINGS if paint else SHADER_MAPPINGS
    material["customShaderVariation"] = "basic"
    material["customParameter_layer1_base_tiling"] = f"1 1 1 {metres or 1:g}"
    material["customParameter_layer1_base_switch_to_world_uv"] = "1" if metres is not None else "0"
    material["customParameter_layer1_base_albedo_tint_intensity"] = "0"
    material["customParameter_layer1_base_use_metalness"] = "0"
    material["customParameter_layer1_base_normal_intensity"] = "1"
    textures = []
    for index, (label, slot, path) in enumerate(zip(
        ("Albedo", "Occlusion / Roughness / Height", "Normal"),
        TEXTURE_SLOTS, paths,
    )):
        image = bpy.data.images.load(str(path), check_existing=True)
        image.colorspace_settings.name = "sRGB" if index == 0 else "Non-Color"
        node = add_node(tree, "ShaderNodeTexImage", label, -550, 340 - index * 340)
        node.name = slot
        node.image = image
        tree.links.new(coordinates, node.inputs["Vector"])
        material[f"customTexture_{slot}"] = path.as_posix()
        textures.append(node)

    albedo, orh, normal = textures
    tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    channels = add_node(tree, "ShaderNodeSeparateColor", "Roughness from green", -170, 30)
    tree.links.new(orh.outputs["Color"], channels.inputs["Color"])
    tree.links.new(channels.outputs["Green"], shader.inputs["Roughness"])
    normal_map = add_node(tree, "ShaderNodeNormalMap", "Surface normal", -170, -310)
    normal_color = normal.outputs["Color"]
    if strip_uv and strip_uv[3]:
        split = add_node(tree, "ShaderNodeSeparateColor", "Texture tangent axes", -300, -590)
        invert = add_node(tree, "ShaderNodeMath", "Texture V points against mesh U", -100, -660)
        invert.operation = "SUBTRACT"
        invert.inputs[0].default_value = 1
        rotated = add_node(tree, "ShaderNodeCombineColor", "Mesh tangent axes", 120, -590)
        tree.links.new(normal_color, split.inputs["Color"])
        tree.links.new(split.outputs["Green"], invert.inputs[1])
        tree.links.new(invert.outputs[0], rotated.inputs["Red"])
        tree.links.new(split.outputs["Red"], rotated.inputs["Green"])
        tree.links.new(split.outputs["Blue"], rotated.inputs["Blue"])
        normal_color = rotated.outputs["Color"]
        normal_map.location = (340, -310)
    tree.links.new(normal_color, normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    if paint:
        material.surface_render_method = "BLENDED"
        material.use_backface_culling = True
        material["customParameter_use_alpha_from_albedo"] = "1"
        material["customParameter_use_output_multiply_by_alpha"] = "1"
        material["customParameter_layer1_base_normal_intensity"] = "0.18"
        material["customParameter_layer1_broad_switch_on_broad_albedo"] = "0"
        material["customParameter_layer1_broad_use_broad_roughness"] = "0"
        normal_map.inputs["Strength"].default_value = 0.18
        tree.links.new(albedo.outputs["Alpha"], shader.inputs["Alpha"])
    mark_asset(material, catalog, note or f"{surface} using PMR1 Test Track textures and the PMR terrain shader.", surface)
    return material, albedo.image


def geometry_group(name):
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    return group


def named_attribute(group, data_type, name, x, y):
    node = add_node(group, "GeometryNodeInputNamedAttribute", name, x, y)
    node.data_type = data_type
    node.inputs["Name"].default_value = name
    return node.outputs


def store_attribute(group, geometry, data_type, name, x):
    node = add_node(group, "GeometryNodeStoreNamedAttribute", name, x, 180)
    node.domain = "CORNER"
    node.data_type = data_type
    node.inputs["Name"].default_value = name
    group.links.new(geometry, node.inputs["Geometry"])
    return node


def fit_pmr_uv(group, uv, x):
    # PMR's binary format only accepts UVs within [-32, 32]. Shift whole
    # faces by integer repeats so interpolation and tangents stay intact.
    center = add_node(group, "GeometryNodeFieldOnDomain", "UV center of each face", x - 640, -620)
    center.data_type = "FLOAT_VECTOR"
    center.domain = "FACE"
    group.links.new(uv, center.inputs["Value"])
    offset = add_node(group, "ShaderNodeVectorMath", "Center the UV range", x - 440, -620)
    offset.operation = "ADD"
    offset.inputs[1].default_value = (16, 16, 0)
    group.links.new(center.outputs["Value"], offset.inputs[0])
    snap = add_node(group, "ShaderNodeVectorMath", "Shift by whole repeats", x - 240, -620)
    snap.operation = "SNAP"
    snap.inputs[1].default_value = (32, 32, 1)
    group.links.new(offset.outputs["Vector"], snap.inputs[0])
    bounded = add_node(group, "ShaderNodeVectorMath", "Keep UV interpolation per face", x - 40, -370)
    bounded.operation = "SUBTRACT"
    group.links.new(uv, bounded.inputs[0])
    group.links.new(snap.outputs["Vector"], bounded.inputs[1])
    return bounded.outputs["Vector"]


def build_export_channels():
    group = geometry_group("PMR Terrain Mesh Attributes")
    inputs = add_node(group, "NodeGroupInput", "", -1090, 180)
    geometry = inputs.outputs["Geometry"]
    legacy_uv = named_attribute(group, "FLOAT_VECTOR", "UVMap", -1090, -60)["Attribute"]
    primary_uv = legacy_uv
    for index, name in enumerate(("UVMap00", "UVMap01", "UVMap02")):
        x = index * 1100
        existing = named_attribute(group, "FLOAT_VECTOR", name, x - 1040, -290)
        choice = add_node(group, "GeometryNodeSwitch", f"Keep existing {name}", x - 840, -90)
        choice.input_type = "VECTOR"
        group.links.new(existing["Exists"], choice.inputs["Switch"])
        group.links.new(existing["Attribute"], choice.inputs["True"])
        group.links.new(primary_uv, choice.inputs["False"])
        store = store_attribute(group, geometry, "FLOAT2", name, x)
        group.links.new(fit_pmr_uv(group, choice.outputs["Output"], x), store.inputs["Value"])
        geometry = store.outputs["Geometry"]
        if index == 0:
            primary_uv = choice.outputs["Output"]

    # Leave the three PMR maps as the first UV channels for the exporter.
    remove = add_node(group, "GeometryNodeRemoveAttribute", "Remove old Track Tools UV name", 2460, 180)
    remove.inputs["Name"].default_value = "UVMap"
    group.links.new(geometry, remove.inputs["Geometry"])
    existing = named_attribute(group, "FLOAT_COLOR", "vertexcolor", 2460, -250)
    choice = add_node(group, "GeometryNodeSwitch", "Keep existing vertex colors", 2700, -90)
    choice.input_type = "RGBA"
    choice.inputs["False"].default_value = (0, 0, 0, 1)
    group.links.new(existing["Exists"], choice.inputs["Switch"])
    group.links.new(existing["Attribute"], choice.inputs["True"])
    store = store_attribute(group, remove.outputs["Geometry"], "BYTE_COLOR", "vertexcolor", 2930)
    group.links.new(choice.outputs["Output"], store.inputs["Value"])
    output = add_node(group, "NodeGroupOutput", "", 3160, 180)
    group.links.new(store.outputs["Geometry"], output.inputs["Geometry"])
    return group


def build_modifier(surface, material, export_channels, catalog=CURVES):
    group = geometry_group(f"Apply PMR {surface}")
    group.is_modifier = True
    socket = group.interface.new_socket(name="Material", in_out="INPUT", socket_type="NodeSocketMaterial")
    socket.default_value = material
    inputs = add_node(group, "NodeGroupInput", "", 0, 0)
    channels = add_node(group, "GeometryNodeGroup", "UVs and vertex color for PMR", 200, 0)
    channels.node_tree = export_channels
    assign = add_node(group, "GeometryNodeSetMaterial", "Apply surface", 410, 0)
    output = add_node(group, "NodeGroupOutput", "", 620, 0)
    group.links.new(inputs.outputs["Geometry"], channels.inputs["Geometry"])
    group.links.new(channels.outputs["Geometry"], assign.inputs["Geometry"])
    group.links.new(inputs.outputs["Material"], assign.inputs["Material"])
    group.links.new(assign.outputs["Geometry"], output.inputs["Geometry"])
    mark_asset(group, catalog, f"Drop onto the generated Track Tools mesh to apply {surface}.", surface)
    return group


def image_thumbnail(image, size=128):
    # Show the source texture in the browser without packing the texture files.
    thumbnail = image.copy()
    try:
        thumbnail.scale(size, size)
        return list(thumbnail.pixels[:])
    finally:
        bpy.data.images.remove(thumbnail)
        image.buffers_free()


def set_previews(pixels, assets):
    for asset in assets:
        preview = asset.preview_ensure()
        preview.image_size = (128, 128)
        preview.image_pixels_float = pixels


def build_edge_paint(game):
    paths = tuple((game / "data" / name).resolve(strict=True) for name in PAINT_TEXTURES)
    material, albedo = build_material(
        PAINT_NAME, paths, None, catalog=PAINT_MATERIALS, strip_uv=PAINT_UV, paint=True,
        note="Stock Ruapuna white road paint. UV U runs along the strip and V from 0 to 1 across it.",
    )
    width, height = albedo.size
    pixels = array("f", [0]) * (width * height * 4)
    albedo.pixels.foreach_get(pixels)
    background = (0.038, 0.045, 0.055)
    preview = list((*background, 1)) * 128 ** 2
    _, span, start, _ = PAINT_UV
    for y in range(39, 89):
        across = int((start + span * (y - 39) / 49) * width)
        for x in range(128):
            index = 4 * ((height - 1 - x * height // 128) * width + across)
            alpha = pixels[index + 3]
            target = 4 * (y * 128 + x)
            preview[target:target + 3] = [color * (1 - alpha) + pixels[index + i] * alpha
                                          for i, color in enumerate(background)]
    set_previews(preview, (material,))
    albedo.buffers_free()


def build_barrier_footprint():
    group = geometry_group("PMR Barrier Footprint")
    group.is_modifier = True
    for name, description in (
        ("Module Length", "Nominal length of a stock PMR section. Endpoints stay at the curve ends."),
        ("Footprint Width", "Measured width of the stock PMR section."),
    ):
        socket = group.interface.new_socket(name=name, in_out="INPUT", socket_type="NodeSocketFloat")
        socket.subtype = "DISTANCE"
        socket.default_value = 1
        socket.min_value = 0.05
        socket.description = description
    ground = group.interface.new_socket(name="Ground", in_out="INPUT", socket_type="NodeSocketObject")
    ground.description = "Optional terrain object to project the wire outline onto."

    links = group.links
    inputs = add_node(group, "NodeGroupInput", "", -850, 200)
    spline = add_node(group, "GeometryNodeSplineLength", "Run length", -850, -40)
    ratio = add_node(group, "ShaderNodeMath", "Length in stock sections", -650, -40)
    ratio.operation = "DIVIDE"
    links.new(spline.outputs["Length"], ratio.inputs[0])
    links.new(inputs.outputs["Module Length"], ratio.inputs[1])
    round_bays = add_node(group, "ShaderNodeMath", "Whole sections", -460, -40)
    round_bays.operation = "ROUND"
    links.new(ratio.outputs[0], round_bays.inputs[0])
    end_point = add_node(group, "ShaderNodeMath", "One more point than sections", -260, -40)
    end_point.operation = "ADD"
    end_point.inputs[1].default_value = 1
    links.new(round_bays.outputs[0], end_point.inputs[0])
    count = add_node(group, "ShaderNodeMath", "At least two endpoints", -60, -40)
    count.operation = "MAXIMUM"
    count.inputs[1].default_value = 2
    links.new(end_point.outputs[0], count.inputs[0])
    resample = add_node(group, "GeometryNodeResampleCurve", "Divide the run into sections", 150, 220)
    resample.mode = "COUNT"
    links.new(inputs.outputs["Geometry"], resample.inputs["Curve"])
    links.new(count.outputs[0], resample.inputs["Count"])

    target = add_node(group, "GeometryNodeObjectInfo", "Ground in guide coordinates", -620, -330)
    target.transform_space = "RELATIVE"
    links.new(inputs.outputs["Ground"], target.inputs["Object"])
    position = add_node(group, "GeometryNodeInputPosition", "Section joints", -620, -620)
    above = add_node(group, "ShaderNodeVectorMath", "Start above the ground", -410, -620)
    above.operation = "ADD"
    above.inputs[1].default_value = (0, 0, 50)
    links.new(position.outputs["Position"], above.inputs[0])
    ray = add_node(group, "GeometryNodeRaycast", "Find ground elevation", -180, -420)
    ray.inputs["Ray Direction"].default_value = (0, 0, -1)
    ray.inputs["Ray Length"].default_value = 100
    links.new(target.outputs["Geometry"], ray.inputs["Target Geometry"])
    links.new(above.outputs["Vector"], ray.inputs["Source Position"])
    drape = add_node(group, "GeometryNodeSetPosition", "Project only where ground is found", 380, 220)
    drape.inputs["Offset"].default_value = (0, 0, 0.03)
    links.new(resample.outputs["Curve"], drape.inputs["Geometry"])
    links.new(ray.outputs["Is Hit"], drape.inputs["Selection"])
    links.new(ray.outputs["Hit Position"], drape.inputs["Position"])

    # Widen a cross-section line to the stock footprint. Only its edges
    # survive, so this guide has no renderable model.
    profile = add_node(group, "GeometryNodeCurvePrimitiveLine", "Width across the run", 170, -230)
    profile.inputs["Start"].default_value = (-0.5, 0, 0)
    profile.inputs["End"].default_value = (0.5, 0, 0)
    footprint = add_node(group, "GeometryNodeCurveToMesh", "Section outlines", 610, 220)
    links.new(drape.outputs["Geometry"], footprint.inputs["Curve"])
    links.new(profile.outputs["Curve"], footprint.inputs["Profile Curve"])
    links.new(inputs.outputs["Footprint Width"], footprint.inputs["Scale"])
    wire = add_node(group, "GeometryNodeDeleteGeometry", "Keep wire edges", 820, 220)
    wire.domain = "FACE"
    wire.mode = "ONLY_FACE"
    links.new(footprint.outputs["Mesh"], wire.inputs["Geometry"])
    output = add_node(group, "NodeGroupOutput", "", 1040, 220)
    links.new(wire.outputs["Geometry"], output.inputs["Geometry"])
    return group


def barrier_preview(width, length, color):
    pixels = list((0.045, 0.06, 0.08, 1.0)) * (128 * 128)
    inset = 16
    interval = 32
    half_width = max(4, round(interval * width / length / 2))
    for x in range(inset, 128 - inset + 1):
        middle = 42 + (x - inset) // 2
        if (x - inset) % interval < 2:
            stroke = range(middle - half_width, middle + half_width + 1)
        else:
            stroke = (middle - half_width, middle - half_width + 1, middle + half_width)
        for y in stroke:
            offset = (y * 128 + x) * 4
            pixels[offset:offset + 4] = color
    return pixels


def build_barrier_guides(game):
    footprint = build_barrier_footprint()
    settings = {item.name: item.identifier for item in footprint.interface.items_tree
                if item.item_type == "SOCKET" and item.in_out == "INPUT"}
    for stock in STOCK_BARRIERS:
        if not (game / stock.path[1:]).is_file():
            raise FileNotFoundError(f"Missing stock PMR barrier {stock.path} under {game}.")
        label = f"PMR {stock.name} Barrier Run"
        curve = bpy.data.curves.new(label, "CURVE")
        curve.dimensions = "3D"
        curve.twist_mode = "Z_UP"
        spline = curve.splines.new("POLY")
        spline.points.add(1)
        spline.points[0].co = (0, 0, 0, 1)
        spline.points[1].co = (3 * stock.length, 0, 0, 1)
        obj = bpy.data.objects.new(label, curve)
        bpy.context.scene.collection.objects.link(obj)
        obj.show_in_front = True
        obj.display_type = "WIRE"
        obj.color = stock.preview_color
        obj[STOCK_MODEL] = stock.path
        guide = obj.modifiers.new("Stock Barrier Footprint", "NODES")
        guide.node_group = footprint
        guide[settings["Module Length"]] = stock.length
        guide[settings["Footprint Width"]] = stock.width
        mark_asset(obj, BARRIER_GUIDES,
                   f"Editable wire guide for {stock.path}. Extend the open curve in Edit Mode.", stock.name)
        set_previews(barrier_preview(stock.width, stock.length, stock.preview_color), (obj,))


def build_wire_guide(name, vertices, color):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, BOX_EDGES, [])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.show_in_front = True
    obj.display_type = "WIRE"
    obj.color = color
    return obj


def load_building_preview(obj, path):
    with bpy.context.temp_override(id=obj):
        result = bpy.ops.ed.lib_id_load_custom_preview(filepath=str(path.resolve(strict=True)))
    if result != {"FINISHED"}:
        raise ValueError(f"Could not load the building preview at {path}.")


def build_marshal_guide(game, previews):
    stock_hut_scene(game)
    obj = build_wire_guide("PMR Marshal Tower", hut_vertices(), MARSHAL_COLOR)
    obj[MARSHAL_GUIDE] = True
    mark_asset(obj, MARSHAL_GUIDES,
               "Ground-level footprint for the Northampton marshal hut. Place and rotate around Z, then build.",
               "Marshal")

    load_building_preview(obj, previews / f"{HUT_NAME}.png")


def build_building_guides(game, previews):
    bounds = building_bounds(previews)
    catalogs = set()
    for building in BUILDINGS:
        building.source_path(game)
        _, vertices = guide_geometry(building, bounds[building.key])
        catalog = f"{MARSHAL_GUIDES}/{building.category}"
        obj = build_wire_guide(f"PMR {building.name}", vertices, GUIDE_COLOR)
        obj[BUILDING_GUIDE] = building.key
        mark_asset(obj, catalog, f"Ground-level guide for the stock {building.name}. Place, rotate, and build.",
                   building.category)
        load_building_preview(obj, previews / f"{building.key}.png")
        catalogs.add(catalog)
    return catalogs


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--textures", type=Path, default=TEST_TEXTURES,
                        help="Terrain texture folder from an extracted PMR1 Test Track")
    parser.add_argument("--game", type=Path, default=DEFAULT_GAME,
                        help="Project Motor Racing installation for additional kerb textures")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_LIBRARY, help="Asset library directory")
    parser.add_argument("--building-previews", type=Path, default=PREVIEW_DIR, help="Building thumbs and bounds")
    args = parser.parse_args(argv)
    game = args.game.resolve()
    installed_kerbs, installed_textures = game_kerbs(game)
    test_textures = args.textures.resolve(strict=True)
    kerbs = test_kerbs(test_textures) + installed_kerbs

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.filepaths.save_version = 0
    export_channels = build_export_channels()
    for name, sources in SURFACES.items():
        paths = tuple((test_textures / f"{stem}.dds").resolve(strict=True) for stem in sources[:3])
        material, albedo = build_material(name, paths, sources[3])
        modifier = build_modifier(name, material, export_channels)
        if name == "Kerb":
            # Preserve existing library links while showing Kerb Flat in the browser.
            for data in (material, modifier):
                data.asset_clear()
                data.use_fake_user = True
            continue
        set_previews(image_thumbnail(albedo), (material, modifier))

    build_barrier_guides(game)
    build_marshal_guide(game, args.building_previews)
    build_edge_paint(game)
    catalogs = {MATERIALS, CURVES, KERB_MATERIALS, KERB_CURVES, BARRIER_GUIDES, MARSHAL_GUIDES, PAINT_MATERIALS}
    catalogs.update(build_building_guides(game, args.building_previews))
    albedo_previews = {}
    for kerb in kerbs:
        subcatalog = kerb.catalog if kerb.uv else f"{kerb.catalog}/Original UV Layout"
        material_catalog = f"{KERB_MATERIALS}/{subcatalog}"
        note = f"{kerb.note}. Source: {kerb.paths[0].name}."
        material, albedo = build_material(kerb.name, kerb.paths, None, catalog=material_catalog,
                                          note=note, strip_uv=kerb.uv)
        catalogs.add(material_catalog)
        assets = [material]
        if kerb.uv:
            modifier_catalog = f"{KERB_CURVES}/{kerb.catalog}"
            assets.append(build_modifier(kerb.name, material, export_channels, modifier_catalog))
            catalogs.add(modifier_catalog)
        if kerb.paths[0] not in albedo_previews:
            albedo_previews[kerb.paths[0]] = image_thumbnail(albedo)
        set_previews(albedo_previews[kerb.paths[0]], assets)

    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    source_textures = [
        ("PMR Test Track", test_textures, kerb_texture_files(test_textures)),
        ("Steam", game, installed_textures),
    ]
    write_kerb_index(output / "Kerb Texture Index.html", kerbs, source_textures, albedo_previews)
    (output / "blender_assets.cats.txt").write_text(
        "VERSION 1\n\n" + "".join(f"{catalog_id(name)}:{name}:{name.rsplit('/', 1)[-1]}\n"
                                  for name in sorted(catalogs)),
        encoding="utf-8",
    )
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "PMR Track Materials.blend"),
                               relative_remap=False, compress=True)
    print(f"Indexed {sum(len(paths) for _, _, paths in source_textures)} textures and built {len(kerbs)} kerb materials.")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
