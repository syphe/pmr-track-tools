"""Shared I3D scene helpers for the PMR track tools."""

import xml.etree.ElementTree as ET


def next_node_id(scene):
    return str(1 + max((int(node.attrib["nodeId"]) for node in scene.iter()
                       if "nodeId" in node.attrib), default=0))


def ensure_directional_light(scene, layout):
    """Add a sun to the track layout if the scene has no visible directional light."""
    pending = [scene]
    while pending:
        node = pending.pop()
        if node.get("visibility", "true").lower() in {"false", "0"}:
            continue
        if (node.tag == "Light" and node.get("type") == "directional"
                and node.get("emitDiffuse", "true").lower() not in {"false", "0"}
                and float(node.get("intensity", "1")) > 0):
            return
        pending.extend(node)

    # Match the rotation, color and intensity of the PMR1 Test Track sun.
    ET.SubElement(layout, "Light", name="sun", nodeId=next_node_id(scene),
                  type="directional", rotation="-40 0 -30", color="1 1 1",
                  intensity="100000", emitDiffuse="true", emitSpecular="true")
