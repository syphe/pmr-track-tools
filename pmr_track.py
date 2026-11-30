"""Run PMR authoring and build commands for a track project."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from export_pmr_gameplay import BLENDER
from export_pmr_terrain import DEFAULT_GAME, definition_path, xml_root


COMMANDS = (
    "export-terrain",
    "export-track",
    "setup-blender",
    "refresh-splines",
    "build",
    "package-grass",
    "install",
)


def default_mods():
    documents = Path.home() / "Documents"
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                documents = Path(os.path.expandvars(winreg.QueryValueEx(key, "Personal")[0]))
        except OSError:
            pass
    return documents / "My Games" / "ProjectMotorRacing" / "mods"


def install_package(project, definition, archive, mods):
    if not archive.is_file():
        raise FileNotFoundError(f"{archive} is missing. Run build first.")
    target = mods / archive.name
    if target.resolve() == archive.resolve():
        raise ValueError("Choose a mods directory outside the build directory.")
    path = definition.relative_to(project).as_posix()
    track_id = xml_root(definition).find("parameters/parameter[@name='ID']")
    if track_id is None or not track_id.get("value"):
        raise ValueError(f"The track definition needs an ID: {definition}")
    mods.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=mods, prefix=f".{target.stem}-", suffix=".tmp", delete=False) as file:
        pending = Path(file.name)
    try:
        shutil.copyfile(archive, pending)
        with zipfile.ZipFile(pending) as package:
            manifest = ET.fromstring(package.read("modDesc.xml"))
            entries = manifest.findall("tracks/tdef")
            if (manifest.get("titleId") != "pmr1" or len(entries) != 1
                    or entries[0].get("path", "").replace("\\", "/") != path):
                raise ValueError("The build ZIP does not match this project's manifest. Run build again.")
            packaged_track = ET.fromstring(package.read(path))
            packaged_id = packaged_track.find("parameters/parameter[@name='ID']")
            if packaged_id is None or packaged_id.get("value") != track_id.get("value"):
                raise ValueError("The build ZIP has a different track ID. Run build again.")
            damaged = package.testzip()
            if damaged:
                raise ValueError(f"The build ZIP contains a damaged file: {damaged}")
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)
    print(f"Installed {target}")


def run_command(command, project):
    config_path = project / "track.toml"
    with config_path.open("rb") as file:
        config = tomllib.load(file)
    tools = config.get("tools", {})
    if not isinstance(tools, dict):
        raise ValueError("Use a [tools] table in track.toml.")

    def path_value(values, key, default=None):
        value = values.get(key)
        if value is None:
            return default
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Set {key} to a file or folder path in track.toml.")
        return (project / Path(os.path.expandvars(value)).expanduser()).resolve()

    definition = definition_path(project)
    if not definition.is_file():
        raise FileNotFoundError(definition)
    if not re.fullmatch(r"[a-zA-Z0-9_]+", definition.stem):
        raise ValueError("The track definition filename must use letters, digits, and underscores.")
    archive = project / "build" / f"PMR1_{definition.stem}.zip"
    if command == "install":
        install_package(project, definition, archive, path_value(tools, "mods") or default_mods())
        return

    if command == "package-grass":
        python = path_value(tools, "build_python", Path(sys.executable))
        game = path_value(tools, "game", DEFAULT_GAME)
        subprocess.run([str(python), "-B", str(ROOT / "export_pmr_gameplay.py"), "--package-grass",
                        "--game", str(game), "--output", str(archive)], check=True)
        return

    blend = path_value(config, "blend")
    if blend is None or blend.suffix.lower() != ".blend" or not blend.is_file():
        raise ValueError(f"Set blend in {config_path} to your saved Blender file. Current value: {blend}")
    blender = path_value(tools, "blender", BLENDER)
    if command in {"setup-blender", "refresh-splines"}:
        flags = ["--setup-only"] if command == "setup-blender" else ["--refresh", "--seed-missing"]
        if command == "setup-blender":
            lidar = config.get("setup_lidar", False)
            if not isinstance(lidar, bool):
                raise ValueError("Set setup_lidar to true or false in track.toml.")
            if "setup_lidar" in config:
                flags.append("--setup-lidar" if lidar else "--setup-shrinkwrap")
        else:
            for key in ("guides_from", "survey", "pit_cache"):
                path = path_value(config, key)
                if path is not None:
                    flags.extend(("--" + key.replace("_", "-"), str(path)))
            if "pit_width" in config:
                width = config["pit_width"]
                if type(width) not in (int, float):
                    raise ValueError("Set pit_width to a width in metres in track.toml.")
                flags.extend(("--pit-width", str(width)))
        subprocess.run([str(blender), "--background", "--factory-startup", "--disable-autoexec", str(blend),
                        "--python-exit-code", "1", "--python", str(ROOT / "pmr_blender.py"), "--", *flags],
                       check=True)
        return

    appdata = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    exporter = path_value(tools, "exporter", appdata / "Blender Foundation/Blender/4.5/scripts/addons/io_export_i3d")
    game = path_value(tools, "game", DEFAULT_GAME)
    args = ["--blend", str(blend), "--mod", str(project), "--blender", str(blender),
            "--game", str(game), "--exporter", str(exporter), "--replace"]
    if command == "build":
        python = path_value(tools, "build_python", Path(sys.executable))
        subprocess.run([str(python), "-B", str(ROOT / "export_pmr_gameplay.py"), *args,
                        "--project-root", "--output", str(archive)], check=True)
    else:
        from export_pmr_terrain import main as export_surface

        if command == "export-track":
            args.append("--track")
        export_surface(args)


def main():
    parser = argparse.ArgumentParser(description=__doc__, usage="%(prog)s [action] [track folder]")
    parser.add_argument("action_or_folder", nargs="?", help="Action or track folder to open in the menu")
    parser.add_argument("folder", nargs="?", type=Path, help="Track folder (default: current directory)")
    args = parser.parse_args()
    command = args.action_or_folder
    project = args.folder or Path.cwd()
    if command not in COMMANDS:
        if args.folder or not sys.stdin.isatty():
            parser.error("Choose an action: " + ", ".join(COMMANDS))
        project = Path(command) if command else project
        print(f"Track project: {project.resolve()}")
        for number, action in enumerate(COMMANDS, 1):
            print(f"  {number}. {action}")
        try:
            choice = input("Action (number, or Enter to exit): ").strip()
        except EOFError:
            return
        if not choice:
            return
        if choice not in {str(i) for i in range(1, len(COMMANDS) + 1)}:
            parser.error("Choose a number from the menu.")
        command = COMMANDS[int(choice) - 1]
    try:
        run_command(command, project.resolve())
    except subprocess.CalledProcessError as error:
        parser.exit(error.returncode or 1, f"{command} failed. See the output above.\n")
    except (OSError, ValueError, KeyError, AttributeError, ET.ParseError, zipfile.BadZipFile) as error:
        parser.exit(1, f"{command} failed. {error}\n")


if __name__ == "__main__":
    main()
