"""Prepare the unpacked track for the PMR version of GIANTS Editor."""

import os
from pathlib import Path
import re
import shutil

from export_pmr_terrain import write_xml, xml_root
from pmr_grass import VARIATIONS
from pmr_staging import staging_directory
from pmr_track_materials import SHADER


EDITOR_SHADERS = ".pmr-editor-shaders"
TERRAIN_SHADER = Path(SHADER).name
MISSING_SAMPLER = b"samplerTrilinearWrap"
GRASS_SHADER = "$data/shaders/str4_ppGrassShader.xml"
EDITOR_REFERENCES = {Path(filename).name: filename for filename in (SHADER, *VARIATIONS)}


def prepare_editor_shaders(mod, game):
    version = game / "VERSION"
    if not version.is_file() or version.read_text(encoding="utf-8-sig").strip().split(".")[:2] != ["2", "4"]:
        return 0
    folder = mod / EDITOR_SHADERS
    terrain_shader = (game / SHADER[1:]).read_bytes()
    terrain_compat = MISSING_SAMPLER in terrain_shader
    variants = set()
    scenes = []
    for path in mod.rglob("*.i3d"):
        if path.is_relative_to(folder):
            continue
        root = xml_root(path)
        changed = False
        for entry in root.findall("Files/File"):
            filename = entry.get("filename")
            if filename in VARIATIONS:
                variants.add(filename)
            elif filename != SHADER or not terrain_compat:
                continue
            local = folder / Path(filename).name
            entry.set("filename", Path(os.path.relpath(local, path.parent)).as_posix())
            changed = True
        if changed:
            scenes.append((path, root))
    if not scenes:
        return 0
    folder.mkdir(exist_ok=True)
    with staging_directory(folder, ".shader-") as pending:
        if terrain_compat:
            # The other terrain maps already use the standard material sampler.
            (pending / TERRAIN_SHADER).write_bytes(terrain_shader.replace(MISSING_SAMPLER, b"standardMaterialSampler"))
        if variants:
            grass_compat = (game / GRASS_SHADER[1:]).read_bytes()
            grass_compat = grass_compat.replace(b"samplerFoliageMaterial", b"standardMaterialSampler")
            # Use the shader's default tint controls for editor runtimes that lack
            # these two shared parameter slots.
            grass_compat = re.sub(rb"\bcShared(?:6|9)\b", b"0.0f", grass_compat)
            (pending / Path(GRASS_SHADER).name).write_bytes(grass_compat)
            for filename in sorted(variants):
                variant = game / filename[1:]
                root = xml_root(variant)
                for entry in root.findall("Files/File"):
                    if entry.get("filename") == GRASS_SHADER:
                        entry.set("filename", Path(GRASS_SHADER).name)
                shapes = root.find("Shapes")
                shape_file = shapes.attrib["externalShapesFile"]
                shutil.copyfile(variant.parent / shape_file, pending / shape_file)
                write_xml(root, pending / variant.name)
        with staging_directory(pending, ".scenes-") as converted:
            for index, (_, root) in enumerate(scenes):
                write_xml(root, converted / f"{index}.i3d")
            for asset in pending.iterdir():
                if asset.is_file():
                    asset.replace(folder / asset.name)
            for index, (path, _) in enumerate(scenes):
                (converted / f"{index}.i3d").replace(path)
    return len(scenes)


def restore_stock_references(root, path, mod):
    editor_shaders = mod / EDITOR_SHADERS
    replaced = False
    for entry in root.findall("Files/File"):
        filename = entry.get("filename", "")
        if EDITOR_SHADERS not in filename:
            continue
        local = (path.parent / filename).resolve()
        if local.parent == editor_shaders and local.name in EDITOR_REFERENCES:
            entry.set("filename", EDITOR_REFERENCES[local.name])
            replaced = True
    return replaced
