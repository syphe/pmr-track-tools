# Project Motor Racing Track Tools

Build a Project Motor Racing (PMR) circuit from a textured terrain mesh and a road laid out in Blender. The scripts create the mod scaffold, prepare gameplay splines and collision, and produce a ZIP for in-game testing. Each build also leaves an unpacked scene at a fixed path for GIANTS Editor.

## Before you start

- Install PMR on Windows, Blender 4.5 LTS, and Python 3.11 or later. Install Pillow into the Python environment you will use for the build with `py -m pip install --upgrade Pillow`.
- Install the PMR version of the Blender I3D Exporter. GIANTS Editor is useful for inspecting the exported scene. [GIANTS Developer Network downloads](https://gdn.giants-software.com/downloads.php)
- Set up Track Tools v2.1 in Blender. The **ROAD_SIMPLE** asset can generate the main circuit and pit lane. [Track Tools](https://superhivemarket.com/products/track-tools)
- Download `PMR1_Test_track.zip` and extract it to a folder named `PMR1_Test_track` beside the scripts. Check that `PMR1_Test_track\modDesc.xml` exists. The scaffold uses this mod as its template, and the material library uses textures from it. [PMR Test Centre download](https://projectmotorracing.com/mod.php?country=HR&lang=en&mod_id=367627)

Clone or download this repository and open PowerShell in its root folder. Replace `TRACK_NAME` with your project folder name, `TRACK NAME` with the title shown in PMR, and `track_name` with a lowercase ID for the generated files.

## 1. Build a textured terrain mesh

In LidarToolbox, load LiDAR or elevation data covering the circuit, pit lane, and surrounding terrain. Generate the terrain mesh, apply imagery as a texture, and open the result in Blender. Save it as `TRACK_NAME\TRACK_NAME.blend`. Keep the terrain texture files where Blender can find them. In the saved scene, put the visible terrain mesh in a collection named `terrain`. [LidarToolbox terrain mesh walkthrough](https://www.youtube.com/watch?v=dNUcI0RE838)

## 2. Lay out the road in Blender

Build the PMR material library once so its assets point to your local game and Test Track textures. Adjust `$blender` if needed.

```powershell
$blender = 'C:\Program Files\Blender Foundation\Blender 4.5\blender.exe'
& $blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python .\build_pmr_material_library.py
```

1. In Blender, add the repository's `PMR Track Materials` folder under **Edit → Preferences → File Paths → Asset Libraries**.
2. Use Track Tools to lay out one closed **ROAD_SIMPLE** road in the `track` collection. Check that it follows the intended driving direction and evaluates to a continuous quad strip.
3. Drag **Apply PMR Asphalt** from **Drag onto Track Tools** onto the road. This assigns the material and prepares the export UVs and vertex colour.
4. To model the pit pavement separately, add an open Track Tools road in the `pit` collection and apply a PMR surface material. Save the Blender file.

The `track` and `pit` collections can also be nested under a parent such as `roads`. Keep their names so the scripts can find each surface.

## 3. Scaffold the mod and set up gameplay

Create the mod files alongside the Blender scene.

```powershell
py .\scaffold_pmr_track.py --name "TRACK NAME" --track-id track_name --output-dir ".\TRACK_NAME" --blend ".\TRACK_NAME\TRACK_NAME.blend"
```

The scaffold creates `modDesc.xml`, `track.toml`, and a `track_name` directory with the track definition, layout, and master I3D. Set `setup_lidar = false` near the top of `track.toml` to use regular Shrinkwrap for the first build. If your tools are installed in different locations, see [Tool paths and terrain settings](#tool-paths-and-terrain-settings).

```powershell
py .\pmr_track.py setup-blender .\TRACK_NAME
py .\pmr_track.py refresh-splines .\TRACK_NAME
```

Both commands save the scene and create a backup. Reopen the saved scene in Blender before editing it again. The first refresh creates the `pmr_gameplay` collection and traces the main circuit splines. In `pmr_gameplay/track_spline`, place the provisional `start_finish`, `sector_1`, and `sector_2` markers at their intended timing lines in lap order.

Before the first build, add the pit lane guides and spawn points.

1. In `pmr_gameplay/pit_spline`, draw an open **Poly** curve called `pit_centre_spline` in driving order. Place the `pit_entry` and `pit_exit` Empties at their timing lines on the curve.
2. Set `pit_width` in metres near the top of `track.toml` to derive both pit edges from a uniform width. For a varying width, draw the open Poly curves `pit_left_spline` and `pit_right_spline` in the same collection and direction.
3. In `pmr_gameplay/pits`, place one Empty per stall, named `pit_01`, `pit_02`, and so on. Point each Empty's local **+X** along the direction the car should face.
4. Save and run `refresh-splines` again. It projects the guides and stalls onto the scene and creates one grid position per stall if `pmr_gameplay/grids` is empty. Review the generated grid, timing markers, and pit entry and exit before building.

## 4. Build and test in PMR

```powershell
py .\pmr_track.py build .\TRACK_NAME
py .\pmr_track.py install .\TRACK_NAME
```

Close PMR before running `install`. In the game, open **Single Player → Race Weekend** and select the track by its display title.

| Build output | Use |
| --- | --- |
| `TRACK_NAME\build\PMR1_track_name.zip` | The verified package that `install` copies to your PMR mods folder. |
| `TRACK_NAME\build\editor\PMR1_track_name\track_name\track_name.i3d` | The full unpacked build for GIANTS Editor. Reload this same file after each successful build. |

The last successful unpacked build stays available if a build fails. For a quick review of the editable master scene, `export-terrain` updates the terrain and `export-track` updates the paved surfaces and trackside assets. Run either action with `py .\pmr_track.py <action> .\TRACK_NAME`. For an interactive menu, run `py .\pmr_track.py .\TRACK_NAME`.

### Add 3D grass

1. On each terrain mesh you want to plant, add a vertex group called **Grass Density**. In Weight Paint, use `0` for bare ground, `1` for full density, and intermediate weights for thinner grass. Unassigned vertices have zero density. Paint on the terrain object in the `terrain` collection and save the blend.
2. Run `py .\pmr_track.py build .\TRACK_NAME`. The build generates an inner PPGrass layer from the evaluated terrain. It clips grass around the track, pit lane, and kerbs and skips terrain faces assigned a PMR gravel or paved material. To exclude other areas, put footprint meshes in a collection called `grass_exclusion`.
3. Open the unpacked build in GIANTS Editor. Under `track_root / layouts / default`, select **PPGrass_Inner** and click **Compile**. The ZIP from step 2 is playable while you prepare this bake.
4. Run `py .\pmr_track.py package-grass .\TRACK_NAME` to add the bake to the ZIP. Use **Toggle Preview** on **PPGrass_Inner** to see the baked grass in GIANTS Editor. After painting new weights or changing the terrain or road geometry, run the build and compile again.

If GIANTS Editor emits an empty density atlas, `package-grass` can rebuild density from the exported weights. Install NumPy in the configured build Python environment to use that recovery path.

For PMR 2.4, the unpacked build includes terrain and grass shaders adjusted for GIANTS Editor 10.5.2. The game ZIP uses the stock PMR shader and grass references.

## Tool paths and terrain settings

The default paths assume a standard Steam installation of PMR, Blender 4.5, and the PMR exporter in Blender's user add-ons directory. Override only the paths that differ on your machine. Relative paths in `track.toml` start at the track project folder.

```toml
blend = "TRACK_NAME.blend"
setup_lidar = false
# pit_width = 8.0  # Replace with the measured pit width in metres.

[tools]
# game = "D:/SteamLibrary/steamapps/common/Project Motor Racing"
# blender = "C:/Program Files/Blender Foundation/Blender 4.5/blender.exe"
# exporter = "C:/path/to/io_export_i3d"
# build_python = "C:/path/to/python.exe"
# mods = "C:/path/to/ProjectMotorRacing/mods"
```

`tools.exporter` should point to the add-on folder containing `util/i3dConverter.exe`. If you set `build_python`, install Pillow into that interpreter. The default mods directory is `My Games\ProjectMotorRacing\mods` under Documents.

To use a different extracted PMR template, pass `--template <folder>` to `scaffold_pmr_track.py`. If your Test Track textures or game are in a custom location, add `-- --textures "<texture folder>" --game "<PMR install>"` to the material library command.

If you use Track Tools' **TERRAIN_SIMPLE**, keep the original mesh in `terrain_source` and the conformed copy in `terrain`. Both roads can Shrinkwrap to the source while the conformed copy uses the roads as inputs. You can disable **TERRAIN_SIMPLE** in both the viewport and render settings while editing. `build` enables it in the background and generates collision over the cutout. Existing scenes with a **Conform Terrain to Road** modifier can use `setup_lidar = true` for LiDAR sampling from `terrain_source`.

## Add trackside detail

- **Trees and shrubs.** Append assets from **Trackside Placement → Trees** and place their origins at ground level. Use Material Preview to see the textured placement guides. The PMR build resolves each guide to its stock tree model, including the game's LODs and wind animation.
- **Chain-link fencing.** Append **PMR Chain-Link Fence Panel** from **Trackside Placement → Fences** into a collection named `fences`. Each bay is 3 m wide and 1.8 m high. Increase the **Fence Bays (3 m)** Array count for a straight run, and use separate objects at corners or changes in grade. The PMR export includes the visual mesh.
- **Kerbs.** Keep the kerb curves in `kerbs`. Enable **UVs** in **RACING_KERB** and assign a PMR kerb material or use an **Apply PMR** kerb asset. The presets assume a Track Tools UV scale of **0.1, 0.2, 1** and zero rotation. Atlas materials in **Original UV Layout** need UVs laid out for the original texture. [Kerb Texture Index](PMR%20Track%20Materials/Kerb%20Texture%20Index.html)
- **Paint and grid markings.** Use **PMR White Edge Line**, **PMR Test Track Grid Number Row**, **PMR Test Track Blank Grid Box**, or **PMR Test Track Checkered Line** under **Surface Materials → Road Markings**. These assets carry the `I3D_decalLayer` custom property (value `1`); the exporter transfers it to the baked I3D shape. Keep this property on custom marking objects or materials to preserve their draw priority. Put flat markings in a scene-level `markings` collection. During export, white-line ribbons and grid-marking meshes are projected onto the evaluated track and pit surfaces and lifted 1 cm to avoid z-fighting, so they do not need to be manually raised in Blender. Grid assets are subdivided finely for projection; paint ribbons use one subdivision cut to follow the surface without excessively increasing mesh size. The grid assets use the PMR Test Track overlay texture and can be scaled and rotated to fit; the white line material uses ribbons with U along the strip and V from 0 to 1 across it in `UVMap` or `UVMap00`. Increasing U by 1 repeats the paint texture. Leave gaps in a ribbon for dashed markings.
- **Barriers.** Use **Append** to drag **PMR White Concrete Barrier Run** or **PMR Black Tyre Barrier Run** from **Barrier Placement** into `barriers`. Each guide shows a lightweight textured preview at the stock model's height and width. Extend the curve in Edit Mode and set **Ground** in **Stock Barrier Footprint** if you want it to follow the terrain. The export places stock modules and generates static collision for each run.
- **Concrete barrier with chain-link fence.** Append **PMR Fenced Concrete Barrier Run** from **Barrier Placement** into `barriers`. Extend its open Poly curve in Edit Mode and position the points along the barrier route. Set **Ground** in **Concrete Barrier and Fence Preview** to project both the preview and exported barrier sections onto terrain. The Asset Browser preview includes a dummy chain-link texture; the track build adds PMR fence panels, posts, and rails above the stock white concrete modules, while retaining the concrete barrier collision.
- **Marshal towers and buildings.** Use **Append** to drag stock placement guides from **Trackside Placement**. The rendered thumbnails show the stock models. Place the base at ground level and rotate or scale the guide to suit the site. Keep marshal towers upright and rotate them around Z. The export resolves the guides to PMR models and generates static collision for marshal towers and enclosed buildings.
- **Brake markers.** Append a black or white **PMR Brake Marker** from **Trackside Placement → Brake Markers**. The library includes 50, 100, 150, 200, 300, and 400 m boards with rendered previews. Origins are at ground level; the numbered face points along local -Y, so rotate around Z to face approaching traffic. The marker meshes export with their solid colors and need no UV map or PMR surface material.
- **Sand traps and bunkers.** Use **Append** to drag **PMR Sand Trap** from **Trackside Placement → Sand Traps**, or place your own gravel meshes in a scene collection named `sandtraps`. Assign PMR Gravel to every mesh. `export-track` includes their visible surfaces and generates `grv_csm` collision for every mesh in the collection; no custom object property is required.
