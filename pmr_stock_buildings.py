"""Stock PMR buildings available as Blender placement assets."""

from dataclasses import dataclass
import json
from math import degrees, isfinite
from pathlib import Path
import shutil
from xml.etree import ElementTree as ET

from pmr_i3d import i3d_vector, next_node_id, static_collision_scene, validate_static_collision
from pmr_marshal_posts import BOX_FACES, game_position


BUILDING_GUIDE = "pmr_stock_building"
PREVIEW_DIR = (
    Path(__file__).resolve().parent
    / "PMR Track Asset Library"
    / "References"
    / "Building Previews"
)
GUIDE_COLOR = (0.47, 0.75, 1.0, 1.0)
COLLISION_MATERIAL = "cwall_csm"


@dataclass(frozen=True)
class Building:
    key: str
    name: str
    category: str
    source: str
    node: str = ""
    solid: bool = False
    view: tuple = (0.8, -1, 0.54)
    ground: float | None = None

    @property
    def reference(self):
        return f"props/{self.key}.i3d" if self.node else f"$data/tracks/{self.source}"

    def source_path(self, game):
        return (game / "data/tracks" / self.source).resolve(strict=True)


BUILDINGS = (
    Building("mosport_shed", "Mosport Paddock Shed", "Paddock Buildings",
             "Mosport/assets/buildings/mos_buildings/mos_buildings.i3d", "mos_old_snacks_lods", True),
    Building("lexington_workshop", "Lexington Workshop", "Paddock Buildings",
             "lexington/assets/buildings/lexington_buildings.i3d", "lexington_tool_tech_autolod", True),
    Building("lexington_store", "Lexington Store Hut", "Paddock Buildings",
             "lexington/assets/buildings/lexington_buildings.i3d", "lexington_store_hut_autolod", True),
    Building("lime_rock_service", "Lime Rock Service Building", "Paddock Buildings",
             "limerock/ASSETS/Buildings/lrp_buildings_set_lods.i3d", "sm_lrp_outer_building01", True),
    Building("lime_rock_medical", "Lime Rock Medical Centre", "Paddock Buildings",
             "limerock/ASSETS/Buildings/lrp_buildings_set_lods.i3d", "SM_lrp_medical_center_01", True, ground=0),
    Building("derby_office", "Derby Circuit Office", "Paddock Buildings",
             "derby/Assets/buildings/building_set01/derby_buildings_set01.i3d", "b15_derby_circuit_office_b", True,
             ground=0),
    Building("generic_garage", "Modular Garage Fit-out", "Paddock Buildings",
             "_generic/garages/gen_simple_garage_wide_w.i3d"),
    Building("generic_grandstand", "Open Grandstand", "Spectator Structures", "_generic/gstand/gen_gstand_01.i3d",
             ground=0),
    Building("generic_camera_platform", "Small Camera Platform", "Spectator Structures",
             "_generic/camera_platforms/gen_camera_platform_small.i3d", ground=0),
    Building("generic_gazebo", "Hospitality Gazebo", "Spectator Structures",
             "_generic/tents/gen_tent_hospitality_small_gazebo.i3d"),
    Building("generic_hospitality", "Large Hospitality Pavilion", "Spectator Structures",
             "_generic/tents/gen_tent_hospitality_large_03.i3d", ground=0),
    Building("generic_portaloo", "Portable Toilet", "Spectator Structures",
             "_generic/portaloo/gen_portaloo_EU.i3d", solid=True),
)


@dataclass(frozen=True)
class BuildingPlacement:
    name: str
    asset: Building
    pivot: tuple
    translation: tuple
    rotation: tuple
    scale: tuple
    collider: tuple


def building_bounds(folder=PREVIEW_DIR):
    return json.loads((folder / "bounds.json").read_text(encoding="utf-8"))


def guide_geometry(building, bounds, base=0):
    lo, hi = bounds
    ground = lo[1] if building.ground is None else building.ground
    pivot = ((lo[0] + hi[0]) / 2, ground, (lo[2] + hi[2]) / 2)
    x = (hi[0] - lo[0]) / 2
    y = (hi[2] - lo[2]) / 2
    footprint = ((-x, -y), (x, -y), (x, y), (-x, y))
    return pivot, [(a, b, z) for z in (base, hi[1] - ground) for a, b in footprint]


def read_buildings(bpy, game):
    from mathutils import Matrix, Vector

    guides = sorted((obj for obj in bpy.context.scene.objects if obj.get(BUILDING_GUIDE) and not obj.hide_render),
                    key=lambda obj: obj.name)
    if not guides:
        return []
    if game is None:
        raise ValueError("Supply the PMR installation with --game to export stock buildings.")
    assets = {building.key: building for building in BUILDINGS}
    bounds = building_bounds()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    axis = Matrix(((1, 0, 0), (0, 0, 1), (0, -1, 0)))
    placements = []
    for guide in guides:
        building = assets.get(guide[BUILDING_GUIDE])
        if building is None:
            raise ValueError(f"Unknown PMR building on {guide.name!r}: {guide[BUILDING_GUIDE]!r}")
        building.source_path(game)
        world = guide.evaluated_get(depsgraph).matrix_world
        position, quaternion, scale = world.decompose()
        if not all(isfinite(value) for row in world for value in row) or min(scale) < 0.001:
            raise ValueError(f"{guide.name!r} needs a finite transform with positive scale.")
        recomposed = Matrix.LocRotScale(position, quaternion, scale)
        if any(abs(a - b) > 0.0001 for original, result in zip(world, recomposed) for a, b in zip(original, result)):
            raise ValueError(f"{guide.name!r} has shear. Apply the parent scale or use the scene transform directly.")
        angles = (axis @ quaternion.to_matrix() @ axis.transposed()).to_euler("XYZ")
        pivot, corners = guide_geometry(building, bounds[building.key], base=-0.025)
        collider = tuple(game_position(world @ Vector(corner)) for corner in corners) if building.solid else ()
        placements.append(BuildingPlacement(guide.name, building, pivot, game_position(position),
                                            tuple(map(degrees, angles)), (scale.x, scale.z, scale.y), collider))
    return placements


def write_named_source(game, building, target):
    data = (game / "data").resolve()
    path = building.source_path(game)
    root = ET.parse(path).getroot()
    scene = root.find("Scene")
    model = next((node for node in scene.iter() if node.get("name") == building.node), None)
    if model is None:
        raise ValueError(f"Missing stock building {building.node!r} in {path}")
    for name in ("translation", "rotation", "scale"):
        model.attrib.pop(name, None)
    scene.clear()
    scene.append(model)
    for name in ("Animation", "UserAttributes"):
        section = root.find(name)
        if section is not None:
            root.remove(section)

    material_ids = {mid for shape in model.iter("Shape")
                    for mid in shape.get("materialIds", "").replace(",", " ").split()}
    file_ids = {ref.get("referenceId") for ref in model.iter("ReferenceNode")}
    materials = root.find("Materials")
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
        name = entry.attrib["filename"].replace("\\", "/")
        dependency = data / name[6:] if name.startswith("$data/") else (path.parent / name).resolve()
        if dependency.suffix.lower() == ".png" and not dependency.is_file():
            dependency = dependency.with_suffix(".dds")
        dependency = dependency.resolve(strict=True)
        entry.set("filename", "$data/" + dependency.relative_to(data).as_posix())
    shapes = root.find("Shapes")
    payload = path.parent / shapes.attrib["externalShapesFile"]
    shutil.copyfile(payload, target.parent / payload.name)
    shapes.set("externalShapesFile", payload.name)
    ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)


def add_building_references(root, placements):
    files = root.find("Files")
    scene = root.find("Scene")
    if files is None or scene is None or len(scene) != 1 or scene[0].tag != "TransformGroup":
        raise ValueError("The track I3D needs its single track surface root to attach stock buildings.")
    file_ids = {entry.attrib["filename"].casefold(): entry.attrib["fileId"] for entry in files.findall("File")}
    file_id = 1 + max((int(value) for value in file_ids.values()), default=0)
    first = int(next_node_id(scene))
    group = ET.SubElement(scene[0], "TransformGroup", name="stock_buildings", nodeId=str(first))
    for index, placement in enumerate(placements):
        path = placement.asset.reference
        key = path.casefold()
        if key not in file_ids:
            file_ids[key] = str(file_id)
            ET.SubElement(files, "File", filename=path, fileId=str(file_id))
            file_id += 1
        node_id = first + index * 2 + 1
        instance = ET.SubElement(group, "TransformGroup", name=placement.name, nodeId=str(node_id),
                                 translation=i3d_vector(placement.translation), rotation=i3d_vector(placement.rotation),
                                 scale=i3d_vector(placement.scale))
        ET.SubElement(instance, "ReferenceNode", name=placement.asset.key, nodeId=str(node_id + 1),
                      referenceId=file_ids[key], translation=i3d_vector(-value for value in placement.pivot))


def validate_building_references(root, placements):
    files = {entry.get("fileId"): entry.get("filename").casefold() for entry in root.findall("Files/File")}
    group = root.find("Scene/TransformGroup/TransformGroup[@name='stock_buildings']")
    expected = {placement.name: placement.asset.reference.casefold() for placement in placements}
    if group is None or len(group) != len(expected):
        raise ValueError("The converted track I3D lost stock building placements.")
    for instance in group:
        refs = instance.findall("ReferenceNode")
        name = instance.get("name")
        if len(refs) != 1 or name not in expected or expected.pop(name) != files.get(refs[0].get("referenceId")):
            raise ValueError(f"The converted track I3D lost the stock building reference for {name!r}.")


def building_collision_scene(name, placements):
    return static_collision_scene(name, ((f"{item.name}_csm", COLLISION_MATERIAL, GUIDE_COLOR,
                                         item.collider, BOX_FACES) for item in placements))


def validate_building_collision(root, placements):
    validate_static_collision(root, {f"{item.name}_csm": COLLISION_MATERIAL for item in placements})
