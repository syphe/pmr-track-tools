"""Build static concrete collision meshes for every exported PMR kerb surface."""

from dataclasses import dataclass
from math import isfinite

from pmr_i3d import static_collision_scene
from pmr_marshal_posts import game_position


KERB_COLLISION_MATERIAL = "concs_csm"
KERB_COLLISION_COLOR = (0.65, 0.65, 0.65, 1.0)


@dataclass(frozen=True)
class KerbSurface:
    name: str
    vertices: tuple
    faces: tuple


def read_kerb_surfaces(bpy, objects, kerb_signatures):
    """Extract only kerb-material triangles from the already evaluated export meshes."""
    from pmr_track_materials import TEXTURE_SLOTS, asset_surface

    kerb_material_names = set(kerb_signatures.values())
    # The PMR material library also has a built-in kerb surface independent of game assets.
    kerb_material_names.add("Kerb")
    depsgraph = bpy.context.evaluated_depsgraph_get()
    surfaces = []

    for obj in sorted(objects, key=lambda item: item.name):
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            kerb_polygons = set()
            for polygon in mesh.polygons:
                index = polygon.material_index
                material = mesh.materials[index] if index < len(mesh.materials) else None
                surface = asset_surface(
                    material.get("customShader"),
                    material.get("customShaderVariation"),
                    [material.get(f"customTexture_{slot}") for slot in TEXTURE_SLOTS],
                    kerb_signatures,
                ) if material else None
                if surface in kerb_material_names:
                    kerb_polygons.add(polygon.index)
            if not kerb_polygons:
                continue

            mesh.calc_loop_triangles()
            faces = tuple(
                tuple(triangle.vertices)
                for triangle in mesh.loop_triangles
                if triangle.polygon_index in kerb_polygons
            )
            if not faces:
                raise ValueError(f"Kerb surface {obj.name!r} has no evaluated triangles.")
            used_vertices = sorted({index for face in faces for index in face})
            remap = {old: new for new, old in enumerate(used_vertices)}
            world = evaluated.matrix_world
            vertices = tuple(game_position(world @ mesh.vertices[index].co) for index in used_vertices)
            faces = tuple(tuple(remap[index] for index in face) for face in faces)
            if not all(isfinite(value) for vertex in vertices for value in vertex):
                raise ValueError(f"Kerb surface {obj.name!r} has non-finite collision vertices.")

            name = obj.name.removesuffix("_surface") + "_csm"
            surfaces.append(KerbSurface(name, vertices, faces))
        finally:
            evaluated.to_mesh_clear()

    return tuple(surfaces)


def kerb_collision_scene(name, surfaces):
    root = static_collision_scene(
        name,
        ((surface.name, KERB_COLLISION_MATERIAL, KERB_COLLISION_COLOR, surface.vertices, surface.faces)
         for surface in surfaces),
    )
    for shape in root.findall("Scene/TransformGroup/Shape"):
        shape.set("collisionFilterGroup", "0x1")
    return root


def validate_kerb_collision(root, surfaces):
    materials = {item.get("materialId"): item.get("name") for item in root.findall("Materials/Material")}
    shapes = root.findall("Scene/TransformGroup/Shape")
    expected = {surface.name for surface in surfaces}
    if (len(shapes) != len(expected)
            or {shape.get("name") for shape in shapes} != expected
            or any(materials.get(shape.get("materialIds")) != KERB_COLLISION_MATERIAL
                   or shape.get("static") != "true"
                   or shape.get("collisionFilterGroup") != "0x1"
                   or shape.get("collisionFilterMask") != "0x1c"
                   for shape in shapes)):
        raise ValueError("The converted kerb collision I3D lost concrete contact material or physics settings.")
