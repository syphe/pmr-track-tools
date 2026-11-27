"""Shared I3D scene helpers for the PMR track tools."""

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
