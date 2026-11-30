"""Generate PMR grass placement and height meshes from Blender terrain weights."""

from pathlib import Path
import re
import xml.etree.ElementTree as ET

from export_pmr_terrain import MANAGED_LAYOUT, find_scene_collection, write_xml, xml_root
from pmr_i3d import i3d_vector, next_node_id, static_collision_scene
from pmr_track_materials import SHADER, TEXTURE_SLOTS, asset_surface


DENSITY_GROUP = "Grass Density"
EXCLUSION_COLLECTION = "grass_exclusion"
SOURCE_NAME = "PMRTrackTools_Grass_"
PLACEMENT = "terrain/pmr_grass_placement.i3d"
GROUND = "terrain/pmr_grass_height.i3d"
MESH_DATA = ".pmr-grass-mesh.npz"
VARIATIONS = tuple(f"$data/foliage/grass_variations/grass_variation_{i:02d}_2m.i3d" for i in range(1, 5))
GRASS_TEXTURES = tuple(f"$data/tracks/TERRAIN/T_ter_tiling_grass_01_{suffix}.dds" for suffix in ("a", "orh", "n"))
EXCLUDED_SURFACES = {"asphalt", "concrete", "pit concrete", "gravel", "kerb", "paved runoff"}


def excludes_grass(material):
    if material is None:
        return False
    name = re.sub(r"\.\d+$", "", material.name).casefold().removeprefix("pmr ")
    surface = asset_surface(material.get("customShader"), material.get("customShaderVariation"),
                            [material.get(f"customTexture_{slot}") for slot in TEXTURE_SLOTS])
    return name in EXCLUDED_SURFACES or name.startswith("kerb ") or (
        surface is not None and surface.casefold() in EXCLUDED_SURFACES)


def terrain_grass_weights(obj, mesh):
    import numpy as np

    group = obj.vertex_groups.get(DENSITY_GROUP)
    if group is None:
        return None
    return np.fromiter((next((item.weight for item in vertex.groups if item.group == group.index), 0.0)
                        for vertex in mesh.vertices), dtype=np.float32, count=len(mesh.vertices))


def blocker_tree(bpy, depsgraph, road, road_faces):
    import numpy as np
    from mathutils.bvhtree import BVHTree

    vertices = [road]
    triangles = [road_faces]
    offset = len(road)
    for name in ("kerbs", EXCLUSION_COLLECTION):
        collection = find_scene_collection(bpy.context.scene, name)
        if collection is None:
            continue
        for obj in collection.all_objects:
            if obj.type not in {"MESH", "CURVE"} or (name == "kerbs" and not obj.visible_get()):
                continue
            source = obj.evaluated_get(depsgraph)
            mesh = source.to_mesh()
            try:
                if not mesh.polygons:
                    continue
                mesh.calc_loop_triangles()
                vertices.append(np.asarray([source.matrix_world @ v.co for v in mesh.vertices]))
                triangles.append(np.asarray([tuple(t.vertices) for t in mesh.loop_triangles]) + offset)
                offset += len(mesh.vertices)
            finally:
                source.to_mesh_clear()
    points = np.concatenate(vertices)
    points[:, 2] = 0
    faces = np.concatenate(triangles)
    a, b, c = points[faces, :2].transpose(1, 0, 2)
    edges = b - a, c - a
    faces = faces[abs(edges[0][:, 0] * edges[1][:, 1] - edges[0][:, 1] * edges[1][:, 0]) > 1e-8]
    return BVHTree.FromPolygons(points.tolist(), faces.tolist(), all_triangles=True)


def trim_grass(triangles, blockers):
    """Remove terrain under blockers, subdividing the grass footprint near their edges."""
    from mathutils import Vector

    # Project to the same horizontal plane as the blockers. The distance from
    # the triangle centre bounds every point of the triangle, including its edges.
    clearance = 0.07
    resolution = 0.20
    for triangle in triangles:
        pending = [tuple(Vector(point) for point in triangle)]
        while pending:
            a, b, c = pending.pop()
            center = (a + b + c) / 3
            x, y = center[:2]
            radius = max(((p.x - x) ** 2 + (p.y - y) ** 2) ** 0.5 for p in (a, b, c))
            if blockers.find_nearest((x, y, 0), radius + clearance)[0] is None:
                yield tuple(tuple(p) for p in (a, b, c))
            elif radius > resolution:
                hits = {blockers.find_nearest((p.x, p.y, 0), clearance)[2] for p in (a, b, c)}
                if len(hits) != 1 or None in hits:
                    ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
                    pending.extend(((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)))


def write_grass_assets(track_dir, land, faces, weights, blockers):
    import numpy as np

    points = np.column_stack((land, weights))
    planted = np.asarray(list(trim_grass(points[faces], blockers)), dtype=np.float32)
    if not planted.size:
        return False
    # Match I3D's byte vertex-colour precision in both the provider and fallback bake.
    planted[:, :, 3] = np.rint(planted[:, :, 3] * 255) / 255
    planted = planted[planted[:, :, 3].any(axis=1)]
    a, b, c = planted[:, :, :2].transpose(1, 0, 2)
    edges = b - a, c - a
    area = edges[0][:, 0] * edges[1][:, 1] - edges[0][:, 1] * edges[1][:, 0]
    planted[area < 0] = planted[area < 0][:, [0, 2, 1]]
    planted = planted[abs(area) > 1e-8]
    if not planted.size:
        return False

    root = ET.Element("i3D", name=Path(PLACEMENT).stem, version="1.6")
    files = ET.SubElement(root, "Files")
    for i, name in enumerate((SHADER, *GRASS_TEXTURES), 1):
        ET.SubElement(files, "File", fileId=str(i), filename=name)
    material = ET.SubElement(ET.SubElement(root, "Materials"), "Material", name="pmr_grass_placement",
                             materialId="1", customShaderId="1", customShaderVariation="basic")
    for i, slot in enumerate(TEXTURE_SLOTS, 2):
        ET.SubElement(material, "Custommap", name=slot, fileId=str(i))
    for name, value in (("base_switch_to_world_uv", "1"), ("base_tiling", "1 1 1 5"),
                        ("base_albedo_tint_intensity", "0"), ("broad_switch_on_broad_albedo", "0"),
                        ("macro_switch_on_macro_albedo", "0"), ("base_ao_det_multiply_into_albedo", "0")):
        ET.SubElement(material, "CustomParameter", name=f"layer1_{name}", value=value)
    shapes = ET.SubElement(root, "Shapes")
    scene = ET.SubElement(ET.SubElement(root, "Scene"), "TransformGroup",
                          name=Path(PLACEMENT).stem, nodeId="1")
    height_meshes = []
    tiles = np.floor(planted[:, :, :2].mean(axis=1) / 128).astype(int)
    for shape_id, tile in enumerate(np.unique(tiles, axis=0), 1):
        name = f"grass_{tile[0]}_{tile[1]}"
        triangles = planted[(tiles == tile).all(axis=1)]
        verts, inverse = np.unique(triangles.reshape(-1, 4), axis=0, return_inverse=True)
        indices = inverse.reshape(-1, 3)
        positions = verts[:, [0, 2, 1]].copy()
        positions[:, 2] *= -1
        middle = (positions.min(axis=0) + positions.max(axis=0)) / 2
        normals = np.zeros_like(positions)
        corners = positions[indices]
        face_normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        for corner in indices.T:
            np.add.at(normals, corner, face_normals)
        length = np.linalg.norm(normals, axis=1)
        normals[length == 0] = (0, 1, 0)
        normals[length != 0] /= length[length != 0, None]
        shape = ET.SubElement(shapes, "IndexedTriangleSet", name=name, shapeId=str(shape_id),
                              bvCenter=i3d_vector(middle),
                              bvRadius=f"{np.linalg.norm(positions - middle, axis=1).max():.8g}")
        geometry = ET.SubElement(shape, "Vertices", count=str(len(verts)), normal="true",
                                 uv0="true", uv1="true", uv2="true", color="true")
        # The placement shader tiles in world space. Keep the mesh UVs local
        # so the converter can pack them even far from the scene origin.
        planar = positions[:, [0, 2]]
        uv_coords = (planar - planar.min(axis=0)) / np.ptp(planar, axis=0)
        for point, normal, weight, coords in zip(positions, normals, verts[:, 3], uv_coords):
            uv = i3d_vector(coords)
            ET.SubElement(geometry, "v", p=i3d_vector(point), n=i3d_vector(normal),
                          t0=uv, t1=uv, t2=uv, c=f"0 0 {weight:.8g} 1")
        faces_node = ET.SubElement(shape, "Triangles", count=str(len(indices)))
        for face in indices:
            ET.SubElement(faces_node, "t", vi=" ".join(map(str, face)))
        subsets = ET.SubElement(shape, "Subsets", count="1")
        ET.SubElement(subsets, "Subset", firstVertex="0", numVertices=str(len(verts)), firstIndex="0",
                      numIndices=str(indices.size))
        ET.SubElement(scene, "Shape", name=name, shapeId=str(shape_id), nodeId=str(shape_id + 1), materialIds="1",
                      grassMetaDataProvider="true", castsShadows="false", receiveShadows="false",
                      renderedInEnvmap="false")
        height_meshes.append((name, "grass_csm", (0, .24, .03, 1), positions, indices))

    height = static_collision_scene(Path(GROUND).stem, height_meshes)
    height.find("Scene/TransformGroup").attrib.pop("visibility")
    for shape in height.findall("Scene/TransformGroup/Shape"):
        shape.set("collisionFilterGroup", "0x1")
    (track_dir / PLACEMENT).parent.mkdir(parents=True, exist_ok=True)
    write_xml(root, track_dir / PLACEMENT)
    write_xml(height, track_dir / GROUND)
    # Store horizontal triangles and weights so the atlas can be recovered when
    # GIANTS Editor emits a placeholder density texture.
    planted[:, :, 1] *= -1
    np.savez_compressed(track_dir / MESH_DATA, triangles=planted[:, :, [0, 1, 3]])
    print(f"Generated {len(shapes)} grass placement tiles ({len(planted):,} triangles).", flush=True)
    return True


def add_grass_source(master):
    root = xml_root(master)
    files = root.find("Files")
    file_ids = {node.get("filename"): node.get("fileId") for node in files}
    file_id = 1 + max((int(value) for value in file_ids.values()), default=0)
    node_id = int(next_node_id(root.find("Scene")))
    source = ET.SubElement(root.find(MANAGED_LAYOUT), "PPGrassSource", name="PPGrass_Inner",
                           ppGrassName=SOURCE_NAME, heightTileSize="6", heightTileDimension="64",
                           grassDensityTileSize="3", grassDensityTileDimension="64",
                           grassDistributionTileSize="2", grassDistributionTileDimension="32",
                           grassAlbedoTileSize="3", grassAlbedoTileDimension="32")
    for path in (*VARIATIONS, PLACEMENT, GROUND):
        if path not in file_ids:
            file_ids[path] = str(file_id)
            ET.SubElement(files, "File", fileId=str(file_id), filename=path)
            file_id += 1
        ET.SubElement(source, "ReferenceNode", name=Path(path).stem, visibility="false",
                      referenceId=file_ids[path], nodeId=str(node_id))
        node_id += 1
    write_xml(root, master)


def grass_source(root):
    return root.find(f"{MANAGED_LAYOUT}/PPGrassSource[@ppGrassName='{SOURCE_NAME}']")


def strip_grass_sources(root, *, baked):
    source = grass_source(root)
    files = root.find("Files")
    paths = {entry.get("fileId"): entry.get("filename") for entry in files}
    used = set()
    for reference in list(source):
        ref_id = reference.get("referenceId")
        if not baked or paths.get(ref_id) in (PLACEMENT, GROUND):
            source.remove(reference)
            used.add(ref_id)
    if not baked:
        root.find(MANAGED_LAYOUT).remove(source)
    used.difference_update(ref.get("referenceId") for ref in root.iter("ReferenceNode"))
    for entry in list(files):
        if entry.get("fileId") in used:
            files.remove(entry)
