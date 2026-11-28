# Project Motor Racing track tools

## Daily workflow

1. Generate and save the terrain `.blend` in LidarToolbox. This is the manual terrain preparation step.
2. Scaffold the project and point it at that saved scene using `--blend`.
3. Open the scene in Blender. Put the terrain mesh in `terrain`, create a closed Track Tools road in `track`, apply **Apply PMR Asphalt**, and save.
4. Run `setup-blender` and `refresh-splines`. On a new project, review the provisional GP timing markers and add the pit inputs below, then refresh again.
5. Export the terrain and road for review in GIANTS Editor as needed. Build the package and install it in PMR.

Run `python ..\pmr_track.py` from a track folder to open the command menu. From `C:\Modding\Tracks`, run `python .\pmr_track.py .\Ruapuna` to open the Ruapuna menu. You can also run an action directly, with the track folder as an optional argument.

```powershell
python .\pmr_track.py setup-blender .\Ruapuna
python .\pmr_track.py refresh-splines .\Ruapuna
python .\pmr_track.py build .\Ruapuna
python .\pmr_track.py install .\Ruapuna
```

| Action | What it does |
| --- | --- |
| `export-terrain` | Exports the `terrain` collection to the editable I3D for review in GIANTS Editor. |
| `export-track` | Bakes the `track` collection and exports the road to the same I3D. |
| `setup-blender` | Prepares the road and optional pit lane on the saved Blender scene. Ruapuna uses the LiDAR sampler and the Exact terrain cutout. |
| `refresh-splines` | Creates or updates the GP centreline and edges from the evaluated road. It aligns the timing markers and prepares grid and pit guides. |
| `build` | Exports both surfaces in staging, adds gameplay and collision, and writes a verified `build\PMR1_<track-id>.zip`. |
| `install` | Copies the built ZIP into the Project Motor Racing `mods` folder, replacing the previous ZIP of the same name. |

Run setup when preparing a scene, then refresh after changing the road. Both commands save the Blender file and create a backup. Reopen the file in Blender if it was already open. Use the two individual exports when you want to inspect the scene in GIANTS Editor. The build includes both exports.

Close PMR before running `install`. After relaunching, select the track title from `modDesc.xml` in **Single Player → Race Weekend**.

## Scaffold a track

From `C:\Modding\Tracks` run the scaffold once.

```powershell
python .\scaffold_pmr_track.py --name 'Example GP' --output-dir .\Example_GP `
  --blend .\Example_GP\Example_GP.blend
```

```text
Example_GP/
  modDesc.xml              PMR title, author, version, and track definition link
  track.toml               Blender scene and optional tool paths
  example_gp/
    example_gp.i3d         Editable master scene
    data/example_gp.tdef   PMR track settings
    data/layouts/          Layout settings
    environment/           Track climate files
```

`--track-id` overrides the ID derived from the name. `--template` selects an extracted PMR template mod. The scaffold can also add these files to an existing authoring folder when the paths are free.

The scaffold records the Blender path in `track.toml` and uses the scene at that location. Edit `blend` if you move the scene. Keep the package assets inside the folder that contains the master scene, and place any root mod icon at the path declared in `modDesc.xml`. The build stages these files and generates the minimap, layout thumbnail, and collision.

## Track configuration

Python 3.11 or newer reads `track.toml`. Relative paths in it start at the track folder, including when you run the command from elsewhere. Ruapuna already has a configuration.

```toml
blend = "Example_GP.blend"

[tools]
# game = "D:/SteamLibrary/steamapps/common/Project Motor Racing"
# blender = "C:/Program Files/Blender Foundation/Blender 4.5/blender.exe"
# exporter = "C:/path/to/io_export_i3d"
# build_python = "C:/path/to/python.exe"
# mods = "C:/path/to/ProjectMotorRacing/mods"
```

By default the scripts use Blender 4.5, its PMR GIANTS `io_export_i3d` add-on, the standard Steam game path, and the `My Games\ProjectMotorRacing\mods` folder under Documents. The build uses the current Python unless `build_python` points to an environment with Pillow and DDS compression support.

Set `setup_lidar = true` above `[tools]` for a scene that already uses **Conform Terrain to Road** and has the original survey mesh in `terrain_source`. The first setup samples every 1 m and defaults to 6 smoothing passes. Repeated setup retains the spacing and smoothing saved in Blender. If a pit lane is present, both roads sample the original survey, the pit pavement meets the GP edge at the merge, and the finished terrain is cut around both roads. The pit curve's control points stay in place.

### Blender collections

| Collection | Contents |
| --- | --- |
| `terrain` | Terrain to export. Blender setup expects one mesh. |
| `track` | Track Tools road with a PMR material. Blender setup and spline refresh expect the road to evaluate to one closed quad strip. |
| `pit` | Optional open Track Tools road curve for the physical pit lane. Setup fits it to the terrain and the default track surface export includes it. |
| `kerbs` | Optional Track Tools kerb curves. The default track surface export includes these alongside the road. |
| `pmr_gameplay/track_spline` | Closed Poly guide curves `track_centre_spline`, `track_left_spline`, and `track_right_spline`, plus `start_finish`, `sector_1`, and `sector_2` Empties in lap order. |
| `pmr_gameplay/pit_spline` | Open Poly guide curves `pit_centre_spline`, `pit_left_spline`, and `pit_right_spline`, plus `pit_entry` and `pit_exit` Empties in driving order. |
| `pmr_gameplay/grids` and `pmr_gameplay/pits` | Consecutively numbered `grid_01`, `grid_02`, … and `pit_01`, `pit_02`, … Empties. Point each Empty’s local **+X** forwards and use matching counts. |

### Initialize gameplay guides

The first refresh creates `pmr_gameplay`, traces the GP centreline and edges from the evaluated Track Tools road, and places provisional timing markers. Check the driving direction and move `start_finish`, `sector_1`, and `sector_2` onto the intended timing lines.

Draw an open **Poly** curve called `pit_centre_spline` in `pmr_gameplay/pit_spline` in driving order. Place the `pit_entry` and `pit_exit` Empties along it at the intended timing lines. Set `pit_width` in metres above `[tools]` in `track.toml` to generate the two edges from a uniform lane width, or draw the open Poly curves `pit_left_spline` and `pit_right_spline` for a lane with varying width. Place one numbered Empty at each pit stall in `pmr_gameplay/pits`.

Save and run `refresh-splines` again. The script projects the pit guides and stalls onto the scene and generates one grid position for each stall if the grid is empty. Check the timing lines, grid positions, and pit merges in Blender before building. For a replacement scene of the same track, `guides_from` can point to a `.blend` with an existing `pmr_gameplay` collection.

## Blender material library

Run the existing library builder with Blender.

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 4.5\blender.exe'
& $blender --background --factory-startup --disable-autoexec --python-exit-code 1 `
  --python .\build_pmr_material_library.py
```

Add `PMR Track Materials` under **Edit → Preferences → File Paths → Asset Libraries**. In the Asset Browser, use **Drag onto Track Tools** to apply a PMR material and prepare the UV maps and vertex colour. The builder references textures on disk and accepts `-- --output-dir <folder>`, `-- --textures <Test Track texture folder>`, and `-- --game <PMR installation>`.

For a Track Tools racing kerb, enable **UVs** in the **RACING_KERB** modifier and select **PMR Kerb Low Blue** or **PMR Kerb Low Red** in its **Material** socket. You can also use the corresponding **Apply PMR** asset in **Drag onto Track Tools → Kerbs → Test Track**. The presets use the default Track Tools UV scale of **0.1, 0.2, 1** and zero rotation. Adjust the first UV scale value to change stripe spacing along the kerb. Low Red uses the shipped High Red paint on the same low-profile geometry as Low Blue.

Open [Kerb Texture Index.html](PMR%20Track%20Materials/Kerb%20Texture%20Index.html) to search the Test Track and installed Steam kerb textures, preview the colour maps, and find their source paths. Materials in **Original UV Layout** use the game texture's atlas layout and need a mesh unwrapped for that layout.

## Survey-built Ruapuna workflow

`Ruapuna\PMR\build_track.py` is the older, survey-driven build. The GP centreline text file and the wall-grade pit cache came from that workflow. Use a separate output directory to build another copy of that mod.

```powershell
$game = Join-Path ${env:ProgramFiles(x86)} 'Steam\steamapps\common\Project Motor Racing'
$packPython = 'C:\Modding\LidarToolbox_1.1.1\python_embed\python.exe'
$legacyScript = "import runpy, sys; sys.path.insert(0, 'Ruapuna/PMR'); runpy.run_path('Ruapuna/PMR/build_track.py', run_name='__main__')"
$converter = Join-Path $env:APPDATA 'Blender Foundation\Blender\4.5\scripts\addons\io_export_i3d\util\i3dConverter.exe'
$legacyBuild = '.\Ruapuna\LegacyBuild'
$legacyBlender = 'C:\Program Files\Blender Foundation\Blender 5.3\blender.exe'
$legacyScene = '.\Ruapuna\PMR\Ruapuna_GP_Aligned_Kerbs.blend'
$legacyCache = '.\Ruapuna\TEMP\legacy_preview.npz'

# Build the survey-based editable mod.
& $packPython -B -c $legacyScript --converter $converter --game $game `
  --guide-blend $legacyScene --output-dir $legacyBuild

# Package a quick preview, or package the final build after compiling PPGrass_Inner in GIANTS Editor.
& $packPython -B -c $legacyScript --package-preview-track --output-dir $legacyBuild
& $packPython -B -c $legacyScript --package-baked-track --output-dir $legacyBuild

# Refresh the survey-built Blender preview. This command replaces the target and saves a .preview-backup.blend.
& .\Ruapuna\PMR\Update_Ruapuna_Preview.ps1 -Blend $legacyScene -Blender $legacyBlender -Python $packPython

# Run the cache and preview steps directly.
& $packPython -B -c $legacyScript --guide-blend $legacyScene --preview-cache $legacyCache
& $legacyBlender --background --disable-autoexec $legacyScene --python-exit-code 1 `
  --python .\Ruapuna\PMR\make_surface_blend.py -- --refresh --cache $legacyCache `
  --output .\Ruapuna\PMR\legacy_refreshed_preview.blend

# Extract a terrain cache or export edited survey guides.
& $legacyBlender --background --disable-autoexec .\Ruapuna\Ruapuna_HighRes_WithPitlane.blend `
  --python-exit-code 1 --python .\Ruapuna\PMR\extract_terrain.py -- `
  --output .\Ruapuna\TEMP\legacy_terrain.npz
& $legacyBlender --background --disable-autoexec $legacyScene --python-exit-code 1 `
  --python .\Ruapuna\PMR\blender_guide_io.py -- --export .\Ruapuna\TEMP\legacy_guide_edits.json
```

The survey builder also accepts `--terrain-cache`, `--guide-edits` for exported JSON, `--blender`, and `--authoring-cache` to save a cache during a full build. To add guide curves from a prepared survey JSON, use `blender_guide_io.py -- --seed <survey.json> --output <new.blend>` through Blender. To create a new survey preview from a base terrain scene and cache, use `make_surface_blend.py -- --cache <cache.npz> --game <game-folder> --output <new.blend>` through Blender.
