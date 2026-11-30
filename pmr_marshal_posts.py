"""Export the Northampton marshal hut used by the survey-built Ruapuna track."""

from dataclasses import dataclass
from math import atan2, degrees, isfinite
import shutil
from xml.etree import ElementTree as ET

from pmr_i3d import i3d_vector, next_node_id, static_collision_scene, validate_static_collision


MARSHAL_GUIDE = "pmr_marshal_post"
STOCK_SCENE = "tracks/northampton/Props/northampton_props_set/northampton_props_set.i3d"
STOCK_HUT = "northampton_marshal_hut_c_000"
HUT_NAME = "northampton_marshal_hut"
HUT_ASSET = f"props/{HUT_NAME}.i3d"
MARSHAL_COLOR = (0.24, 0.85, 0.70, 1.0)
COLLISION_MATERIAL = "cwall_csm"

# LOD A bounds measured in GIANTS Editor, with the baked track placement removed.
FOOTPRINT = ((-1.31666, -1.14811), (1.31610, -1.14811), (1.31610, 1.14811), (-1.31666, 1.14811))
HUT_HEIGHT = 3.07222
BOX_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
             (0, 4), (1, 5), (2, 6), (3, 7))
BOX_FACES = ((0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
             (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7))


@dataclass(frozen=True)
class MarshalPost:
    name: str
    position: tuple
    yaw: float
    scale: tuple
    vertices: tuple


def hut_vertices(base=0):
    return [(x, y, z) for z in (base, HUT_HEIGHT) for x, y in FOOTPRINT]


def game_position(point):
    x, y, z = point
    return x, z, -y


def stock_hut_scene(game):
    if game is None:
        raise ValueError("Supply the PMR installation with --game to resolve the stock marshal hut.")
    source = game / "data" / STOCK_SCENE
    if not source.is_file():
        raise FileNotFoundError(f"Missing Northampton props scene: {source}")
    return source


def read_marshal_posts(bpy, game):
    from mathutils import Vector

    guides = sorted((obj for obj in bpy.context.scene.objects if obj.get(MARSHAL_GUIDE) and not obj.hide_render),
                    key=lambda obj: obj.name)
    if not guides:
        return []
    stock_hut_scene(game)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    posts = []
    for obj in guides:
        world = obj.evaluated_get(depsgraph).matrix_world
        axes = [world.col[i].to_3d() for i in range(3)]
        scale = tuple(axis.length for axis in axes)
        if not all(isfinite(value) for row in world for value in row) or min(scale) < 0.001:
            raise ValueError(f"{obj.name!r} needs a finite transform with nonzero scale.")
        x, y, z = (axis.normalized() for axis in axes)
        if (abs(x.z) > 1e-5 or abs(y.z) > 1e-5 or abs(z.x) > 1e-5 or abs(z.y) > 1e-5 or z.z <= 0
                or abs(x.dot(y)) > 1e-5 or x.cross(y).z < 1 - 1e-5):
            raise ValueError(f"Keep {obj.name!r} upright with Z rotation and no mirrored scale or shear.")
        vertices = tuple(game_position(world @ Vector(vertex)) for vertex in hut_vertices(base=-0.025))
        posts.append(MarshalPost(obj.name, game_position(world.translation), degrees(atan2(x.y, x.x)),
                                 (scale[0], scale[2], scale[1]), vertices))
    return posts


def write_stock_hut_source(game, target):
    """Isolate one hut and the materials used by its three stock LODs."""
    stock = stock_hut_scene(game)
    data = game.resolve() / "data"
    root = ET.parse(stock).getroot()
    scene = root.find("Scene")
    hut = scene.find(f".//TransformGroup[@name='{STOCK_HUT}']")
    if hut is None or len(hut.findall("Shape")) != 3:
        raise ValueError(f"Could not find the three LODs of {STOCK_HUT} in {stock}.")
    scene.clear()
    scene.append(hut)
    hut.set("name", HUT_NAME)
    hut.attrib.pop("translation", None)
    hut.attrib.pop("rotation", None)
    material_ids = set()
    for shape in hut.findall("Shape"):
        shape.attrib.pop("rotation", None)
        material_ids.update(shape.attrib["materialIds"].replace(",", " ").split())

    shapes = root.find("Shapes")
    stock_shapes = stock.parent / shapes.attrib["externalShapesFile"]
    # Keep this temporary input beside the source I3D. The converter can't
    # open long relative paths from a staged build or reach another drive.
    shutil.copyfile(stock_shapes, target.parent / stock_shapes.name)
    shapes.set("externalShapesFile", stock_shapes.name)

    materials = root.find("Materials")
    file_ids = set()
    for material in list(materials):
        if material.get("materialId") in material_ids:
            file_ids.add(material.get("customShaderId"))
            file_ids.update(node.get("fileId") for node in material.iter() if node.get("fileId"))
        else:
            materials.remove(material)
    files = root.find("Files")
    for entry in list(files):
        if entry.get("fileId") not in file_ids:
            files.remove(entry)
            continue
        filename = entry.attrib["filename"].replace("\\", "/")
        path = data / filename[6:] if filename.startswith("$data/") else (stock.parent / filename).resolve()
        if path.suffix.lower() == ".png" and not path.is_file() and path.with_suffix(".dds").is_file():
            path = path.with_suffix(".dds")
        if not path.is_file():
            raise FileNotFoundError(f"Missing stock marshal hut dependency: {path}")
        entry.set("filename", "$data/" + path.relative_to(data).as_posix())
    attributes = root.find("UserAttributes")
    if attributes is not None:
        root.remove(attributes)
    ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)


def add_marshal_references(root, posts):
    files = root.find("Files")
    scene = root.find("Scene")
    if files is None or scene is None or len(scene) != 1 or scene[0].tag != "TransformGroup":
        raise ValueError("The track I3D needs its single track surface root to attach marshal posts.")
    file_id = str(1 + max((int(entry.attrib["fileId"]) for entry in files.findall("File")), default=0))
    ET.SubElement(files, "File", fileId=file_id, filename=HUT_ASSET)
    node_id = int(next_node_id(scene))
    group = ET.SubElement(scene[0], "TransformGroup", name="marshal_posts", nodeId=str(node_id))
    # The converter renames references after their model roots. Put the
    # authored name and transform on a parent group to retain both.
    for index, post in enumerate(posts):
        placement_id = node_id + 1 + 2 * index
        placement = ET.SubElement(group, "TransformGroup", name=post.name, nodeId=str(placement_id),
                                  translation=i3d_vector(post.position), rotation=i3d_vector((0, post.yaw, 0)),
                                  scale=i3d_vector(post.scale))
        ET.SubElement(placement, "ReferenceNode", name=HUT_NAME, nodeId=str(placement_id + 1), referenceId=file_id)


def validate_marshal_references(root, posts):
    files = {entry.get("fileId"): entry.get("filename") for entry in root.findall("Files/File")}
    group = root.find("Scene/TransformGroup/TransformGroup[@name='marshal_posts']")
    if (group is None or len(group) != len(posts)
            or {placement.get("name") for placement in group} != {post.name for post in posts}):
        raise ValueError("The converted track I3D lost its stock marshal post references.")
    for placement in group:
        refs = placement.findall("ReferenceNode")
        if len(refs) != 1 or files.get(refs[0].get("referenceId")) != HUT_ASSET:
            raise ValueError(f"The converted track I3D lost the marshal hut for {placement.get('name')!r}.")


def marshal_collision_scene(name, posts):
    return static_collision_scene(name, ((f"{post.name}_csm", COLLISION_MATERIAL, MARSHAL_COLOR,
                                         post.vertices, BOX_FACES) for post in posts))


def validate_marshal_collision(root, posts):
    validate_static_collision(root, {f"{post.name}_csm": COLLISION_MATERIAL for post in posts})
