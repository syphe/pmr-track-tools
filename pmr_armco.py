"""Procedural single-rail Armco guardrail mesh and stock PMR materials."""

from math import atan2, cos, hypot, sin

from pmr_track_materials import material_signature


ARMCO_SHADER = "$data/shaders/str4_propShader.xml"
ARMCO_MAPPINGS = "$data/shaders/blenderparammappings/str4_propShaderMappings.xml"
ARMCO_SLOTS = ("base_color", "normal_map", "orm")
ARMCO_RAIL = "Armco Guardrail"
ARMCO_POST = "Armco Post"
ARMCO_TEXTURES = {
    ARMCO_RAIL: "ASSETS/textures/armco/gen_armco",
    ARMCO_POST: "ASSETS/textures/armco/t_gen_armco_03_end",
}

ARMCO_MODULE_LENGTH = 4.0
ARMCO_POST_SPACING = 2.0
ARMCO_HEIGHT = 1.0364
ARMCO_WIDTH = 0.15

# Single W-beam rail cross-section (y_across, z_local, v_coord) matching tt_armco_140_loda.
# Front face (+Y) maps to the upper half of gen_armco_a.dds (v in [0.50, 1.00]);
# back face (-Y) maps to the lower half (v in [0.00, 0.48]).
_TIER_OFFSETS = (
    (0.000, 0.999, 0.828, 0.477, 0.321),
    (0.351, 0.827, 0.656, 0.317, 0.161),
    (0.706, 0.652, 0.500, 0.159, 0.005),
)

_W_BEAM_LOCAL = (
    # Front face (bottom to top, +Y side)
    (-0.016, 0.000, 0.000, True),
    (0.025, 0.042, 0.150, True),
    (0.025, 0.088, 0.275, True),
    (-0.016, 0.134, 0.425, True),
    (-0.016, 0.195, 0.575, True),
    (0.025, 0.243, 0.725, True),
    (0.025, 0.287, 0.850, True),
    (-0.016, 0.330, 1.000, True),
    # Back face (top to bottom, -Y side)
    (-0.022, 0.322, 1.000, False),
    (0.016, 0.284, 0.850, False),
    (0.016, 0.246, 0.725, False),
    (-0.025, 0.199, 0.575, False),
    (-0.025, 0.131, 0.425, False),
    (0.016, 0.085, 0.275, False),
    (0.016, 0.046, 0.150, False),
    (-0.022, 0.008, 0.000, False),
)


def armco_maps(surface):
    return tuple(f"$data/{ARMCO_TEXTURES[surface]}_{channel}.dds" for channel in ("a", "n", "orm"))


def armco_surface(shader, textures):
    if not isinstance(shader, str) or not shader.replace("\\", "/").casefold().endswith(
        ARMCO_SHADER.removeprefix("$data").casefold()
    ):
        return None
    filenames = material_signature(textures)
    return next((surface for surface in ARMCO_TEXTURES if filenames == material_signature(armco_maps(surface))), None)


def armco_material(bpy, game, surface):
    name = f"PMR {surface}"
    existing = bpy.data.materials.get(name)
    if existing is not None:
        return existing
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.use_backface_culling = True
    material.diffuse_color = (0.58, 0.60, 0.63, 1.0) if surface == ARMCO_RAIL else (0.36, 0.38, 0.40, 1.0)
    material["customShader"] = ARMCO_SHADER
    material["customMappings"] = ARMCO_MAPPINGS
    material["customParameter_factor_detail_ao"] = "1"
    tree = material.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.location = (480, 100)
    tree.nodes.get("Material Output").location = (810, 100)
    textures = []
    for index, (slot, path) in enumerate(zip(ARMCO_SLOTS, armco_maps(surface), strict=True)):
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
    return material


def _tier_profiles():
    profiles = []
    for z0, fv0, fv1, bv0, bv1 in _TIER_OFFSETS:
        ring = []
        for y, dz, t, is_front in _W_BEAM_LOCAL:
            v = fv0 + (fv1 - fv0) * t if is_front else bv0 + (bv1 - bv0) * t
            ring.append((y, z0 + dz, v))
        profiles.append(ring)
    return profiles


def _add_post(vertices, faces, face_uvs, face_mats, center, heading):
    hx, hy = cos(heading) * 0.04, sin(heading) * 0.04
    nx, ny = -sin(heading), cos(heading)
    # Place post behind the rail (-Y side of the run)
    y_front, y_back = -0.025, -0.105
    z0, z1 = center[2] - 0.12, center[2] + 1.05
    cx, cy = center[0], center[1]
    base = len(vertices)
    corners = (
        (cx - hx + nx * y_back, cy - hy + ny * y_back),
        (cx + hx + nx * y_back, cy + hy + ny * y_back),
        (cx + hx + nx * y_front, cy + hy + ny * y_front),
        (cx - hx + nx * y_front, cy - hy + ny * y_front),
    )
    for x, y in corners:
        vertices.append((x, y, z0))
    for x, y in corners:
        vertices.append((x, y, z1))
    # 4 side faces + top cap
    for i in range(4):
        j = (i + 1) % 4
        faces.append((base + i, base + j, base + 4 + j, base + 4 + i))
        face_uvs.append(((0.0, 0.0), (0.25, 0.0), (0.25, 1.0), (0.0, 1.0)))
        face_mats.append(1)
    faces.append((base + 4, base + 5, base + 6, base + 7))
    face_uvs.append(((0.0, 0.0), (0.25, 0.0), (0.25, 0.25), (0.0, 0.25)))
    face_mats.append(1)


def build_armco_runs(bpy, game, runs):
    """Create exportable single-rail 3-tier Armco meshes with posts for Armco barrier runs."""
    from pmr_fence import FENCE_COLLECTION

    armco_runs = [run for run in runs if run.armco]
    if not armco_runs:
        return []

    rail_mat = armco_material(bpy, game, ARMCO_RAIL)
    post_mat = armco_material(bpy, game, ARMCO_POST)
    profiles = _tier_profiles()

    scene = bpy.context.scene
    collection = next((item for item in scene.collection.children_recursive
                       if item.name == FENCE_COLLECTION), None)
    if collection is None:
        collection = bpy.data.collections.new(FENCE_COLLECTION)
        scene.collection.children.link(collection)

    result = []
    for run in armco_runs:
        joints = run.joints
        headings = [atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(joints, joints[1:])]
        # Mitered transverse direction at each joint
        normals = []
        for before, after in zip([headings[0], *headings], [*headings, headings[-1]], strict=True):
            turn = after - before
            half_turn = atan2(sin(turn), cos(turn)) / 2
            heading = before + half_turn
            scale = 1.0 / max(cos(half_turn), 2.0 / 3.0)
            normals.append((-sin(heading) * scale, cos(heading) * scale))

        vertices = []
        faces = []
        face_uvs = []
        face_mats = []

        # Extrude each of the 3 W-beam rail tiers along the joints
        for ring in profiles:
            ring_len = len(ring)
            ring_starts = []
            for (jx, jy, jz), (nx, ny) in zip(joints, normals, strict=True):
                ring_starts.append(len(vertices))
                for y_off, z_off, _ in ring:
                    vertices.append((jx + nx * y_off, jy + ny * y_off, jz + z_off))

            for seg_idx, (a, b) in enumerate(zip(joints, joints[1:])):
                seg_len = hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2])
                u_span = seg_len / ARMCO_MODULE_LENGTH
                r0 = ring_starts[seg_idx]
                r1 = ring_starts[seg_idx + 1]
                for i in range(ring_len):
                    j = (i + 1) % ring_len
                    v0 = ring[i][2]
                    v1 = ring[j][2]
                    # Winding matches outward normal when extruding along +X with profile CCW in (Y, Z)
                    faces.append((r0 + i, r1 + i, r1 + j, r0 + j))
                    face_uvs.append(((0.0, v0), (u_span, v0), (u_span, v1), (0.0, v1)))
                    face_mats.append(0)

            # Cap start and end of each tier with quads pairing front & back vertices
            start_ring = ring_starts[0]
            end_ring = ring_starts[-1]
            for i in range(7):
                # Front i..i+1 paired with back 15-i..14-i
                b0, b1 = 15 - i, 14 - i
                faces.append((start_ring + i, start_ring + i + 1, start_ring + b1, start_ring + b0))
                face_uvs.append(((0.0, 0.0), (0.05, 0.0), (0.05, 0.05), (0.0, 0.05)))
                face_mats.append(0)
                faces.append((end_ring + i + 1, end_ring + i, end_ring + b0, end_ring + b1))
                face_uvs.append(((0.0, 0.0), (0.05, 0.0), (0.05, 0.05), (0.0, 0.05)))
                face_mats.append(0)

        # Place vertical steel posts every ~2 m along the run
        for seg_idx, (a, b) in enumerate(zip(joints, joints[1:])):
            heading = headings[seg_idx]
            seg_len = hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2])
            steps = max(1, round(seg_len / ARMCO_POST_SPACING))
            for k in range(steps):
                t = k / steps
                pos = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)
                _add_post(vertices, faces, face_uvs, face_mats, pos, heading)
        _add_post(vertices, faces, face_uvs, face_mats, joints[-1], headings[-1])

        mesh = bpy.data.meshes.new(f"{run.name} Armco")
        mesh.from_pydata(vertices, [], faces)
        mesh.materials.append(rail_mat)
        mesh.materials.append(post_mat)
        uv_layer = mesh.uv_layers.new(name="UVMap00")
        for poly_idx, polygon in enumerate(mesh.polygons):
            polygon.material_index = face_mats[poly_idx]
            polygon.use_smooth = False
            for loop_idx, coord in zip(polygon.loop_indices, face_uvs[poly_idx], strict=True):
                uv_layer.data[loop_idx].uv = coord
        mesh.update()

        obj = bpy.data.objects.new(f"{run.name} Armco", mesh)
        obj["pmr_generated_armco"] = True
        collection.objects.link(obj)
        result.append(obj)
    return result
