"""Create an empty, editable PMR track mod from the PMR1 Test Track layout."""

import argparse
import json
from pathlib import Path
import re
import unicodedata
import xml.etree.ElementTree as ET

from pmr_i3d import ensure_directional_light
from pmr_staging import staging_directory


DEFAULT_TEMPLATE = Path(__file__).resolve().with_name("PMR1_Test_track")
LAYOUT_ID = "layout_a"
LAYOUT_NODE = "default"
TRACK_DEFAULTS = (
    "maxOvertime", "pitSpeedLimit", "TrackClientVersion", "TrackTextureScale",
    "TrackAdhesionScale", "TrackAbrasionScale", "clipDistanceThresholdsShape",
    "clipDistanceThresholdsLights", "cellSizeShape", "cellSizeLight", "cellSizeAudio",
)
ASSET_FOLDERS = (
    "assets/barriers", "assets/buildings", "assets/poleprops", "assets/props",
    "audio", "characters/crowd", "characters/marshal", "csm", "data/minimaps",
    "dressing", "foliage", "lighting", "terrain/textures", "vfx",
)
XSI = "http://www.w3.org/2001/XMLSchema-instance"


def read_template(template):
    manifest = ET.parse(template / "modDesc.xml").getroot()
    entries = manifest.findall("tracks/tdef")
    if manifest.get("titleId") != "pmr1" or len(entries) != 1:
        raise ValueError("The template must be a PMR1 mod with one track definition.")

    def load(base, relative_path):
        path = (base / relative_path.replace("\\", "/")).resolve()
        if not path.is_relative_to(template):
            raise ValueError(f"Template reference points outside the mod folder: {relative_path}")
        return path, ET.parse(path).getroot()

    definition_path, definition = load(template, entries[0].attrib["path"])
    layout_path = f"layouts/{definition_path.stem}_1.xml"
    _, layout = load(definition_path.parent, layout_path)
    scene_path = definition.find("parameters/parameter[@name='TrackFile']").attrib["value"]
    _, scene = load(definition_path.parent, scene_path)
    return manifest, definition, layout, scene


def parameter(parent, name, kind, value):
    ET.SubElement(parent, "parameter", name=name, type=kind, value=str(value))


def build_manifest(source, track_id, name, author):
    root = ET.Element("modDesc", descVersion=source.attrib["descVersion"], titleId="pmr1")
    ET.SubElement(root, "author").text = author
    ET.SubElement(root, "version").text = "0.1.0.0"
    ET.SubElement(ET.SubElement(root, "title"), "en").text = name
    ET.SubElement(root, "type").text = "Track"
    ET.SubElement(ET.SubElement(root, "tracks"), "tdef", path=f"{track_id}/data/{track_id}.tdef")
    ET.SubElement(ET.SubElement(root, "description"), "en").text = f"Track scaffold for {name}."
    ET.SubElement(root, "multiplayer", supported="false")
    return root


def build_definition(source, track_id, name):
    root = ET.Element("table", name=track_id, type=source.attrib["type"])
    params = ET.SubElement(root, "parameters")
    parameter(params, "Name", "string", name)
    parameter(params, "ID", "string", f"ID_{track_id}")
    parameter(params, "TrackFile", "string", f"../{track_id}.i3d")
    parameter(params, "Active", "boolean", "false")
    ET.SubElement(params, "table", name="pitting", type="table")
    for entry in source.findall("parameters/parameter"):
        if entry.get("name") in TRACK_DEFAULTS:
            parameter(params, entry.attrib["name"], entry.attrib["type"], entry.attrib["value"])
    return root


def build_layout(source, author):
    root = ET.Element("table", type=source.attrib["type"])
    params = ET.SubElement(root, "parameters")
    parameter(params, "ID", "string", LAYOUT_ID)
    parameter(params, "Name", "string", "Main Layout")
    parameter(params, "LayoutNodeName", "string", LAYOUT_NODE)
    parameter(params, "Author", "string", author)
    for name in ("Length", "Turns", "GridSize", "numLoadingPosters"):
        parameter(params, name, "number", 0)
    return root


def build_scene(source, source_layout, track_id):
    schema_location = f"{{{XSI}}}noNamespaceSchemaLocation"
    ET.register_namespace("xsi", XSI)
    root = ET.Element("i3D", name=f"{track_id}.i3d", version=source.attrib["version"])
    root.set(schema_location, source.attrib[schema_location])
    for section in ("Files", "Materials", "Shapes"):
        ET.SubElement(root, section)
    scene = ET.SubElement(root, "Scene")
    node_id = 0

    def group(parent, name, **attributes):
        nonlocal node_id
        node_id += 1
        return ET.SubElement(parent, "TransformGroup", name=name, nodeId=str(node_id), **attributes)

    # Fold the sample's shared and first-layout containers into one default layout.
    for branch in ("track_root", "game_data"):
        visibility = {"visibility": "false"} if branch == "game_data" else {}
        layouts = group(group(scene, branch, **visibility), "layouts")
        target_layout = group(layouts, LAYOUT_NODE)
        containers = {}
        for name in dict.fromkeys(("default", source_layout)):
            path = (f"Scene/TransformGroup[@name='{branch}']/TransformGroup[@name='layouts']"
                    f"/TransformGroup[@name='{name}']")
            source_group = source.find(path)
            if source_group is None:
                raise ValueError(f"Template scene is missing {branch}/layouts/{name}.")
            for container in source_group.findall("TransformGroup"):
                containers[container.attrib["name"]] = None
        for name in containers:
            group(target_layout, name)
        if branch == "track_root":
            track_layout = target_layout
    ensure_directional_light(scene, track_layout)
    return root


def scaffold(template, output_dir, track_id, name, author, blend=None):
    template = template.resolve()
    target = output_dir.resolve()
    if target.is_relative_to(template):
        raise ValueError("Choose an output directory outside the template mod.")
    if target.exists() and not target.is_dir():
        raise NotADirectoryError(target)
    if blend is not None:
        source = blend.resolve(strict=True)
        if source.suffix.lower() != ".blend" or not source.is_file():
            raise ValueError(f"Pass the saved Blender scene from LidarToolbox: {source}")
        blend_path = source.relative_to(target) if source.is_relative_to(target) else source
    else:
        blend_path = Path(f"{track_id}.blend")
    entries = ("modDesc.xml", "track.toml", track_id)
    for entry in entries:
        path = target / entry
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Track project already contains {path.name}: {target}")

    manifest, definition, layout, scene = read_template(template)
    source_layout = layout.find("parameters/parameter[@name='LayoutNodeName']").attrib["value"]
    files = {
        "modDesc.xml": build_manifest(manifest, track_id, name, author),
        f"{track_id}/data/{track_id}.tdef": build_definition(definition, track_id, name),
        f"{track_id}/data/layouts/{track_id}_1.xml": build_layout(layout, author),
        f"{track_id}/{track_id}.i3d": build_scene(scene, source_layout, track_id),
    }

    target.parent.mkdir(parents=True, exist_ok=True)
    parent = target if target.exists() else target.parent
    with staging_directory(parent, ".pmr-scaffold-") as directory:
        mod = directory / target.name
        track = mod / track_id
        for folder in (*ASSET_FOLDERS, f"ai/{LAYOUT_ID}"):
            (track / folder).mkdir(parents=True, exist_ok=True)
        for season in ("spring", "summer", "autumn", "winter"):
            (track / "environment" / "weatherconditions" / track_id / season).mkdir(parents=True)
        for relative_path, root in files.items():
            path = mod / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            ET.indent(root, space="  ")
            ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
        (mod / "track.toml").write_text(f'blend = {json.dumps(blend_path.as_posix())}\n', encoding="utf-8")
        if not target.exists():
            mod.rename(target)
        else:
            published = []
            try:
                for entry in entries:
                    (mod / entry).rename(target / entry)
                    published.append(entry)
            except OSError:
                for entry in reversed(published):
                    (target / entry).rename(mod / entry)
                raise
    return target


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="The track is inactive. Add the Blender mesh and gameplay data before testing in PMR.",
    )
    parser.add_argument("--name", required=True, help="Display name for the new track")
    parser.add_argument("--output-dir", required=True, type=Path, help="Track project folder")
    parser.add_argument("--track-id", help="Folder and file ID, derived from the display name by default")
    parser.add_argument("--author", default="", help="Author to record in the new mod")
    parser.add_argument("--blend", type=Path, help="Saved Blender scene to use as the track input")
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE,
                        help="Extracted PMR test mod folder containing modDesc.xml (default: beside this script)")
    args = parser.parse_args()

    name = args.name.strip()
    if not name:
        parser.error("--name must contain a display name.")
    track_id = args.track_id
    if track_id is None:
        ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
        track_id = re.sub(r"[^a-z0-9]+", "_", ascii_name.lower()).strip("_")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_]*", track_id):
        parser.error("Use --track-id with lowercase letters, digits and underscores, starting with a letter or digit.")
    if re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", track_id):
        parser.error("Choose a --track-id that Windows allows as a folder name.")

    try:
        target = scaffold(args.template, args.output_dir, track_id, name, args.author.strip(), args.blend)
    except (OSError, ValueError, ET.ParseError, KeyError, AttributeError) as error:
        parser.error(f"Could not create the track scaffold: {error}")
    print(f"Created {target}")
    print(f"Scene: {target / track_id / (track_id + '.i3d')}")


if __name__ == "__main__":
    main()
