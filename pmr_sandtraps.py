"""Editable PMR sand-trap meshes and their gravel collision surfaces."""

from dataclasses import dataclass
from math import isfinite

from pmr_i3d import static_collision_scene
from pmr_marshal_posts import game_position


SANDTRAP_COLLECTION = "sandtraps"
SANDTRAP_GUIDE = "pmr_sand_trap"
COLLISION_MATERIAL = "grv_csm"
SANDTRAP_COLOR = (0.66, 0.53, 0.3, 1.0)


@dataclass(frozen=True)
class SandTrap:
    name: str
    vertices: tuple
    faces: tuple


def read_sandtraps(bpy):
    from pmr_track_materials import TEXTURE_SLOTS, asset_surface

    scene = bpy.context.scene
    collection = next((item for item in scene.collection.children_recursive
                       if item.name == SANDTRAP_COLLECTION), None)
    if collection is None:
        return ()

    marked_non_mesh = next((item for item in collection.all_objects
                            if item.get(SANDTRAP_GUIDE) and item.type != "MESH"), None)
    if marked_non_mesh is not None:
        raise ValueError(f"{marked_non_mesh.name!r} is marked as a sand trap but is not a mesh.")

    traps = []
    for obj in sorted((item for item in collection.all_objects if item.type == "MESH"),
                      key=lambda item: item.name):
        if not obj.visible_get():
            raise ValueError(f"Sand trap {obj.name!r} must be visible to export.")
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.to_mesh()
        try:
            if not mesh.polygons:
                raise ValueError(f"Sand trap {obj.name!r} has no evaluated faces.")
            for index in {face.material_index for face in mesh.polygons}:
                material = mesh.materials[index] if index < len(mesh.materials) else None
                maps = [material.get(f"customTexture_{slot}") for slot in TEXTURE_SLOTS] if material else ()
                if not material or asset_surface(material.get("customShader"),
                                                  material.get("customShaderVariation"), maps) != "Gravel":
                    raise ValueError(f"Sand trap {obj.name!r} must use the PMR Gravel material.")
            mesh.calc_loop_triangles()
            world = evaluated.matrix_world
            vertices = tuple(game_position(world @ vertex.co) for vertex in mesh.vertices)
            faces = tuple(tuple(triangle.vertices) for triangle in mesh.loop_triangles)
            if not faces or any(not isfinite(value) for vertex in vertices for value in vertex):
                raise ValueError(f"Sand trap {obj.name!r} needs finite mesh geometry.")
            traps.append(SandTrap(obj.name, vertices, faces))
        finally:
            evaluated.to_mesh_clear()
    return tuple(traps)


def sandtrap_collision_scene(name, traps):
    root = static_collision_scene(
        name,
        ((f"{trap.name}_csm", COLLISION_MATERIAL, SANDTRAP_COLOR, trap.vertices, trap.faces)
         for trap in traps),
    )
    for shape in root.findall("Scene/TransformGroup/Shape"):
        shape.set("collisionFilterGroup", "0x1")
    return root


def validate_sandtrap_collision(root, traps):
    materials = {item.get("materialId"): item.get("name") for item in root.findall("Materials/Material")}
    shapes = root.findall("Scene/TransformGroup/Shape")
    expected = {f"{trap.name}_csm" for trap in traps}
    if (len(shapes) != len(expected) or {shape.get("name") for shape in shapes} != expected
            or any(materials.get(shape.get("materialIds")) != COLLISION_MATERIAL
                   or shape.get("static") != "true"
                   or shape.get("collisionFilterGroup") != "0x1"
                   or shape.get("collisionFilterMask") != "0x1c"
                   for shape in shapes)):
        raise ValueError("The converted sand-trap I3D lost its gravel collision surfaces or physics settings.")
