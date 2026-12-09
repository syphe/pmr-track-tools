"""Stock PMR trees with textured Blender placement previews."""

from contextlib import contextmanager
from dataclasses import dataclass
from math import degrees, isfinite
from xml.etree import ElementTree as ET

from pmr_i3d import i3d_vector, next_node_id
from pmr_marshal_posts import game_position


TREE_GUIDE = "pmr_stock_tree"
TREE_LIBRARY = "data/tracks/trees/STreelibrary"
BROADLEAF = "Broadleaf"
CONIFERS = "Conifers"
SHRUBS = "Shrubs and Hedges"


@dataclass(frozen=True)
class StockTree:
    name: str
    category: str
    source: str
    # Two perpendicular views measured from the stock billboard LOD. Each has
    # horizontal and vertical bounds in metres, then the atlas UV rectangle.
    cards: tuple[tuple[float, ...], tuple[float, ...]]

    @property
    def reference(self):
        return f"${TREE_LIBRARY}/{self.source}.i3d"


TREES = (
    StockTree("Medium Maple", BROADLEAF, "maple_tree/Maple_tree_medium1", (
        (-5.135, 4.502, -0.560, 12.940, 0.524446, 0.339602, 0.753365, 0.661911),
        (-5.409, 4.323, -0.560, 12.940, 0.273488, 0.002441, 0.504699, 0.324751))),
    StockTree("Large Maple", BROADLEAF, "maple_tree/maple_tree_big1", (
        (-9.046, 8.337, -0.626, 17.997, 0.695139, 0.660285, 0.988301, 0.974602),
        (-9.288, 9.995, -0.626, 17.805, 0.009298, 0.002441, 0.335001, 0.313519))),
    StockTree("Young Birch", BROADLEAF, "birchtree/birch_tree_small", (
        (-1.290, 2.495, -0.475, 9.468, 0.646883, 0.002441, 0.830755, 0.492607),
        (-1.894, 1.866, -0.475, 9.468, 0.242874, 0.002441, 0.425539, 0.492607))),
    StockTree("Mature Birch", BROADLEAF, "birchtree/birch_tree_big1", (
        (-5.937, 5.580, -0.680, 19.535, 0.522140, 0.002441, 0.766681, 0.435197),
        (-5.991, 5.910, -0.680, 19.535, 0.002441, 0.002441, 0.255197, 0.435197))),
    StockTree("Elm Tree", BROADLEAF, "Elm_tree/Elm_tree_big1", (
        (-4.806, 5.170, -0.577, 15.771, 0.004928, 0.409506, 0.246119, 0.807666),
        (-5.268, 4.651, -0.577, 15.771, 0.258446, 0.409506, 0.498207, 0.807666))),
    StockTree("Narrow Poplar", BROADLEAF, "Small_thin_high_poplar_trees/Small_thin_high_poplar_trees_medium1", (
        (-3.766, 3.247, -0.527, 16.995, 0.838660, 0.393724, 0.981691, 0.765218),
        (-4.232, 3.462, -0.527, 16.995, 0.008325, 0.004883, 0.166675, 0.376377))),
    StockTree("Eucalyptus", BROADLEAF, "eucalyptus_tree/Eucalyptus_tree_medium1", (
        (-6.784, 6.539, -0.514, 14.049, 0.005442, 0.669108, 0.296499, 0.987705),
        (-6.062, 5.708, -0.514, 14.049, 0.307382, 0.669108, 0.563859, 0.987705))),
    StockTree("Live Oak", BROADLEAF, "Southern_Live_Oak/Southern_Live_Oak_medium1", (
        (-6.342, 5.800, -0.566, 11.713, 0.533887, 0.504883, 0.764213, 0.737910),
        (-6.619, 6.337, -0.566, 11.713, 0.007423, 0.504883, 0.253818, 0.737910))),
    StockTree("Scots Pine", CONIFERS, "Scotspine_round/Scotspine_round_medium1", (
        (-8.127, 8.346, -0.573, 20.324, 0.263703, 0.323534, 0.500402, 0.626242),
        (-7.724, 7.641, -0.573, 20.324, 0.263557, 0.642185, 0.483795, 0.944893))),
    StockTree("Spruce", CONIFERS, "spruce_tree/Spruce_tree_medium2", (
        (-5.421, 4.758, -0.561, 14.276, 0.755907, 0.361484, 0.992460, 0.708561),
        (-5.445, 5.081, -0.561, 14.276, 0.002441, 0.002441, 0.247229, 0.349518))),
    StockTree("Columnar Cypress", CONIFERS, "cypress/Cypress_medium1", (
        (-3.016, 2.819, 0.000, 22.000, 0.013694, 0.542051, 0.136060, 0.992607),
        (-2.806, 2.451, 0.000, 22.000, 0.433039, 0.042051, 0.543024, 0.492607))),
    StockTree("Stone Pine", CONIFERS, "Stone_Pine/Stone_Pine_medium1", (
        (-8.185, 8.072, -0.571, 11.906, 0.354521, 0.474069, 0.636096, 0.687654),
        (-8.479, 9.466, -0.571, 11.906, 0.021814, 0.004883, 0.333347, 0.218469))),
    StockTree("Elm Shrub", SHRUBS, "Elm_tree/Elm_bush1", (
        (-2.699, 2.647, -0.360, 4.128, 0.012611, 0.002441, 0.327878, 0.266414),
        (-2.877, 2.593, -0.360, 4.128, 0.341568, 0.291166, 0.664086, 0.555139))),
    StockTree("Hedge Shrub", SHRUBS, "hedgelike_bush/Hedgelike_bush_medium1", (
        (-0.744, 0.733, -0.160, 1.321, 0.288652, 0.004883, 0.511914, 0.228301),
        (-0.605, 0.716, -0.160, 1.337, 0.274405, 0.754883, 0.473010, 0.980703))),
)


def billboard_texture(game, tree):
    root = ET.parse(game / tree.reference[1:]).getroot()
    material = next((item for item in root.findall("Materials/Material")
                     if item.find("CustomParameter[@name='numberOfBillboards']") is not None), None)
    if material is None:
        raise ValueError(f"The stock {tree.name} has no billboard material.")
    file_id = material.find("Texture").attrib["fileId"]
    entry = root.find(f"Files/File[@fileId='{file_id}']")
    path = game / entry.attrib["filename"].removeprefix("$")
    return (path if path.is_file() else path.with_suffix(".dds")).resolve(strict=True)


def build_tree_guide(bpy, game, tree):
    image = bpy.data.images.load(str(billboard_texture(game, tree)), check_existing=True)
    name = f"PMR {tree.name}"
    material = bpy.data.materials.new(f"{name} Preview")
    material.use_nodes = True
    material.diffuse_color = (0.21, 0.34, 0.12, 1)
    nodes, links = material.node_tree.nodes, material.node_tree.links
    shader = nodes.get("Principled BSDF")
    shader.inputs["Roughness"].default_value = 1
    shader.inputs["Emission Strength"].default_value = 0.3
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.location = (-510, 80)
    cutoff = nodes.new("ShaderNodeMath")
    cutoff.operation = "GREATER_THAN"
    cutoff.inputs[1].default_value = 1 / 3
    cutoff.location = (-240, -90)
    links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    links.new(texture.outputs["Color"], shader.inputs["Emission Color"])
    links.new(texture.outputs["Alpha"], cutoff.inputs[0])
    links.new(cutoff.outputs[0], shader.inputs["Alpha"])

    a, b = tree.cards
    vertices = [(a[0], 0, a[2]), (a[1], 0, a[2]), (a[1], 0, a[3]), (a[0], 0, a[3]),
                (0, b[0], b[2]), (0, b[1], b[2]), (0, b[1], b[3]), (0, b[0], b[3])]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], [(0, 1, 2, 3), (4, 5, 6, 7)])
    mesh.materials.append(material)
    uv = mesh.uv_layers.new(name="UVMap")
    for face, (*_, u0, v0, u1, v1) in zip(mesh.polygons, tree.cards, strict=True):
        for index, coordinates in zip(face.loop_indices, ((u0, v0), (u1, v0), (u1, v1), (u0, v1)), strict=True):
            uv.uv[index].vector = coordinates
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj[TREE_GUIDE] = tree.reference
    return obj, image


def tree_thumbnail(image, card, *, size=128):
    import numpy as np

    left, right, base, top, u0, v0, u1, v1 = card
    width, height = image.size
    if min(width, height) <= 0:
        raise ValueError(f"Could not load the billboard atlas {image.filepath}.")
    atlas = np.empty((height, width, 4), dtype=np.float32)
    image.pixels.foreach_get(atlas.ravel())
    image.buffers_free()
    # Fit the tree at its physical aspect ratio and average alpha at the edges.
    scale = (size - 12) / max(right - left, top - base)
    columns, rows = round((right - left) * scale), round((top - base) * scale)
    supersample = 4
    u = np.linspace(u0, u1, columns * supersample, endpoint=False) * width
    v = np.linspace(v0, v1, rows * supersample, endpoint=False) * height
    samples = atlas[v.astype(int)[:, None], u.astype(int)]
    samples[..., 3] = samples[..., 3] > 1 / 3
    samples[..., :3] *= samples[..., 3:]
    pixels = samples.reshape(rows, supersample, columns, supersample, 4).mean(axis=(1, 3))
    pixels[..., :3] /= np.maximum(pixels[..., 3:], 1e-6)
    preview = np.zeros((size, size, 4), dtype=np.float32)
    x, y = (size - columns) // 2, (size - rows) // 2
    preview[y:y + rows, x:x + columns] = pixels
    return preview.ravel().tolist()


@dataclass(frozen=True)
class TreePlacement:
    name: str
    reference: str
    position: tuple[float, float, float]
    rotation: tuple[float, float, float]
    scale: tuple[float, float, float]


def read_tree_placements(bpy, game):
    from mathutils import Matrix

    guides = sorted((obj for obj in bpy.context.scene.objects if TREE_GUIDE in obj and not obj.hide_render),
                    key=lambda obj: obj.name)
    if not guides:
        return []
    if game is None:
        raise ValueError("Supply the PMR installation with --game to export the stock trees.")
    known_references = {tree.reference for tree in TREES}
    for path in {obj[TREE_GUIDE] for obj in guides}:
        if path not in known_references:
            raise ValueError(f"Unknown stock PMR tree reference: {path!r}.")
        if not (game / path[1:]).is_file():
            raise FileNotFoundError(f"Missing stock PMR tree {path} under {game}.")

    depsgraph = bpy.context.evaluated_depsgraph_get()
    axis = Matrix(((1, 0, 0), (0, 0, 1), (0, -1, 0)))
    placements = []
    for obj in guides:
        world = obj.evaluated_get(depsgraph).matrix_world
        position, quaternion, scale = world.decompose()
        if not all(isfinite(value) for row in world for value in row) or min(scale) < 0.001:
            raise ValueError(f"{obj.name!r} needs a finite transform with positive scale.")
        recomposed = Matrix.LocRotScale(position, quaternion, scale)
        if any(abs(a - b) > 0.0001 for row, result in zip(world, recomposed) for a, b in zip(row, result)):
            raise ValueError(f"{obj.name!r} has shear. Apply the parent scale or use the scene transform directly.")
        rotation = (axis @ quaternion.to_matrix() @ axis.transposed()).to_euler("XYZ")
        placements.append(TreePlacement(obj.name, obj[TREE_GUIDE], game_position(position),
                                        tuple(map(degrees, rotation)), (scale.x, scale.z, scale.y)))
    return placements


def add_tree_references(root, placements):
    files = root.find("Files")
    scene = root.find("Scene")
    file_ids = {entry.attrib["filename"].casefold(): entry.attrib["fileId"] for entry in files.findall("File")}
    next_file = 1 + max((int(value) for value in file_ids.values()), default=0)
    first = int(next_node_id(scene))
    group = ET.SubElement(scene[0], "TransformGroup", name="stock_trees", nodeId=str(first))
    for node_id, placement in enumerate(placements, first + 1):
        key = placement.reference.casefold()
        if key not in file_ids:
            file_ids[key] = str(next_file)
            ET.SubElement(files, "File", fileId=str(next_file), filename=placement.reference)
            next_file += 1
        ET.SubElement(group, "ReferenceNode", name=placement.name, nodeId=str(node_id), referenceId=file_ids[key],
                      translation=i3d_vector(placement.position), rotation=i3d_vector(placement.rotation),
                      scale=i3d_vector(placement.scale))


@contextmanager
def without_tree_references(track):
    """Keep stock tree shaders out of master conversion in the staged build."""
    from export_pmr_terrain import write_xml, xml_root

    original = track.read_bytes()
    root = xml_root(track)
    surface = root.find("Scene/TransformGroup")
    group = surface.find("TransformGroup[@name='stock_trees']")
    if group is None:
        yield
        return

    tree_ids = {node.attrib["referenceId"] for node in group.findall("ReferenceNode")}
    surface.remove(group)
    unused_ids = tree_ids - {node.get("referenceId") for node in root.findall("Scene//ReferenceNode")}
    files = root.find("Files")
    for entry in files.findall("File"):
        if entry.attrib["fileId"] in unused_ids:
            files.remove(entry)
    try:
        write_xml(root, track)
        yield
    finally:
        track.write_bytes(original)
