"""Shared I3D scene helpers for the PMR track tools."""

from math import dist
import xml.etree.ElementTree as ET


SUN_SHADOW_DEFAULTS = {
    "castShadowMap": "true",
    "depthMapBias": "0.0012",
    "depthMapSlopeScaleBias": "2",
    "depthMapSlopeClamp": "0.0005",
    "depthMapResolution": "1024",
    "shadowFarDistance": "1000",
    "shadowExtrusionDistance": "200",
    "numShadowMapSplits": "5",
    "shadowMapSplitDistancesParameter": "0.96",
}
STATIC_COLLISION_FLAGS = {"static": "true", "collisionFilterGroup": "0x2", "collisionFilterMask": "0x1c"}


def i3d_vector(values):
    return " ".join(f"{value:.9g}" for value in values)


def static_collision_scene(name, meshes):
    """Write world-space collision meshes and their PMR contact materials."""
    root = ET.Element("i3D", name=name, version="1.6")
    materials = ET.SubElement(root, "Materials")
    shapes = ET.SubElement(root, "Shapes")
    group = ET.SubElement(ET.SubElement(root, "Scene"), "TransformGroup", name=name, nodeId="1",
                          visibility="false")
    material_ids = {}
    for mesh_name, material, color, vertices, faces in meshes:
        if material not in material_ids:
            material_id = str(len(materials) + 1)
            material_ids[material] = material_id
            ET.SubElement(materials, "Material", name=material, materialId=material_id,
                          diffuseColor=" ".join(map(str, color)), doubleSided="true")
        shape_id = str(len(shapes) + 1)
        center = tuple((min(axis) + max(axis)) / 2 for axis in zip(*vertices))
        shape = ET.SubElement(shapes, "IndexedTriangleSet", name=mesh_name, shapeId=shape_id,
                              bvCenter=i3d_vector(center),
                              bvRadius=f"{max(dist(vertex, center) for vertex in vertices):.9g}")
        points = ET.SubElement(shape, "Vertices", count=str(len(vertices)))
        for vertex in vertices:
            ET.SubElement(points, "v", p=i3d_vector(vertex))
        triangles = ET.SubElement(shape, "Triangles", count=str(len(faces)))
        for face in faces:
            ET.SubElement(triangles, "t", vi=" ".join(map(str, face)))
        subsets = ET.SubElement(shape, "Subsets", count="1")
        ET.SubElement(subsets, "Subset", firstVertex="0", numVertices=str(len(vertices)),
                      firstIndex="0", numIndices=str(3 * len(faces)))
        ET.SubElement(group, "Shape", name=mesh_name, shapeId=shape_id, nodeId=str(int(shape_id) + 1),
                      materialIds=material_ids[material], castsShadows="false", receiveShadows="false",
                      renderedInEnvmap="false", **STATIC_COLLISION_FLAGS)
    return root


def validate_static_collision(root, expected):
    materials = {item.get("materialId"): item.get("name") for item in root.findall("Materials/Material")}
    shapes = root.findall("Scene/TransformGroup/Shape")
    if (len(shapes) != len(expected) or len({shape.get("shapeId") for shape in shapes}) != len(expected)
            or {shape.get("name"): materials.get(shape.get("materialIds")) for shape in shapes} != expected
            or any(shape.get(key) != value for shape in shapes for key, value in STATIC_COLLISION_FLAGS.items())):
        raise ValueError(f"The converted {root.get('name')} I3D lost collision shapes, materials or physics settings.")


def next_node_id(scene):
    return str(1 + max((int(node.attrib["nodeId"]) for node in scene.iter()
                       if "nodeId" in node.attrib), default=0))


def find_directional_light(root):
    """Find an active directional light, ignoring hidden subtrees."""
    pending = [root]
    while pending:
        node = pending.pop()
        if node.get("visibility", "true").lower() in {"false", "0"}:
            continue
        if (node.tag == "Light" and node.get("type") == "directional"
                and node.get("emitDiffuse", "true").lower() not in {"false", "0"}
                and float(node.get("intensity", "1")) > 0):
            return node
        pending.extend(node)


def ensure_directional_light(scene, layout):
    """Configure the visible directional light as the PMR sun, or create one."""
    sun = find_directional_light(scene)
    if sun is None:
        # Match the rotation, color and intensity of the PMR1 Test Track sun.
        sun = ET.SubElement(layout, "Light", name="sun", nodeId=next_node_id(scene),
                            type="directional", rotation="-40 0 -30", color="1 1 1",
                            intensity="100000", emitDiffuse="true", emitSpecular="true")

    # PMR's atmosphere uses the directional light with Light Scattering enabled.
    sun.set("scattering", "true")
    for name, value in SUN_SHADOW_DEFAULTS.items():
        sun.attrib.setdefault(name, value)
