"""Build the Blender Asset Browser library from the local PMR game and Test Track data."""

import argparse
from array import array
from math import cos, pi, sin
from pathlib import Path
import sys
from uuid import UUID, uuid5

import bpy


TRACKS = Path(__file__).resolve().parent
sys.path.insert(0, str(TRACKS))
from pmr_track_materials import (
    DEFAULT_GAME, GRID_MARKINGS_NAME, GRID_MARKINGS_TEXTURES, KERB_UV_PROPERTY, PAINT_MAPPINGS, PAINT_NAME,
    I3D_DECAL_LAYER_PROPERTY, MARKING_DECAL_LAYER, PAINT_SHADER, PAINT_TEXTURES, PAINT_UV, PAINT_UV_PROPERTY,
    SHADER, SHADER_MAPPINGS, SURFACES, TEST_TEXTURES, TEXTURE_SLOTS, game_kerbs, kerb_texture_files, test_kerbs,
)
from pmr_kerb_index import write_kerb_index
from pmr_fence import (
    FENCE_NAME, FENCE_PANEL_HEIGHT, build_fence_panel,
)
from pmr_marshal_posts import BOX_EDGES, HUT_NAME, MARSHAL_COLOR, MARSHAL_GUIDE, hut_vertices, stock_hut_scene
from pmr_stock_barriers import (
    FENCED_GUIDE, FOOTPRINT_INDEX, PREVIEW_U, PREVIEW_V, STOCK_BARRIERS, STOCK_MODEL,
)
from pmr_stock_buildings import BUILDING_GUIDE, BUILDINGS, GUIDE_COLOR, PREVIEW_DIR, building_bounds, guide_geometry
from pmr_stock_trees import TREES, build_tree_guide, tree_thumbnail
from pmr_sandtraps import SANDTRAP_GUIDE

DEFAULT_LIBRARY = TRACKS / "PMR Track Materials"
CATALOG_NAMESPACE = UUID("c61dc814-2edc-4f8f-bfeb-dae4c601ab30")
MATERIALS = "Surface Materials"
CURVES = "Drag onto Track Tools"
KERB_MATERIALS = MATERIALS + "/Kerbs"
PAINT_MATERIALS = MATERIALS + "/Road Markings"
KERB_CURVES = CURVES + "/Kerbs"
BARRIER_GUIDES = "Barrier Placement"
MARSHAL_GUIDES = "Trackside Placement"
FENCES = MARSHAL_GUIDES + "/Fences"
TREE_GUIDES = MARSHAL_GUIDES + "/Trees"
SANDTRAPS = MARSHAL_GUIDES + "/Sand Traps"
BRAKE_MARKERS = MARSHAL_GUIDES + "/Brake Markers"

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
        material[I3D_DECAL_LAYER_PROPERTY] = MARKING_DECAL_LAYER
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


def marking_thumbnail(image, uv_region, size=128):
    u0, u1, v0, v1 = uv_region
    width, height = image.size
    source = array("f", [0]) * (width * height * 4)
    image.pixels.foreach_get(source)
    pixels = list((0.075, 0.085, 0.10, 1.0)) * (size * size)
    aspect = (u1 - u0) * width / ((v1 - v0) * height)
    if aspect >= 1:
        draw_width, draw_height = size - 12, max(1, round((size - 12) / aspect))
    else:
        draw_width, draw_height = max(1, round((size - 12) * aspect)), size - 12
    left, bottom = (size - draw_width) // 2, (size - draw_height) // 2
    for y in range(draw_height):
        source_y = min(height - 1, max(0, round((v0 + (y + 0.5) / draw_height * (v1 - v0)) * height)))
        for x in range(draw_width):
            source_x = min(width - 1, max(0, round((u0 + (x + 0.5) / draw_width * (u1 - u0)) * width)))
            source_index = 4 * (source_y * width + source_x)
            target_index = 4 * ((bottom + y) * size + left + x)
            alpha = source[source_index + 3]
            pixels[target_index:target_index + 3] = [
                pixels[target_index + channel] * (1 - alpha) + source[source_index + channel] * alpha
                for channel in range(3)
            ]
    return pixels


def build_grid_markings(test_textures):
    paths = tuple((test_textures / filename).resolve(strict=True) for filename in GRID_MARKINGS_TEXTURES)
    material, albedo = build_material(
        GRID_MARKINGS_NAME, paths, None, catalog=PAINT_MATERIALS, paint=True,
        note="PMR Test Track numbered grid, blank grid box, and checkered line overlay texture.",
    )
    regions = (
        ("PMR Test Track Grid Number Row", (0.0, 0.625, 0.555, 0.98), 20.0,
         "Numbered 1-0 starting-grid row from the PMR Test Track. Scale and place over the track."),
        ("PMR Test Track Blank Grid Box", (0.63, 0.84, 0.555, 0.98), 6.6,
         "Unnumbered starting-grid box from the PMR Test Track. Scale and place over the track."),
        ("PMR Test Track Checkered Line", (0.0, 1.0, 0.0, 0.555), 20.0,
         "Checkered start/finish line from the PMR Test Track. Scale to the width of the circuit."),
    )
    for name, (u0, u1, v0, v1), width, description in regions:
        aspect = (u1 - u0) * albedo.size[0] / ((v1 - v0) * albedo.size[1])
        depth = width / aspect
        vertices = [(-width / 2, -depth / 2, 0), (width / 2, -depth / 2, 0),
                    (width / 2, depth / 2, 0), (-width / 2, depth / 2, 0)]
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, [], [(0, 1, 2, 3)])
        mesh.uv_layers.new(name="UVMap")
        for loop_index, uv in zip(mesh.polygons[0].loop_indices,
                                  ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
            mesh.uv_layers.active.data[loop_index].uv = uv
        mesh.materials.append(material)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        obj[I3D_DECAL_LAYER_PROPERTY] = MARKING_DECAL_LAYER
        obj.display_type = "TEXTURED"
        mark_asset(obj, PAINT_MATERIALS, description, "Road Marking")
        set_previews(marking_thumbnail(albedo, (u0, u1, v0, v1)), (obj,))
    albedo.buffers_free()


def build_barrier_footprint(stock, preview_material):
    group = geometry_group(f"PMR {stock.name} Barrier Footprint")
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

    spline_parameter = add_node(group, "GeometryNodeSplineParameter", "Distance along barrier", -20, -360)
    store_u = add_node(group, "GeometryNodeStoreNamedAttribute", "Store texture distance", 200, -360)
    store_u.domain = "POINT"
    store_u.data_type = "FLOAT"
    store_u.inputs["Name"].default_value = PREVIEW_U
    links.new(drape.outputs["Geometry"], store_u.inputs["Geometry"])
    links.new(spline_parameter.outputs["Length"], store_u.inputs["Value"])

    # Keep the outline edges for export placement and add a lightweight
    # textured solid preview to the same editable curve.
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

    point_index = add_node(group, "GeometryNodeInputIndex", "Footprint vertex order", 820, -260)
    one_based = add_node(group, "ShaderNodeMath", "Reserve zero for preview vertices", 1020, -260)
    one_based.operation = "ADD"
    one_based.inputs[1].default_value = 1
    links.new(point_index.outputs["Index"], one_based.inputs[0])
    store_index = add_node(group, "GeometryNodeStoreNamedAttribute", "Mark footprint vertex order", 1040, 220)
    store_index.domain = "POINT"
    store_index.data_type = "INT"
    store_index.inputs["Name"].default_value = FOOTPRINT_INDEX
    links.new(wire.outputs["Geometry"], store_index.inputs["Geometry"])
    links.new(one_based.outputs[0], store_index.inputs["Value"])

    height = stock.maximum[1] - stock.minimum[1]
    profile = add_node(group, "GeometryNodeCurvePrimitiveQuadrilateral", "Stock barrier cross-section",
                       610, -180)
    profile.mode = "RECTANGLE"
    profile.inputs["Width"].default_value = stock.width
    profile.inputs["Height"].default_value = height
    raise_profile = add_node(group, "GeometryNodeTransform", "Place barrier on the guide", 820, -20)
    raise_profile.inputs["Translation"].default_value = (0, -height / 2, 0)
    links.new(profile.outputs["Curve"], raise_profile.inputs["Geometry"])
    preview = add_node(group, "GeometryNodeCurveToMesh", "Textured stock barrier preview", 1040, -20)
    preview.inputs["Fill Caps"].default_value = True
    links.new(store_u.outputs["Geometry"], preview.inputs["Curve"])
    links.new(raise_profile.outputs["Geometry"], preview.inputs["Profile Curve"])
    preview_position = add_node(group, "GeometryNodeInputPosition", "Preview height", 1040, -500)
    preview_axes = add_node(group, "ShaderNodeSeparateXYZ", "Read preview height", 1230, -500)
    links.new(preview_position.outputs["Position"], preview_axes.inputs["Vector"])
    preview_v = add_node(group, "ShaderNodeMath", "Normalize preview height", 1420, -500)
    preview_v.operation = "DIVIDE"
    preview_v.inputs[1].default_value = height
    links.new(preview_axes.outputs["Z"], preview_v.inputs[0])
    store_v = add_node(group, "GeometryNodeStoreNamedAttribute", "Store texture height", 1250, -200)
    store_v.domain = "POINT"
    store_v.data_type = "FLOAT"
    store_v.inputs["Name"].default_value = PREVIEW_V
    links.new(preview.outputs["Mesh"], store_v.inputs["Geometry"])
    links.new(preview_v.outputs[0], store_v.inputs["Value"])
    assign_material = add_node(group, "GeometryNodeSetMaterial", "Apply preview texture", 1250, -20)
    assign_material.inputs["Material"].default_value = preview_material
    links.new(store_v.outputs["Geometry"], assign_material.inputs["Geometry"])

    join = add_node(group, "GeometryNodeJoinGeometry", "Join preview and footprint", 1470, 220)
    links.new(store_index.outputs["Geometry"], join.inputs["Geometry"])
    links.new(assign_material.outputs["Geometry"], join.inputs["Geometry"])
    output = add_node(group, "NodeGroupOutput", "", 1680, 220)
    links.new(join.outputs["Geometry"], output.inputs["Geometry"])
    return group


def barrier_preview_material(stock):
    size = 128
    tires = stock.name == "Black Tyre"
    pixels = array("f")
    for y in range(size):
        for x in range(size):
            if tires:
                local_x, local_y = x % 64 - 31.5, y % 64 - 31.5
                radius_squared = local_x * local_x + local_y * local_y
                if 390 <= radius_squared <= 900:
                    shade = 0.24 if (x + y) % 8 < 2 else 0.38
                elif radius_squared < 390:
                    shade = 0.07
                else:
                    shade = 0.12
                color = (shade, shade * 1.04, shade * 1.03, 1.0)
            else:
                local_x, local_y = x % 16, y % 16
                grain = (local_x * 37 + local_y * 17 + local_x * local_y * 13) % 29
                shade = 0.57 + (grain - 14) * 0.004
                color = (shade, shade * 1.01, shade * 1.015, 1.0)
            pixels.extend(color)

    image = bpy.data.images.new(f"PMR {stock.name} Barrier Preview Texture", width=size, height=size)
    image.colorspace_settings.name = "sRGB"
    image.pixels.foreach_set(pixels)
    image.update()
    image.pack()
    material = bpy.data.materials.new(f"PMR {stock.name} Barrier Preview")
    material.use_nodes = True
    material.diffuse_color = (0.12, 0.14, 0.14, 1) if tires else (0.62, 0.63, 0.63, 1)
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 0.86 if tires else 0.78
    u_coordinate = material.node_tree.nodes.new("ShaderNodeAttribute")
    u_coordinate.attribute_type = "GEOMETRY"
    u_coordinate.attribute_name = PREVIEW_U
    v_coordinate = material.node_tree.nodes.new("ShaderNodeAttribute")
    v_coordinate.attribute_type = "GEOMETRY"
    v_coordinate.attribute_name = PREVIEW_V
    repeat_x = material.node_tree.nodes.new("ShaderNodeMath")
    repeat_x.operation = "MULTIPLY"
    repeat_x.inputs[1].default_value = 2 / (stock.maximum[1] - stock.minimum[1]) if tires else 5
    material.node_tree.links.new(u_coordinate.outputs["Fac"], repeat_x.inputs[0])
    repeat_z = material.node_tree.nodes.new("ShaderNodeMath")
    repeat_z.operation = "MULTIPLY"
    repeat_z.inputs[1].default_value = 2 if tires else (stock.maximum[1] - stock.minimum[1]) / 0.2
    material.node_tree.links.new(v_coordinate.outputs["Fac"], repeat_z.inputs[0])
    mapped = material.node_tree.nodes.new("ShaderNodeCombineXYZ")
    material.node_tree.links.new(repeat_x.outputs[0], mapped.inputs["X"])
    material.node_tree.links.new(repeat_z.outputs[0], mapped.inputs["Y"])
    texture = material.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "REPEAT"
    material.node_tree.links.new(mapped.outputs["Vector"], texture.inputs["Vector"])
    material.node_tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    return material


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
    for stock in STOCK_BARRIERS:
        if not (game / stock.path[1:]).is_file():
            raise FileNotFoundError(f"Missing stock PMR barrier {stock.path} under {game}.")
        preview_material = barrier_preview_material(stock)
        footprint = build_barrier_footprint(stock, preview_material)
        settings = {item.name: item.identifier for item in footprint.interface.items_tree
                    if item.item_type == "SOCKET" and item.in_out == "INPUT"}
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
        obj.display_type = "TEXTURED"
        obj.color = preview_material.diffuse_color
        obj[STOCK_MODEL] = stock.path
        guide = obj.modifiers.new("Stock Barrier Footprint", "NODES")
        guide.node_group = footprint
        guide[settings["Module Length"]] = stock.length
        guide[settings["Footprint Width"]] = stock.width
        mark_asset(obj, BARRIER_GUIDES,
                   f"Editable textured preview for the stock {stock.name} barrier. "
                   "Extend the open curve in Edit Mode.", stock.name)
        set_previews(barrier_preview(stock.width, stock.length, stock.preview_color), (obj,))
    build_fenced_barrier_guide(game, STOCK_BARRIERS[0])


def build_fence_preview_material():
    size, cell = 128, 24
    pixels = array("f")
    for y in range(size):
        for x in range(size):
            rising = min((x + y) % cell, cell - (x + y) % cell) <= 1
            falling = min((x - y) % cell, cell - (x - y) % cell) <= 1
            if rising or falling:
                pixels.extend((0.55, 0.61, 0.59, 1.0))
            else:
                pixels.extend((0.025, 0.04, 0.04, 0.12))
    image = bpy.data.images.new("PMR Dummy Chain-Link Texture", width=size, height=size, alpha=True)
    image.pixels.foreach_set(pixels)
    image.update()
    image.pack()

    material = bpy.data.materials.new("PMR Fenced Barrier Preview Wire")
    material.use_nodes = True
    material.diffuse_color = (0.32, 0.39, 0.38, 0.8)
    material.surface_render_method = "DITHERED"
    nodes, links = material.node_tree.nodes, material.node_tree.links
    shader = nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 0.75
    u_coordinate = nodes.new("ShaderNodeAttribute")
    u_coordinate.attribute_type = "GEOMETRY"
    u_coordinate.attribute_name = PREVIEW_U
    v_coordinate = nodes.new("ShaderNodeAttribute")
    v_coordinate.attribute_type = "GEOMETRY"
    v_coordinate.attribute_name = PREVIEW_V
    repeat_x = nodes.new("ShaderNodeMath")
    repeat_x.operation = "MULTIPLY"
    repeat_x.inputs[1].default_value = 0.45
    links.new(u_coordinate.outputs["Fac"], repeat_x.inputs[0])
    repeat_z = nodes.new("ShaderNodeMath")
    repeat_z.operation = "MULTIPLY"
    repeat_z.inputs[1].default_value = 2
    links.new(v_coordinate.outputs["Fac"], repeat_z.inputs[0])
    mapped = nodes.new("ShaderNodeCombineXYZ")
    links.new(repeat_x.outputs[0], mapped.inputs["X"])
    links.new(repeat_z.outputs[0], mapped.inputs["Y"])
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "REPEAT"
    links.new(mapped.outputs["Vector"], texture.inputs["Vector"])
    links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    links.new(texture.outputs["Alpha"], shader.inputs["Alpha"])
    return material


def fenced_barrier_thumbnail(color):
    pixels = list((0.035, 0.05, 0.06, 1.0)) * (128 * 128)
    for y in range(20, 86):
        for x in range(12, 116):
            wire = (x + y) % 12 < 2 or (x - y) % 12 < 2
            shade = (0.58, 0.65, 0.63, 1.0) if wire else (0.08, 0.11, 0.12, 1.0)
            offset = (y * 128 + x) * 4
            pixels[offset:offset + 4] = shade
    for y in range(86, 112):
        for x in range(8, 120):
            offset = (y * 128 + x) * 4
            pixels[offset:offset + 4] = color
    return pixels


def build_fenced_barrier_preview(stock, wire_material):
    base_height = stock.maximum[1] - stock.minimum[1]
    group = geometry_group("PMR Fenced Concrete Barrier Preview")
    group.is_modifier = True
    ground = group.interface.new_socket(name="Ground", in_out="INPUT", socket_type="NodeSocketObject")
    ground.description = "Optional terrain object to project the preview curve onto."
    inputs = add_node(group, "NodeGroupInput", "", -800, 100)
    resample = add_node(group, "GeometryNodeResampleCurve", "Sample at stock module spacing", -600, 100)
    mode = resample.inputs.get("Mode")
    if mode is None:
        resample.mode = "LENGTH"
    else:
        mode.default_value = "Length"
    resample.inputs["Length"].default_value = stock.length
    group.links.new(inputs.outputs["Geometry"], resample.inputs["Curve"])
    target = add_node(group, "GeometryNodeObjectInfo", "Ground in guide coordinates", -600, -300)
    target.transform_space = "RELATIVE"
    group.links.new(inputs.outputs["Ground"], target.inputs["Object"])
    position = add_node(group, "GeometryNodeInputPosition", "Barrier points", -600, -650)
    above = add_node(group, "ShaderNodeVectorMath", "Start above the ground", -400, -650)
    above.operation = "ADD"
    above.inputs[1].default_value = (0, 0, 50)
    group.links.new(position.outputs["Position"], above.inputs[0])
    ray = add_node(group, "GeometryNodeRaycast", "Find ground elevation", -180, -300)
    ray.inputs["Ray Direction"].default_value = (0, 0, -1)
    ray.inputs["Ray Length"].default_value = 100
    group.links.new(target.outputs["Geometry"], ray.inputs["Target Geometry"])
    group.links.new(above.outputs["Vector"], ray.inputs["Source Position"])
    drape = add_node(group, "GeometryNodeSetPosition", "Project preview onto ground", -100, 100)
    drape.inputs["Offset"].default_value = (0, 0, 0.03)
    group.links.new(resample.outputs["Curve"], drape.inputs["Geometry"])
    group.links.new(ray.outputs["Is Hit"], drape.inputs["Selection"])
    group.links.new(ray.outputs["Hit Position"], drape.inputs["Position"])
    spline_parameter = add_node(group, "GeometryNodeSplineParameter", "Distance along fence", -600, -500)
    store_u = add_node(group, "GeometryNodeStoreNamedAttribute", "Store fence texture distance",
                       -380, -500)
    store_u.domain = "POINT"
    store_u.data_type = "FLOAT"
    store_u.inputs["Name"].default_value = PREVIEW_U
    group.links.new(drape.outputs["Geometry"], store_u.inputs["Geometry"])
    group.links.new(spline_parameter.outputs["Length"], store_u.inputs["Value"])
    outputs = []
    for index, (label, width, height, center, material) in enumerate((
        ("Concrete barrier", stock.width, base_height, base_height / 2,
         bpy.data.materials.new("PMR Concrete Barrier Preview")),
        ("Chain-link fence", 0.025, FENCE_PANEL_HEIGHT, base_height + FENCE_PANEL_HEIGHT / 2,
         wire_material),
    )):
        concrete = index == 0
        if concrete:
            material.diffuse_color = stock.preview_color
            material.use_nodes = True
            shader = material.node_tree.nodes.get("Principled BSDF")
            shader.inputs["Base Color"].default_value = stock.preview_color
            shader.inputs["Roughness"].default_value = 0.82
        profile = add_node(group, "GeometryNodeCurvePrimitiveQuadrilateral",
                           f"{label} cross-section", -600, 360 - index * 480)
        profile.mode = "RECTANGLE"
        profile.inputs["Width"].default_value = width
        profile.inputs["Height"].default_value = height
        transform = add_node(group, "GeometryNodeTransform", f"Raise {label}", -380, 360 - index * 480)
        transform.inputs["Translation"].default_value = (0, -center, 0)
        group.links.new(profile.outputs["Curve"], transform.inputs["Geometry"])
        sweep = add_node(group, "GeometryNodeCurveToMesh", f"Build {label}", -140, 360 - index * 480)
        sweep.inputs["Fill Caps"].default_value = True
        group.links.new(store_u.outputs["Geometry"], sweep.inputs["Curve"])
        group.links.new(transform.outputs["Geometry"], sweep.inputs["Profile Curve"])
        preview_position = add_node(group, "GeometryNodeInputPosition", f"{label} height",
                                    80, -760 - index * 300)
        preview_axes = add_node(group, "ShaderNodeSeparateXYZ", f"Read {label} height",
                                280, -760 - index * 300)
        group.links.new(preview_position.outputs["Position"], preview_axes.inputs["Vector"])
        height_offset = add_node(group, "ShaderNodeMath", f"Align {label} texture height",
                                 480, -760 - index * 300)
        height_offset.operation = "SUBTRACT"
        height_offset.inputs[1].default_value = base_height if index == 1 else 0
        group.links.new(preview_axes.outputs["Z"], height_offset.inputs[0])
        preview_v = add_node(group, "ShaderNodeMath", f"Normalize {label} texture height",
                             680, -760 - index * 300)
        preview_v.operation = "DIVIDE"
        preview_v.inputs[1].default_value = height
        group.links.new(height_offset.outputs[0], preview_v.inputs[0])
        store_v = add_node(group, "GeometryNodeStoreNamedAttribute", f"Store {label} texture height",
                           80, -250 - index * 480)
        store_v.domain = "POINT"
        store_v.data_type = "FLOAT"
        store_v.inputs["Name"].default_value = PREVIEW_V
        group.links.new(sweep.outputs["Mesh"], store_v.inputs["Geometry"])
        group.links.new(preview_v.outputs[0], store_v.inputs["Value"])
        assign = add_node(group, "GeometryNodeSetMaterial", f"Apply {label} material",
                          300, 360 - index * 480)
        group.links.new(store_v.outputs["Geometry"], assign.inputs["Geometry"])
        assign.inputs["Material"].default_value = material
        outputs.append(assign.outputs["Geometry"])
    join = add_node(group, "GeometryNodeJoinGeometry", "Join preview parts", 320, 100)
    for geometry in outputs:
        group.links.new(geometry, join.inputs["Geometry"])
    output = add_node(group, "NodeGroupOutput", "", 540, 100)
    group.links.new(join.outputs["Geometry"], output.inputs["Geometry"])
    return group


def build_fenced_barrier_guide(game, stock):
    if not (game / stock.path[1:]).is_file():
        raise FileNotFoundError(f"Missing stock PMR barrier {stock.path} under {game}.")
    label = "PMR Fenced Concrete Barrier Run"
    curve = bpy.data.curves.new(label, "CURVE")
    curve.dimensions = "3D"
    curve.twist_mode = "Z_UP"
    spline = curve.splines.new("POLY")
    spline.points.add(1)
    spline.points[0].co = (0, 0, 0, 1)
    spline.points[1].co = (3 * stock.length, 0, 0, 1)
    obj = bpy.data.objects.new(label, curve)
    bpy.context.scene.collection.objects.link(obj)
    obj.color = stock.preview_color
    obj[STOCK_MODEL] = stock.path
    obj[FENCED_GUIDE] = True
    wire = build_fence_preview_material()
    modifier = obj.modifiers.new("Concrete Barrier and Fence Preview", "NODES")
    modifier.node_group = build_fenced_barrier_preview(stock, wire)
    mark_asset(obj, BARRIER_GUIDES,
               "Editable open Poly curve for stock white concrete barriers with PMR chain-link fencing above. "
               "Extend the curve in Edit Mode; the build creates the fence mesh and concrete collision.",
               "Fenced Concrete Barrier")
    set_previews(fenced_barrier_thumbnail(stock.preview_color), (obj,))


def build_wire_guide(name, vertices, color):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, BOX_EDGES, [])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.show_in_front = True
    obj.display_type = "WIRE"
    obj.color = color
    return obj


def load_asset_preview(obj, path):
    with bpy.context.temp_override(id=obj):
        result = bpy.ops.ed.lib_id_load_custom_preview(filepath=str(path.resolve(strict=True)))
    if result != {"FINISHED"}:
        raise ValueError(f"Could not load the asset preview at {path}.")


def build_marshal_guide(game, previews):
    stock_hut_scene(game)
    obj = build_wire_guide("PMR Marshal Tower", hut_vertices(), MARSHAL_COLOR)
    obj[MARSHAL_GUIDE] = True
    mark_asset(obj, MARSHAL_GUIDES,
               "Ground-level footprint for the Northampton marshal hut. Place and rotate around Z, then build.",
               "Marshal")

    load_asset_preview(obj, previews / f"{HUT_NAME}.png")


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
        load_asset_preview(obj, previews / f"{building.key}.png")
        catalogs.add(catalog)
    return catalogs


def build_tree_guides(game):
    catalogs = {TREE_GUIDES}
    for tree in TREES:
        catalog = f"{TREE_GUIDES}/{tree.category}"
        obj, image = build_tree_guide(bpy, game, tree)
        mark_asset(obj, catalog, "Ground-level placement for a stock PMR model. "
                   "View its textured preview in Material Preview. The PMR export uses the full tree.", tree.category)
        set_previews(tree_thumbnail(image, tree.cards[0]), (obj,))
        catalogs.add(catalog)
    return catalogs


def sandtrap_preview():
    pixels = list((0.045, 0.06, 0.08, 1.0)) * (128 * 128)
    for y in range(18, 110):
        for x in range(18, 110):
            nx = (x - 63.5) / 46
            ny = (y - 63.5) / 38
            radius = (nx * nx + ny * ny) ** 0.5
            if radius <= 1:
                shade = max(0.52, 0.84 - radius * 0.22)
                offset = (y * 128 + x) * 4
                pixels[offset:offset + 4] = [shade, shade * 0.79, shade * 0.51, 1.0]
            if 0.62 < radius <= 0.68:
                offset = (y * 128 + x) * 4
                pixels[offset:offset + 4] = [0.26, 0.32, 0.19, 1.0]
    return pixels


def build_sandtrap_asset(gravel, gravel_modifier):
    from math import cos, pi, sin

    segments = 32
    rings = ((5.0, 3.5, 0.0), (4.25, 2.98, -0.08), (3.4, 2.38, -0.24),
             (2.5, 1.75, -0.42), (1.45, 1.02, -0.5))
    vertices = []
    for radius_x, radius_y, height in rings:
        vertices.extend((radius_x * cos(2 * pi * index / segments),
                         radius_y * sin(2 * pi * index / segments), height)
                        for index in range(segments))
    center = len(vertices)
    vertices.append((0.0, 0.0, -0.5))
    faces = []
    for ring in range(len(rings) - 1):
        start, following = ring * segments, (ring + 1) * segments
        faces.extend((start + index, start + (index + 1) % segments,
                      following + (index + 1) % segments, following + index)
                     for index in range(segments))
    inner = (len(rings) - 1) * segments
    faces.extend((inner + index, inner + (index + 1) % segments, center)
                 for index in range(segments))

    mesh = bpy.data.meshes.new("PMR Sand Trap Surface")
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for polygon in mesh.polygons:
        for loop_index in polygon.loop_indices:
            x, y, _ = vertices[mesh.loops[loop_index].vertex_index]
            uv_layer.data[loop_index].uv = (x / 10 + 0.5, y / 7 + 0.5)
        polygon.use_smooth = True
    mesh.materials.append(gravel)
    obj = bpy.data.objects.new("PMR Sand Trap", mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj[SANDTRAP_GUIDE] = True

    modifier = obj.modifiers.new("Apply PMR Gravel", "NODES")
    modifier.node_group = gravel_modifier
    mark_asset(obj, SANDTRAPS,
               "Editable 10 by 7 m dished gravel bunker. Adjust the mesh in Edit Mode, link it to a "
               "'sandtraps' collection, then export the track for gravel collision.",
               "Sand Trap")
    set_previews(sandtrap_preview(), (obj,))
    return obj


def brake_marker_material(name, color, metallic=0.0, roughness=0.55):
    material = bpy.data.materials.new(name)
    material.diffuse_color = color
    material.use_nodes = True
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = color
    shader.inputs["Metallic"].default_value = metallic
    shader.inputs["Roughness"].default_value = roughness
    return material


def build_brake_marker(distance, style, materials):
    from mathutils import Vector

    vertices = []
    faces = []
    material_indices = []
    smooth_faces = []

    def add_box(center, dimensions, material_index):
        x, y, z = center
        width, depth, height = dimensions
        start = len(vertices)
        vertices.extend((
            (x - width / 2, y - depth / 2, z - height / 2),
            (x + width / 2, y - depth / 2, z - height / 2),
            (x + width / 2, y + depth / 2, z - height / 2),
            (x - width / 2, y + depth / 2, z - height / 2),
            (x - width / 2, y - depth / 2, z + height / 2),
            (x + width / 2, y - depth / 2, z + height / 2),
            (x + width / 2, y + depth / 2, z + height / 2),
            (x - width / 2, y + depth / 2, z + height / 2),
        ))
        faces.extend(tuple(start + index for index in face) for face in (
            (0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
            (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
        ))
        material_indices.extend((material_index,) * 6)
        smooth_faces.extend((False,) * 6)

    def add_tube(start_point, end_point, radius, material_index, sides=12):
        start, end = Vector(start_point), Vector(end_point)
        direction = (end - start).normalized()
        reference = Vector((0, 1, 0)) if abs(direction.y) < 0.9 else Vector((1, 0, 0))
        across = direction.cross(reference).normalized()
        around = direction.cross(across).normalized()
        first = len(vertices)
        for center in (start, end):
            for side in range(sides):
                angle = 2 * pi * side / sides
                point = center + radius * (across * cos(angle) + around * sin(angle))
                vertices.append(tuple(point))
        faces.append(tuple(first + side for side in reversed(range(sides))))
        material_indices.append(material_index)
        smooth_faces.append(False)
        faces.append(tuple(first + sides + side for side in range(sides)))
        material_indices.append(material_index)
        smooth_faces.append(False)
        for side in range(sides):
            following = (side + 1) % sides
            faces.append((first + side, first + following, first + sides + following, first + sides + side))
            material_indices.append(material_index)
            smooth_faces.append(True)

    frame_index, face_index, digit_index, steel_index = range(4)
    add_box((0, 0, 1.16), (0.86, 0.06, 0.74), frame_index)
    add_box((0, -0.036, 1.16), (0.78, 0.014, 0.66), face_index)

    for x in (-0.32, 0.32):
        add_tube((x, 0.075, 0.04), (x, 0.075, 1.55), 0.022, steel_index)
        add_box((x, 0.07, 0.035), (0.085, 0.48, 0.05), steel_index)
        add_tube((x, 0.085, 0.83), (0, 0.12, 0.15), 0.016, steel_index)
    add_box((0, 0.105, 0.68), (0.66, 0.035, 0.045), steel_index)

    text_curve = bpy.data.curves.new(f"Brake Marker {distance} Text", "FONT")
    text_curve.body = str(distance)
    text_curve.size = 0.43
    text_curve.align_x = "CENTER"
    text_curve.align_y = "CENTER"
    text_curve.extrude = 0.002
    text_curve.materials.append(materials[digit_index])
    text_obj = bpy.data.objects.new(text_curve.name, text_curve)
    bpy.context.scene.collection.objects.link(text_obj)
    text_obj.rotation_euler.x = pi / 2
    text_obj.location = (0, -0.045, 1.16)
    bpy.context.view_layer.update()
    evaluated = text_obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    text_mesh = evaluated.to_mesh()
    try:
        first = len(vertices)
        vertices.extend(tuple(text_obj.matrix_world @ vertex.co) for vertex in text_mesh.vertices)
        for polygon in text_mesh.polygons:
            faces.append(tuple(first + index for index in polygon.vertices))
            material_indices.append(digit_index)
            smooth_faces.append(False)
    finally:
        evaluated.to_mesh_clear()
        bpy.data.objects.remove(text_obj, do_unlink=True)
        bpy.data.curves.remove(text_curve)

    mesh = bpy.data.meshes.new(f"PMR {style} Brake Marker {distance} m Mesh")
    mesh.from_pydata(vertices, [], faces)
    for material in materials:
        mesh.materials.append(material)
    for polygon, material_index, smooth in zip(mesh.polygons, material_indices, smooth_faces):
        polygon.material_index = material_index
        polygon.use_smooth = smooth
    mesh.update()

    name = f"PMR Brake Marker {style} {distance} m"
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj["pmr_brake_marker_distance_m"] = distance
    obj["pmr_brake_marker_style"] = style
    bevel = obj.modifiers.new("Soft metal and panel edges", "BEVEL")
    bevel.width = 0.006
    bevel.segments = 2
    mark_asset(
        obj,
        f"{BRAKE_MARKERS}/{style} Boards",
        f"Ground-level {style.lower()} PMR-style {distance} m braking marker. "
        "The front faces local -Y; rotate around Z to orient it beside the track.",
        f"{style} Brake Marker",
    )
    return obj


def render_brake_marker_preview(obj):
    from mathutils import Vector
    from tempfile import NamedTemporaryFile

    scene = bpy.context.scene
    old_world = scene.world
    old_camera = scene.camera
    old_hidden = [(item, item.hide_render) for item in scene.objects]
    old_settings = (
        scene.render.engine,
        scene.render.resolution_x,
        scene.render.resolution_y,
        scene.render.resolution_percentage,
        scene.render.film_transparent,
        scene.render.image_settings.file_format,
        scene.render.image_settings.color_mode,
        scene.render.filepath,
        scene.render.use_file_extension,
        scene.view_settings.view_transform,
    )
    helper_objects = []
    preview_world = bpy.data.worlds.new("Brake Marker Preview World")
    preview_image = None
    with NamedTemporaryFile(suffix=".png", delete=False) as temporary:
        preview_path = Path(temporary.name)
    preview_path.unlink()
    try:
        for item, _hidden in old_hidden:
            item.hide_render = True
        obj.hide_render = False

        scene.render.engine = "CYCLES"
        scene.cycles.samples = 24
        scene.cycles.use_denoising = True
        scene.render.resolution_x = scene.render.resolution_y = 128
        scene.render.resolution_percentage = 100
        scene.render.film_transparent = True
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.filepath = str(preview_path)
        scene.view_settings.view_transform = "AgX"
        preview_world.use_nodes = True
        preview_world.node_tree.nodes["Background"].inputs[0].default_value = (0.32, 0.38, 0.45, 1)
        preview_world.node_tree.nodes["Background"].inputs[1].default_value = 0.35
        scene.world = preview_world

        camera_data = bpy.data.cameras.new("Brake Marker Preview Camera")
        camera_data.type = "ORTHO"
        camera_data.ortho_scale = 2.0
        camera = bpy.data.objects.new(camera_data.name, camera_data)
        scene.collection.objects.link(camera)
        helper_objects.append(camera)
        camera.location = (2.05, -3.8, 2.1)
        camera.rotation_euler = (Vector((0, 0, 0.83)) - camera.location).to_track_quat("-Z", "Y").to_euler()
        scene.camera = camera

        for name, location, energy, size in (
            ("Brake Marker Key", (1.0, -2.5, 3.2), 360, 3.0),
            ("Brake Marker Fill", (-2.0, -1.0, 1.8), 180, 2.5),
        ):
            light_data = bpy.data.lights.new(name, "AREA")
            light_data.energy = energy
            light_data.shape = "DISK"
            light_data.size = size
            light = bpy.data.objects.new(name, light_data)
            scene.collection.objects.link(light)
            helper_objects.append(light)
            light.location = location
            light.rotation_euler = (Vector((0, 0, 0.9)) - light.location).to_track_quat("-Z", "Y").to_euler()

        bpy.ops.render.render(write_still=True)
        preview_image = bpy.data.images.load(str(preview_path), check_existing=False)
        pixels = array("f", [0]) * (128 * 128 * 4)
        preview_image.pixels.foreach_get(pixels)
        set_previews(list(pixels), (obj,))
    finally:
        if preview_image is not None:
            bpy.data.images.remove(preview_image)
        scene.camera = old_camera
        scene.world = old_world
        for item, hidden in old_hidden:
            if item.name in bpy.data.objects:
                item.hide_render = hidden
        for helper in helper_objects:
            data = helper.data
            bpy.data.objects.remove(helper, do_unlink=True)
            if isinstance(data, bpy.types.Camera):
                bpy.data.cameras.remove(data)
            elif isinstance(data, bpy.types.Light):
                bpy.data.lights.remove(data)
        if preview_world.users == 0:
            bpy.data.worlds.remove(preview_world)
        try:
            preview_path.unlink()
        except FileNotFoundError:
            pass
        (scene.render.engine, scene.render.resolution_x, scene.render.resolution_y,
         scene.render.resolution_percentage, scene.render.film_transparent,
         scene.render.image_settings.file_format, scene.render.image_settings.color_mode,
         scene.render.filepath, scene.render.use_file_extension,
         scene.view_settings.view_transform) = old_settings


def build_brake_marker_assets():
    steel = brake_marker_material("PMR Brake Marker Galvanized Steel", (0.28, 0.32, 0.35, 1), 0.72, 0.32)
    styles = {
        "White": (
            brake_marker_material("PMR Brake Marker White Frame", (0.78, 0.8, 0.78, 1), 0.18, 0.42),
            brake_marker_material("PMR Brake Marker White Face", (0.94, 0.94, 0.9, 1), 0.0, 0.58),
            brake_marker_material("PMR Brake Marker Black Numerals", (0.018, 0.024, 0.03, 1), 0.0, 0.48),
        ),
        "Black": (
            brake_marker_material("PMR Brake Marker Black Frame", (0.035, 0.045, 0.055, 1), 0.12, 0.42),
            brake_marker_material("PMR Brake Marker Black Face", (0.025, 0.032, 0.04, 1), 0.0, 0.58),
            brake_marker_material("PMR Brake Marker White Numerals", (0.94, 0.95, 0.92, 1), 0.0, 0.48),
        ),
    }
    catalogs = {BRAKE_MARKERS}
    for style, (frame, face, digits) in styles.items():
        catalog = f"{BRAKE_MARKERS}/{style} Boards"
        materials = (frame, face, digits, steel)
        catalogs.add(catalog)
        for distance in (50, 100, 150, 200, 300, 400):
            obj = build_brake_marker(distance, style, materials)
            render_brake_marker_preview(obj)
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
    gravel_modifier = None
    for name, sources in SURFACES.items():
        paths = tuple((test_textures / f"{stem}.dds").resolve(strict=True) for stem in sources[:3])
        material, albedo = build_material(name, paths, sources[3])
        modifier = build_modifier(name, material, export_channels)
        if name == "Gravel":
            gravel_modifier = modifier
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
    build_grid_markings(test_textures)
    fence = build_fence_panel(bpy, game)
    mark_asset(fence, FENCES, "3 m wide, 1.8 m high. Change the Fence Bays Array count for straight runs. "
               "Put the mesh in the fences collection to export it.", "Chain-Link Fence")
    load_asset_preview(fence, DEFAULT_LIBRARY / f"{FENCE_NAME}.png")
    catalogs = {MATERIALS, CURVES, KERB_MATERIALS, KERB_CURVES, BARRIER_GUIDES, MARSHAL_GUIDES, PAINT_MATERIALS, FENCES}
    catalogs.update(build_building_guides(game, args.building_previews))
    catalogs.update(build_tree_guides(game))
    catalogs.update(build_brake_marker_assets())
    if gravel_modifier is None:
        raise ValueError("The Gravel PMR modifier is required for the sand-trap asset.")
    build_sandtrap_asset(bpy.data.materials["PMR Gravel"], gravel_modifier)
    catalogs.add(SANDTRAPS)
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
