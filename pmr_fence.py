"""Reusable trackside fence and its stock PMR materials."""

from math import cos, sin, tau

from pmr_track_materials import material_signature


FENCE_COLLECTION = "fences"
FENCE_NAME = "PMR Chain-Link Fence Panel"
FENCE_PANEL_WIDTH = 3.0
FENCE_PANEL_HEIGHT = 1.8
FENCE_SHADER = "$data/shaders/str4_propShader.xml"
FENCE_MAPPINGS = "$data/shaders/blenderparammappings/str4_propShaderMappings.xml"
FENCE_SLOTS = ("base_color", "normal_map", "orm")
WIRE = "Chain-Link Wire"
STEEL = "Galvanized Fence Steel"
FENCE_TEXTURES = {
    WIRE: "ASSETS/textures/wires/T_ljr_fence_wire",
    STEEL: "ASSETS/textures/metal/t_metal_fence",
}
FENCE_ALPHA_PARAMS = {
    "use_alpha": "1",
    "use_alphatest_treshold": "1",
    "alphatest_treshold_near": "0.6",
    "alphatest_treshold_far": "0.5",
    "alphatest_treshold_fade_bias": "0.3",
    "flip_normal": "1",
}


def fence_maps(surface):
    return tuple(f"$data/{FENCE_TEXTURES[surface]}_{channel}.dds" for channel in ("a", "n", "orm"))


def fence_surface(shader, textures):
    if not isinstance(shader, str) or not shader.replace("\\", "/").casefold().endswith(
        FENCE_SHADER.removeprefix("$data").casefold()
    ):
        return None
    filenames = material_signature(textures)
    return next((surface for surface in FENCE_TEXTURES if filenames == material_signature(fence_maps(surface))), None)


def fence_material(bpy, game, surface):
    material = bpy.data.materials.new(f"PMR {surface}")
    material.use_nodes = True
    material.use_backface_culling = surface != WIRE
    material.diffuse_color = (0.49, 0.51, 0.52, 1)
    material["customShader"] = FENCE_SHADER
    material["customMappings"] = FENCE_MAPPINGS
    material["customParameter_factor_detail_ao"] = "1"
    tree = material.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.location = (480, 100)
    tree.nodes.get("Material Output").location = (810, 100)
    textures = []
    for index, (slot, path) in enumerate(zip(FENCE_SLOTS, fence_maps(surface), strict=True)):
        node = tree.nodes.new("ShaderNodeTexImage")
        node.name = node.label = slot
        node.location = (-500, 320 - index * 290)
        node.image = bpy.data.images.load(str((game / path[1:]).resolve(strict=True)), check_existing=True)
        node.image.colorspace_settings.name = "sRGB" if index == 0 else "Non-Color"
        material[f"customTexture_{slot}"] = path
        textures.append(node)

    albedo, normal, orm = textures
    tree.links.new(albedo.outputs["Color"], shader.inputs["Base Color"])
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    normal_map.location = (140, 30)
    tree.links.new(normal.outputs["Color"], normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    channels.location = (140, -220)
    tree.links.new(orm.outputs["Color"], channels.inputs["Color"])
    tree.links.new(channels.outputs["Green"], shader.inputs["Roughness"])
    tree.links.new(channels.outputs["Blue"], shader.inputs["Metallic"])
    if surface == WIRE:
        cutoff = tree.nodes.new("ShaderNodeMath")
        cutoff.operation = "GREATER_THAN"
        cutoff.inputs[1].default_value = 0.5
        cutoff.location = (140, 260)
        tree.links.new(albedo.outputs["Alpha"], cutoff.inputs[0])
        tree.links.new(cutoff.outputs[0], shader.inputs["Alpha"])
        for parameter, value in FENCE_ALPHA_PARAMS.items():
            material[f"customParameter_{parameter}"] = value
    return material


def build_fence_panel(bpy, game):
    width, height, post_radius = FENCE_PANEL_WIDTH, FENCE_PANEL_HEIGHT, 0.035
    left, right = post_radius, width - post_radius
    rail_height = height - 0.03
    vertices = [(left, 0, 0.04), (right, 0, 0.04), (right, 0, rail_height), (left, 0, rail_height)]
    faces = [(0, 1, 2, 3)]
    repeat = (right - left) / 0.9
    uvs = [((0, 0), (repeat, 0), (repeat, 1), (0, 1))]
    smooth_faces = set()

    def tube(start, end, radius, *, along_x=False):
        first = len(vertices)
        sides = 12
        for x, y, z in (start, end):
            for index in range(sides):
                a, b = (radius * fn(tau * index / sides) for fn in (cos, sin))
                vertices.append((x, y + a, z + b) if along_x else (x + a, y + b, z))
        length = end[0] - start[0] if along_x else end[2] - start[2]
        for index in range(sides):
            a, b = first + index, first + (index + 1) % sides
            u0, u1 = index / sides, (index + 1) / sides
            smooth_faces.add(len(faces))
            faces.append((a, b, b + sides, a + sides))
            uvs.append(((u0, 0), (u1, 0), (u1, length), (u0, length)))
        faces.extend((tuple(reversed(range(first, first + sides))), tuple(range(first + sides, first + 2 * sides))))
        cap_uv = [(0.5 + 0.25 * cos(tau * i / sides), 0.5 + 0.25 * sin(tau * i / sides)) for i in range(sides)]
        uvs.extend((list(reversed(cap_uv)), cap_uv))

    for x in (left, right):
        tube((x, 0, -0.05), (x, 0, height), post_radius)
    tube((left, 0, rail_height), (right, 0, rail_height), 0.026, along_x=True)

    mesh = bpy.data.meshes.new(FENCE_NAME)
    mesh.from_pydata(vertices, [], faces)
    for surface in (WIRE, STEEL):
        mesh.materials.append(fence_material(bpy, game, surface))
    uv = mesh.uv_layers.new(name="UVMap00")
    for face, coordinates in zip(mesh.polygons, uvs, strict=True):
        face.material_index = int(face.index != 0)
        face.use_smooth = face.index in smooth_faces
        for corner, coordinate in zip(face.loop_indices, coordinates, strict=True):
            uv.uv[corner].vector = coordinate

    panel = bpy.data.objects.new(FENCE_NAME, mesh)
    bpy.context.scene.collection.objects.link(panel)
    bays = panel.modifiers.new("Fence Bays (3 m)", "ARRAY")
    bays.count = 1
    bays.use_relative_offset = False
    bays.use_constant_offset = True
    bays.constant_offset_displace = (width, 0, 0)
    return panel


def build_fence_runs(bpy, game, runs):
    """Create exportable fence panels on fenced barrier runs and standalone chain-link fence runs."""
    fenced_runs = [run for run in runs if run.fenced or run.fence_only]
    if not fenced_runs:
        return []

    template = build_fence_panel(bpy, game)
    source = template.data
    source_vertices = [tuple(vertex.co) for vertex in source.vertices]
    source_faces = [tuple(polygon.vertices) for polygon in source.polygons]
    source_materials = tuple(source.materials)
    source_uv = source.uv_layers.active
    if source_uv is None:
        raise ValueError(f"{FENCE_NAME!r} must have UV coordinates for its PMR materials.")
    source_uv_name = source_uv.name
    source_face_uvs = [
        [tuple(source_uv.data[index].uv) for index in polygon.loop_indices]
        for polygon in source.polygons
    ]
    source_material_indices = [polygon.material_index for polygon in source.polygons]
    source_smoothing = [polygon.use_smooth for polygon in source.polygons]
    bpy.data.objects.remove(template, do_unlink=True)
    bpy.data.meshes.remove(source)

    scene = bpy.context.scene
    collection = next((item for item in scene.collection.children_recursive
                      if item.name == FENCE_COLLECTION), None)
    if collection is None:
        collection = bpy.data.collections.new(FENCE_COLLECTION)
        scene.collection.children.link(collection)

    result = []
    for run in fenced_runs:
        vertices = []
        faces = []
        face_uvs = []
        for start, end in zip(run.joints, run.joints[1:]):
            dx, dy, dz = (b - a for a, b in zip(start, end))
            horizontal_length = (dx * dx + dy * dy) ** 0.5
            if horizontal_length < 0.001:
                raise ValueError(f"{run.name!r} has a vertical or coincident fence section.")
            section_length = (dx * dx + dy * dy + dz * dz) ** 0.5
            normal_x, normal_y = -dy / horizontal_length, dx / horizontal_length
            base_height = 0.0 if run.fence_only else run.stock.maximum[1] - run.stock.minimum[1]
            offset = len(vertices)
            for x, y, z in source_vertices:
                along = x / FENCE_PANEL_WIDTH
                vertices.append((
                    start[0] + dx * along + normal_x * y,
                    start[1] + dy * along + normal_y * y,
                    start[2] + dz * along + z + base_height,
                ))
            faces.extend(tuple(offset + index for index in face) for face in source_faces)
            for face_index, coordinates in enumerate(source_face_uvs):
                if source_material_indices[face_index] == 0:
                    scale = section_length / FENCE_PANEL_WIDTH
                    coordinates = [(u * scale, v) for u, v in coordinates]
                face_uvs.append(coordinates)

        mesh = bpy.data.meshes.new(f"{run.name} Fence")
        mesh.from_pydata(vertices, [], faces)
        for material in source_materials:
            mesh.materials.append(material)
        uv_layer = mesh.uv_layers.new(name=source_uv_name)
        for polygon_index, polygon in enumerate(mesh.polygons):
            polygon.material_index = source_material_indices[polygon_index % len(source_faces)]
            polygon.use_smooth = source_smoothing[polygon_index % len(source_faces)]
            for loop_index, coordinate in zip(polygon.loop_indices, face_uvs[polygon_index], strict=True):
                uv_layer.data[loop_index].uv = coordinate

        obj = bpy.data.objects.new(f"{run.name} Fence", mesh)
        obj["pmr_generated_fence"] = True
        collection.objects.link(obj)
        result.append(obj)
    return result
