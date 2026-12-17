"""Export stock PMR barrier models and their static collision meshes."""

from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, sin
from xml.etree import ElementTree as ET

from pmr_i3d import next_node_id, static_collision_scene, validate_static_collision


STOCK_MODEL = "pmr_stock_i3d"
FENCED_GUIDE = "pmr_fenced_concrete_barrier"
ARMCO_GUIDE = "pmr_armco_barrier"
FENCE_GUIDE = "pmr_chain_link_fence"
FOOTPRINT_INDEX = "pmr_barrier_footprint_index"
PREVIEW_U = "pmr_barrier_preview_u"
PREVIEW_V = "pmr_barrier_preview_v"
SECTIONS_PER_SHAPE = 120


@dataclass(frozen=True)
class StockBarrier:
    name: str
    path: str
    minimum: tuple[float, float, float]
    maximum: tuple[float, float, float]
    preview_color: tuple[float, float, float, float]
    collision_material: str

    @property
    def length(self):
        return self.maximum[0] - self.minimum[0]

    @property
    def width(self):
        return self.maximum[2] - self.minimum[2]


# Root-local bounds of the primary LOD measured in Ruapuna/PMR/infield_barriers.py.
STOCK_BARRIERS = (
    StockBarrier("White Concrete", "$data/tracks/_generic/barriers/conc_wall/gen_conc_bloc_white.i3d",
                 (-1.805500, 0.000009, -0.508013), (1.805510, 0.943535, -0.010462),
                 (0.91, 0.92, 0.94, 1.0), "cwall_csm"),
    StockBarrier("Black Tyre", "$data/ASSETS/Barriers/TWalls/Tires/tire-ins-black_3x2_strip.i3d",
                 (-0.738143, 0, -0.544311), (1.330350, 0.934119, 0.544588),
                 (0.97, 0.75, 0.35, 1.0), "twall_csm"),
)

ARMCO_BARRIER = StockBarrier(
    "Armco", "",
    (0.0, 0.0, -0.075), (4.0, 1.0364, 0.075),
    (0.68, 0.71, 0.75, 1.0), "grdr_csm",
)

CHAIN_LINK_FENCE = StockBarrier(
    "Chain-Link Fence", "",
    (0.0, 0.0, -0.035), (3.0, 1.8, 0.035),
    (0.55, 0.61, 0.59, 1.0), "",
)


@dataclass(frozen=True)
class BarrierRun:
    name: str
    stock: StockBarrier
    joints: tuple
    widths: tuple[float, ...]
    fenced: bool = False
    armco: bool = False
    fence_only: bool = False


def _fenced_ground_target(obj):
    for modifier in obj.modifiers:
        if modifier.type != "NODES" or modifier.node_group is None:
            continue
        socket = next((item for item in modifier.node_group.interface.items_tree
                       if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name == "Ground"), None)
        if socket is not None:
            return modifier.get(socket.identifier)
    return None


def _ground_tree_in_guide_space(obj, ground, depsgraph):
    from mathutils.bvhtree import BVHTree

    evaluated = ground.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        if mesh is None or not mesh.polygons:
            raise ValueError(f"Ground target {ground.name!r} has no evaluated mesh faces.")
        to_guide = obj.matrix_world.inverted_safe() @ evaluated.matrix_world
        vertices = [to_guide @ vertex.co for vertex in mesh.vertices]
        polygons = [polygon.vertices[:] for polygon in mesh.polygons]
        return BVHTree.FromPolygons(vertices, polygons)
    finally:
        evaluated.to_mesh_clear()


def _fenced_curve_joints(obj, stock, depsgraph):
    from mathutils import Vector

    spline = obj.data.splines[0]
    if spline.type != "POLY":
        raise ValueError(f"{obj.name!r} needs an open Poly curve for the fenced barrier guide.")
    points = []
    for point in spline.points:
        world_point = obj.matrix_world @ Vector(point.co[:3])
        if not points or (world_point - points[-1]).length > 1e-6:
            points.append(world_point)
    if len(points) < 2:
        raise ValueError(f"{obj.name!r} needs at least two distinct curve points.")
    lengths = [(b - a).length for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if total < 0.001:
        raise ValueError(f"{obj.name!r} needs at least two distinct curve points.")

    sections = max(1, round(total / stock.length))
    joints = []
    segment = 0
    travelled = 0.0
    for index in range(sections + 1):
        target = total * index / sections
        while segment < len(lengths) - 1 and travelled + lengths[segment] < target:
            travelled += lengths[segment]
            segment += 1
        factor = (target - travelled) / lengths[segment]
        point = points[segment].lerp(points[segment + 1], factor)
        joints.append(tuple(point))

    ground = _fenced_ground_target(obj)
    if ground is not None:
        tree = _ground_tree_in_guide_space(obj, ground, depsgraph)
        to_guide = obj.matrix_world.inverted_safe()
        to_world = obj.matrix_world
        offset = Vector((0, 0, 0.03))
        direction = Vector((0, 0, -1))
        projected = []
        for index, point in enumerate(joints):
            origin = to_guide @ Vector(point) + Vector((0, 0, 50))
            hit, _normal, _face, _distance = tree.ray_cast(origin, direction, 100)
            if hit is None:
                raise ValueError(
                    f"Ground target {ground.name!r} does not reach barrier section {index + 1} "
                    f"on {obj.name!r}. Extend the ground mesh or adjust the guide."
                )
            projected.append(tuple(to_world @ (hit + offset)))
        joints = projected
    return tuple(joints), tuple(stock.width for _ in joints)


def read_barrier_runs(bpy, game):
    scene = bpy.context.scene
    guides = sorted((obj for obj in scene.objects
                     if (STOCK_MODEL in obj or obj.get(ARMCO_GUIDE) or obj.get(FENCE_GUIDE)) and not obj.hide_render),
                    key=lambda obj: obj.name)
    if not guides:
        return []
    barriers = scene.collection.children.get("barriers")
    fences = next((item for item in scene.collection.children_recursive if item.name == "fences"), None)
    for obj in guides:
        if obj.get(FENCE_GUIDE):
            in_barriers = barriers is not None and obj.name in barriers.all_objects
            in_fences = fences is not None and obj.name in fences.all_objects
            if not (in_barriers or in_fences):
                raise ValueError(f"Put chain-link fence guide {obj.name!r} in the scene's fences or barriers collection.")
        elif barriers is None or obj.name not in barriers.all_objects:
            raise ValueError("Put stock barrier guides in the scene's barriers collection.")
    if game is None:
        raise ValueError("Supply the PMR installation with --game to resolve the stock barrier models.")
    models = {stock.path.casefold(): stock for stock in STOCK_BARRIERS}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    runs = []
    for obj in guides:
        armco = bool(obj.get(ARMCO_GUIDE))
        fence_only = bool(obj.get(FENCE_GUIDE))
        if armco:
            stock = ARMCO_BARRIER
        elif fence_only:
            stock = CHAIN_LINK_FENCE
        else:
            stock = models.get(str(obj[STOCK_MODEL]).replace("\\", "/").casefold())
            if stock is None:
                raise ValueError(f"{obj.name!r} has an unknown stock PMR barrier reference: {obj[STOCK_MODEL]!r}.")
            if not (game / stock.path[1:]).is_file():
                raise FileNotFoundError(f"Missing stock barrier {stock.path} under {game}.")
        if obj.type != "CURVE" or len(obj.data.splines) != 1 or obj.data.splines[0].use_cyclic_u:
            raise ValueError(f"{obj.name!r} needs a single open barrier curve.")
        fenced = bool(obj.get(FENCED_GUIDE)) and not armco and not fence_only
        if fenced:
            joints, widths = _fenced_curve_joints(obj, stock, depsgraph)
            runs.append(BarrierRun(obj.name, stock, joints, widths, fenced=True))
            continue
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            if mesh is None:
                raise ValueError(f"{obj.name!r} needs its Stock Barrier Footprint modifier enabled.")
            footprint_index = mesh.attributes.get(FOOTPRINT_INDEX)
            if footprint_index is None:
                # Older guides contain only the wire footprint, with no preview mesh.
                count = len(mesh.vertices)
                if count < 4 or count % 2 or mesh.polygons:
                    raise ValueError(f"{obj.name!r} needs its Stock Barrier Footprint modifier enabled.")
                wire_indices = list(range(count))
            else:
                ordered = sorted((int(item.value), index) for index, item in enumerate(footprint_index.data)
                                 if item.value > 0)
                if len(ordered) < 4 or len(ordered) % 2 or [value for value, _ in ordered] != list(
                    range(1, len(ordered) + 1)
                ):
                    raise ValueError(f"{obj.name!r} has an invalid stock barrier footprint index.")
                wire_indices = [index for _, index in ordered]
                wire_vertices = set(wire_indices)
                rungs = {
                    tuple(sorted((wire_indices[i], wire_indices[i + 1])))
                    for i in range(0, len(wire_indices), 2)
                }
                rails = {
                    tuple(sorted((wire_indices[i], wire_indices[i + 2])))
                    for i in range(len(wire_indices) - 2)
                }
                edges = {tuple(sorted(edge.vertices)) for edge in mesh.edges
                         if edge.vertices[0] in wire_vertices and edge.vertices[1] in wire_vertices}
                if edges != rungs | rails:
                    raise ValueError(f"{obj.name!r} does not evaluate to a continuous stock barrier footprint.")

            count = len(wire_indices)
            if count < 4 or count % 2:
                raise ValueError(f"{obj.name!r} needs its Stock Barrier Footprint modifier enabled.")
            if footprint_index is None:
                rungs = {(i, i + 1) for i in range(0, count, 2)}
                rails = {(i, i + 2) for i in range(count - 2)}
                if {tuple(sorted(edge.vertices)) for edge in mesh.edges} != rungs | rails:
                    raise ValueError(f"{obj.name!r} does not evaluate to a continuous stock barrier footprint.")
            world = evaluated.matrix_world
            pairs = [(world @ mesh.vertices[wire_indices[i]].co, world @ mesh.vertices[wire_indices[i + 1]].co)
                     for i in range(0, count, 2)]
            joints = tuple(tuple((a + b) * 0.5) for a, b in pairs)
            widths = tuple((b - a).length for a, b in pairs)
            if min(widths) <= 0 or any(hypot(b[0] - a[0], b[1] - a[1]) < 0.001
                                      for a, b in zip(joints, joints[1:])):
                raise ValueError(f"{obj.name!r} has a zero-width section or coincident joints.")
            runs.append(BarrierRun(obj.name, stock, joints, widths, armco=armco, fence_only=fence_only))
        finally:
            evaluated.to_mesh_clear()
    return runs


def add_barrier_references(root, runs):
    stock_runs = [run for run in runs if not run.armco and not run.fence_only]
    if not stock_runs:
        return
    files = root.find("Files")
    scene = root.find("Scene")
    if files is None or scene is None or len(scene) != 1 or scene[0].tag != "TransformGroup":
        raise ValueError("The track I3D needs its single track surface root to attach stock barriers.")

    file_ids = {item.attrib["filename"].casefold(): item.attrib["fileId"] for item in files.findall("File")}
    file_id = 1 + max((int(item) for item in file_ids.values()), default=0)
    node_id = int(next_node_id(scene))

    def node(parent, tag, name, **attrs):
        nonlocal node_id
        child = ET.SubElement(parent, tag, name=name, nodeId=str(node_id), **attrs)
        node_id += 1
        return child

    def vector(x, y, z):
        return f"{x:.9g} {y:.9g} {z:.9g}"

    group = node(scene[0], "TransformGroup", "stock_barriers")
    for run in stock_runs:
        stock = run.stock
        key = stock.path.casefold()
        if key not in file_ids:
            file_ids[key] = str(file_id)
            ET.SubElement(files, "File", fileId=str(file_id), filename=stock.path)
            file_id += 1
        row = node(group, "TransformGroup", run.name)
        center_x = (stock.minimum[0] + stock.maximum[0]) * 0.5
        center_z = (stock.minimum[2] + stock.maximum[2]) * 0.5
        for index, (a, b) in enumerate(zip(run.joints, run.joints[1:])):
            dx, dy, dz = (end - start for start, end in zip(a, b))
            tilt = atan2(dz, hypot(dx, dy))
            c, s = cos(tilt), sin(tilt)
            scale_x = hypot(dx, dy, dz) / stock.length
            scale_z = (run.widths[index] + run.widths[index + 1]) / (2 * stock.width)
            x, y = -center_x * scale_x, -stock.minimum[1]
            middle = tuple((start + end) * 0.5 for start, end in zip(a, b))
            # Blender XY becomes GIANTS X/-Z. Keep yaw on the parent so
            # the module's pitch and stock-origin adjustment stay local.
            placement = node(row, "TransformGroup", f"section_{index + 1:03d}",
                             translation=vector(middle[0], middle[2], -middle[1]),
                             rotation=vector(0, degrees(atan2(dy, dx)), 0))
            node(placement, "ReferenceNode", stock.name, referenceId=file_ids[key],
                 translation=vector(x * c - y * s, x * s + y * c, -center_z * scale_z),
                 rotation=vector(0, 0, degrees(tilt)), scale=vector(scale_x, 1, scale_z))


def validate_barrier_references(root, runs):
    stock_runs = [run for run in runs if not run.armco and not run.fence_only]
    if not stock_runs:
        return
    files = {item.get("fileId"): item.get("filename", "").casefold() for item in root.findall("Files/File")}
    group = root.find("Scene/TransformGroup/TransformGroup[@name='stock_barriers']")
    if group is None or len(group) != len(stock_runs):
        raise ValueError("The converted track I3D lost its stock barrier runs.")
    for row, run in zip(group, stock_runs, strict=True):
        refs = row.findall(".//ReferenceNode")
        if len(refs) != len(run.joints) - 1 or any(
            files.get(ref.get("referenceId")) != run.stock.path.casefold() for ref in refs
        ):
            raise ValueError(f"The converted track I3D lost stock references for {run.name!r}.")


def collision_meshes(run):
    headings = [atan2(b[1] - a[1], b[0] - a[0]) for a, b in zip(run.joints, run.joints[1:])]
    height = run.stock.maximum[1] - run.stock.minimum[1]
    vertices = []
    for (x, y, z), width, before, after in zip(run.joints, run.widths, [headings[0], *headings],
                                               [*headings, headings[-1]], strict=True):
        # Share a cross section at each joint. Limit the miter on sharp bends.
        turn = after - before
        half_turn = atan2(sin(turn), cos(turn)) / 2
        heading = before + half_turn
        half_width = width / (2 * max(cos(half_turn), 2 / 3))
        dx, dy = -sin(heading) * half_width, cos(heading) * half_width
        # Embed the base below the guide, as in the survey-built Ruapuna walls.
        bottom, top = z - 0.14, z + height
        vertices.extend(((x - dx, bottom, -y + dy), (x + dx, bottom, -y - dy),
                         (x + dx, top, -y - dy), (x - dx, top, -y + dy)))

    sections = len(headings)
    for first in range(0, sections, SECTIONS_PER_SHAPE):
        last = min(first + SECTIONS_PER_SHAPE, sections)
        faces = []
        for a in range(0, 4 * (last - first), 4):
            for corner in range(4):
                v, w = a + corner, a + (corner + 1) % 4
                faces.extend(((v, w, v + 4), (w, w + 4, v + 4)))
        # Cap only the run ends. Internal chunks meet on the same vertices.
        if first == 0:
            faces.extend(((0, 2, 1), (0, 3, 2)))
        if last == sections:
            end = 4 * (last - first)
            faces.extend(((end, end + 1, end + 2), (end, end + 2, end + 3)))
        yield vertices[4 * first:4 * (last + 1)], faces


def barrier_collision_scene(name, runs):
    collision_runs = [run for run in runs if run.stock.collision_material]
    return static_collision_scene(name, (
        (f"{run.name}_{index:02d}_csm", run.stock.collision_material, run.stock.preview_color, vertices, faces)
        for run in collision_runs for index, (vertices, faces) in enumerate(collision_meshes(run), 1)
    ))


def validate_barrier_collision(root, runs):
    collision_runs = [run for run in runs if run.stock.collision_material]
    expected = {f"{run.name}_{index:02d}_csm": run.stock.collision_material
                for run in collision_runs for index, _ in enumerate(range(0, len(run.joints) - 1, SECTIONS_PER_SHAPE), 1)}
    validate_static_collision(root, expected)
