# Project Motor Racing track tools

Run these commands in PowerShell from `C:\Modding\Tracks`. Set `$scene` to the Blender file you are editing. The Ruapuna examples use the gameplay authoring file, which contains the terrain, Track Tools road, and gameplay guides.

```powershell
Set-Location 'C:\Modding\Tracks'
$blender = 'C:\Program Files\Blender Foundation\Blender 4.5\blender.exe'
$game = 'D:\SteamLibrary\steamapps\common\Project Motor Racing'
$packPython = 'C:\Modding\LidarToolbox_1.1.1\python_embed\python.exe'
$scene = '.\Ruapuna\Ruapuna_Working.blend'
$mod = '.\Ruapuna\PMR1_ruapuna'
$metadata = '.\Ruapuna\PMR\PMR1_Ruapuna'
$zip = '.\Ruapuna\PMR1_Ruapuna_GP_Test.zip'
$guideScript = '.\Ruapuna\PMR\seed_gp_gameplay.py'
```

Use ordinary `python` for scaffolding and surface export. The playtest packager needs Pillow with DDS compression support, which the LidarToolbox Python above provides. Install the PMR GIANTS `io_export_i3d` add-on in Blender 4.5. Adjust `$game` for your Steam library. Where supported, `--blender` and `--exporter` override the Blender executable and the add-on folder.

## Create a mod scaffold

Run once for a new track. This example creates `Example_GP\PMR1_example_gp`, with an inactive track definition and a master I3D containing the default directional sun. The existing Ruapuna scaffold is `$mod`.

```powershell
python .\scaffold_pmr_track.py --name 'Example GP' --track-id example_gp `
  --output-dir .\Example_GP --author 'Your name'
```

`--track-id` defaults to a lowercase ID derived from `--name`. `--template` overrides the extracted `PMR1_Test_track` folder next to the script.

## Build and use the Blender material library

```powershell
& $blender --background --factory-startup --disable-autoexec --python-exit-code 1 `
  --python .\build_pmr_material_library.py
```

The library is in `PMR Track Materials`. In Blender, add that folder under **Edit → Preferences → File Paths → Asset Libraries**. In the Asset Browser, use **Drag onto Track Tools** to drop **Apply PMR Asphalt**, **Apply PMR Pit Concrete**, **Apply PMR Gravel**, **Apply PMR Grass**, or **Apply PMR Kerb** onto the generated surface. The modifier assigns the material and prepares the PMR UV maps and vertex colour. **Surface Materials** contains the material assets for manual assignment.

Pass `-- --output-dir <folder>` or `-- --textures <folder>` after the script to override the library destination or Test Track DDS source. The library references those source textures on disk.

## Validate and export terrain or road

The terrain exporter looks for `terrain` and accepts mesh objects. With `--track`, it looks for `track`, bakes the evaluated Track Tools curve in memory, and checks every used face material against the PMR material library. Use `--collection <name>` for a different collection. Terrain export also supports repeated `--object <exact-name>` arguments in place of `--collection`.

```powershell
# Preflight only. The mod path is optional for these checks.
python .\export_pmr_terrain.py --blend $scene --game $game --validate-only
python .\export_pmr_terrain.py --track --blend $scene --game $game --validate-only

# Export into the editable Ruapuna mod.
python .\export_pmr_terrain.py --blend $scene --mod $mod --game $game --replace
python .\export_pmr_terrain.py --track --blend $scene --mod $mod --game $game --replace
```

`--replace` allows rebuilding an existing asset. `--asset <name>` overrides `terrain_mesh` or `track_surface`. `--blender-version 4.0` selects the older Blender installation for compatible inputs. Open `Ruapuna\PMR1_ruapuna\ruapuna\ruapuna.i3d` in GIANTS Editor to see the combined scene. Export adds the I3D reference and enables Light Scattering on the directional sun, with shadow map defaults.

## Seed or refresh gameplay guides

Edit the road in Track Tools and save the Blender file. Use **ROAD_SIMPLE → road width** for base width and curve-point **Radius** for local changes. The GP refresh reads the evaluated quad-strip road, follows every boundary vertex, and derives the centre from the paired left and right edges. Run `--refresh` alone to use your authored widths. The guides follow the road elevation with a 0.95 m vertical lift.

In `Ruapuna_Working.blend`, the **Conform Terrain to Road** modifier on the terrain duplicate cuts out the road footprint and grades the verges. The original mesh is in the hidden `terrain_source` collection. The `pmr_terrain_conformed` scene property tells the guide refresh and playtest exporter to use the road itself as the driving surface. The exporter writes the road as `road_csm` and uses the conformed terrain for the surrounding collision. Older scenes without the property use the original road shrinkwrap workflow.

```powershell
# Refresh the saved input file in place.
& $blender --background --factory-startup --disable-autoexec $scene `
  --python-exit-code 1 --python $guideScript -- --refresh

# Optional. Save a separate copy next to the input file.
& $blender --background --factory-startup --disable-autoexec $scene `
  --python-exit-code 1 --python $guideScript -- --refresh --output Ruapuna_GP_Updated.blend
```

In-place refresh saves a uniquely named `*.backup-*.blend` beside the input before replacing it. Reopen the saved file in Blender if it was open during the refresh. For a separate copy, choose an unused name and set `$scene` to that copy for subsequent commands. A relative `--output` is resolved beside the opened `.blend`, regardless of the PowerShell working directory. Use an absolute output path to copy to a different folder. Refresh projects the timing markers back onto the circuit and realigns the grid. Review the independent pit entry and exit guides if the road moved near either merge.

For a file with `track` and `terrain` but no `pmr_gameplay`, choose one of these commands.

```powershell
# Bring existing guides into the edited road file and refresh them.
& $blender --background --factory-startup --disable-autoexec .\Ruapuna\Ruapuna_Expanded.blend `
  --python-exit-code 1 --python $guideScript -- --refresh --guides-from $scene `
  --output Ruapuna_GP_Imported_Guides.blend

# Seed a new set of Ruapuna guides from the local survey and pit cache.
& $blender --background --factory-startup --disable-autoexec .\Ruapuna\Ruapuna_Expanded.blend `
  --python-exit-code 1 --python $guideScript -- --output Ruapuna_GP_Seeded.blend
```

Optional width inputs are `--width <metres>` for the ROAD_SIMPLE base width or `--survey-widths` for the approximate Ruapuna width profile. Curve-point radii scale the base width. The survey widths are useful when starting a new road. `--survey <file>` and `--pit-cache <file>` override `Ruapuna\PMR\ruapuna_gp_centreline.txt` and `Ruapuna\TEMP\ruapuna_wall_grade_release.npz`.

### Blender collection names

| Collection | Objects |
| --- | --- |
| `terrain` | Terrain mesh used for the visible ground and playtest collision. |
| `track` | Track Tools road with a PMR surface material. The Ruapuna guide script expects one continuous closed quad-strip road and one terrain mesh. |
| `pmr_gameplay/track_spline` | Closed Poly curves `track_centre_spline`, `track_left_spline`, and `track_right_spline`. Empties `start_finish`, `sector_1`, and `sector_2` in lap order. |
| `pmr_gameplay/pit_spline` | Open Poly curves `pit_centre_spline`, `pit_left_spline`, and `pit_right_spline`. Empties `pit_entry` and `pit_exit` in driving order. |
| `pmr_gameplay/grids` and `pmr_gameplay/pits` | Consecutive Empties `grid_01`, `grid_02`, … and `pit_01`, `pit_02`, …. Each pair has the same number. Point each Empty’s local **+X** forwards. |

## Build, install, and test the playable ZIP

With `$scene` pointing to the saved, refreshed file, build the ZIP from the editable scaffold and the older Ruapuna mod’s metadata, icons, and climate. The packager runs both surface exports in staging, builds the collision and gameplay I3D, activates the test layout, and verifies the compressed archive. Separate terrain and road exports are useful for checking in GIANTS Editor.

```powershell
& $packPython -B .\export_pmr_gameplay.py --blend $scene --mod $mod `
  --metadata-mod $metadata --output $zip --name 'Ruapuna GP Test' --game $game --replace
```

Use a `PMR1_<name>.zip` output filename outside the editable mod. `--replace` rebuilds the existing ZIP. Close PMR before copying the updated archive, then relaunch it.

```powershell
$mods = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'My Games\ProjectMotorRacing\mods'
Copy-Item -LiteralPath $zip -Destination (Join-Path $mods 'PMR1_Ruapuna_GP_Test.zip') -Force
```

In PMR, select **Single Player → Race Weekend → Ruapuna GP Test → Grand Prix**. For a first drive, enable Practice and set opponents to zero. Check the pit exit, grip, lap timing, and the sky and shadows in clear daylight. PMR startup and session logs are one level above `mods`.

## Survey-built Ruapuna workflow

`Ruapuna\PMR\build_track.py` is the older survey-driven build used as the metadata source above. Its Blender guides belong to the survey-built terrain workflow. Use a separate output directory to build another copy of that mod.

```powershell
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
