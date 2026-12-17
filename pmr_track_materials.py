"""Surface definitions shared by the Blender asset library and track exporter."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
from struct import unpack

SHADER = "$data/shaders/str4_terrainShader.xml"
SHADER_MAPPINGS = "$data/shaders/blenderparammappings/str4_terrainShaderMappings.xml"
PAINT_SHADER = "$data/shaders/str4_terrainOverlayShader.xml"
PAINT_MAPPINGS = "$data/shaders/blenderparammappings/str4_terrainOverlayShaderMappings.xml"
TEXTURE_SLOTS = ("layer1_albedo_input", "layer1_orh_input", "layer1_normal_input")
DEFAULT_GAME = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / (
    "Steam/steamapps/common/Project Motor Racing"
)
TEST_TEXTURES = Path(__file__).resolve().parent / "PMR1_Test_track/PMR1_Test_track/terrain/textures"
KERB_UV_PROPERTY = "pmrKerbUV"
PAINT_UV_PROPERTY = "pmrPaintUV"
I3D_DECAL_LAYER_PROPERTY = "I3D_decalLayer"
MARKING_DECAL_LAYER = 1
PAINT_NAME = "White Edge Line"
PAINT_TEXTURES = tuple(f"tracks/OVERLAYS/T_ter_overlays_whitelines2_{suffix}.dds" for suffix in ("aa", "orh", "n"))
GRID_MARKINGS_NAME = "Test Track Grid Markings"
GRID_MARKINGS_TEXTURES = ("tt_grid_a.dds", "tt_grid_orh.dds", "tt_grid_n.dds")
OVERLAY_SURFACES = {
    PAINT_NAME: PAINT_TEXTURES,
    GRID_MARKINGS_NAME: GRID_MARKINGS_TEXTURES,
}
# Match the old Ruapuna paint strip. The input ribbon has U along and V=0–1 across.
PAINT_UV = (1.0, (347 - 35) / 1024, 35 / 1024, 1.0)

# Albedo, ORH, normal and the world-space tile size in metres.
SURFACES = {
    "Asphalt": ("tt_main_road_det_a", "tt_main_road_det_orh", "tt_main_road_det_n", 3),
    "Pit Concrete": ("tt_conc_det_a", "tt_conc_det_orh", "tt_conc_det_n", 5),
    "Gravel": ("tt_gravel_sand_detail_a", "tt_gravel_sand_detail_orh", "tt_gravel_sand_detail_n", 4),
    "Grass": ("tt_tiling_grass_01_a", "tt_tiling_grass_01_orh", "tt_tiling_grass_01_n", 5),
    "Kerb": ("tt_kerb_flat_1_a", "tt_marino_kerb_flat_1_orh", "tt_kerb_flat_1_n", None),
}


@dataclass(frozen=True)
class Kerb:
    name: str
    paths: tuple[Path, Path, Path]
    # (length multiplier, width multiplier, width offset, runs along texture V)
    uv: tuple[float, float, float, float] | None
    catalog: str
    note: str = ""


def strip_uv(along_v=False, low=0.015, high=0.985, repeat=1):
    # Track Tools' racing kerb defaults use V=0 to 0.2 across the profile.
    return (float(repeat), (high - low) / 0.2, low, float(along_v))


def test_kerbs(folder, *, require_files=True):
    red = ("TT_kerb_high_red", "TT_kerb_orh", "TT_kerb_n")
    definitions = (
        ("Low Blue", ("TT_kerb_low_blue", *red[1:]), strip_uv(True, repeat=2), "Blue and light concrete stripes"),
        ("Low Red", red, strip_uv(True, repeat=2), "Shipped High Red paint for use on a low kerb profile"),
        ("High Red", red, strip_uv(True, repeat=2), "Shipped High Red paint for use on a high kerb profile"),
        ("Mid Green", ("TT_kerb_mid_green", *red[1:]), strip_uv(True, repeat=2), "Green and light concrete stripes"),
        ("Flat", SURFACES["Kerb"][:3], strip_uv(True), "Continuous red, white and green edge bands"),
        ("Flat Worn", ("tt_marino_kerb_flat_1_t_a", "tt_kerb_flat_1_t_orh", "tt_marino_kerb_flat_1_t_n"),
         strip_uv(True), "Worn continuous edge bands"),
        ("Concrete Curb", ("TT_curb_a", "TT_curb_orm", "TT_curb_n"), strip_uv(), "Unpainted concrete curb"),
    )
    return [Kerb(f"Kerb {name}", tuple((folder / (stem + ".dds")).resolve(strict=require_files) for stem in stems),
                 uv, "Test Track", note) for name, stems, uv, note in definitions]


# The shipped I3Ds reuse these maps between clean, worn and colour variants.
SHARED_KERB_MAPS = {
    "bri_kerb_ends_green": ("bri_kerb_ends_orh", "bri_kerb_ends_n"),
    "bri_kerb_ends_green_rb": ("bri_kerb_ends_rb_orh", "bri_kerb_ends_rb_n"),
    "t_nurbgp_kerbsdirty": ("t_nurbgp_kerbsdirty_orh", "t_nurbgp_kerbs_n"),
    "orc_curb_blue": ("orc_curb_orh", "orc_curb_n"),
    "orc_curb_blue_skids2": ("orc_curb_skids2_orh", "orc_curb_n"),
    "orc_curb_skids2": ("orc_curb_skids2_orh", "orc_curb_n"),
    "turtle_curb_skids": ("turtle_curb_orh", "turtle_curb_n"),
    "zol_kerb_drain_conc_2wr": ("zol_kerb_drain_conc_2_orh", "zol_kerb_drain_conc_2_n"),
}

# These atlases contain disconnected pieces or need the original mesh unwrap.
KERB_ATLASES = {
    "bri_kerb_pv_2", "derby_kerbs_03", "t_ljr_kerbs01", "kya_kerbs", "kya_kerbs_new",
    "kya_kerbs_new_tyre", "t_lrp_kerb_var", "t_lrp_kerbs_01", "t_lrp_kerbs_01a",
    "t_lrp_kerbs_02", "t_lrp_kerbs_02_dirt", "northampton_kerb1", "northampton_kerb1_b",
    "northampton_kerb2", "northampton_kerb2_b", "t_nos_kerbs02", "t_nos_kerbs02dirty",
    "t_nurbgp_kerbs", "t_nurbgp_kerbsdirty", "turtle_curb", "turtle_curb_skids",
    "san_marino_st_kerb", "san_marino_st_kerb_t", "sao_paulo_kerbs", "sao_paulo_kerbsdirty",
    "t_spa_kerbs", "t_spg_kerbs_01", "t_spg_kerbs_02",
}

# Across-width ranges in Blender UV coordinates for strips sharing a sheet
# with grass, concrete or another painted strip.
KERB_STRIP_RANGES = {
    "blue_mount_kerbs": (0.025, 0.47),
    "blue_mount_kerbs_dirty": (0.025, 0.47),
    "bri_kerb3_pv": (0.59, 0.97),
    "bri_kerb3_pv_rb": (0.59, 0.97),
    "bri_kerb_lesmo": (0.57, 0.97),
    "bri_kerb_lesmo_rb": (0.57, 0.97),
    "bri_kerb_pv_1": (0.54, 0.97),
    "bri_kerb_pv_1_rb": (0.54, 0.97),
    "bri_kerb_pv_4": (0.035, 0.47),
    "zol_kerb2_new": (0.54, 0.97),
    "zol_kerb2_new_ntm": (0.54, 0.97),
    "zol_kerb_6_new": (0.54, 0.97),
    "zol_kerb_6_new_ntm": (0.54, 0.97),
}


def kerb_texture_files(folder):
    return sorted((p for p in folder.rglob("*.dds")
                   if re.search(r"kerb|curb", p.stem, re.I) and "checkerboard" not in p.stem.lower()),
                  key=lambda p: p.as_posix().casefold())


def game_kerbs(game):
    tracks = game / "data/tracks"
    if not tracks.is_dir():
        raise ValueError(f"No PMR track data at {tracks}")
    textures = kerb_texture_files(tracks)
    siblings = {}
    assets = []
    for albedo in textures:
        stem, _, suffix = albedo.stem.lower().rpartition("_")
        if suffix not in {"a", "aa"}:
            continue
        maps = siblings.get(albedo.parent)
        if maps is None:
            maps = {p.stem.lower(): p for p in albedo.parent.glob("*.dds")}
            siblings[albedo.parent] = maps
        shared = SHARED_KERB_MAPS.get(stem)
        packed = maps.get(shared[0]) if shared else maps.get(stem + "_orh") or maps.get(stem + "_orm")
        normal = maps.get(shared[1] if shared else stem + "_n")
        if not packed or not normal:
            continue
        with albedo.open("rb") as file:
            height, width = unpack("<II", file.read(20)[12:20])
        track = albedo.relative_to(tracks).parts[0].replace("_", " ").title()
        uv = None if stem in KERB_ATLASES else strip_uv(height > width, *KERB_STRIP_RANGES.get(stem, (0.015, 0.985)))
        assets.append(Kerb(f"{track} · {albedo.stem}", (albedo, packed, normal), uv, track,
                           "Original UV layout required" if uv is None else "Track Tools strip preset"))
    return assets, textures


def material_signature(paths):
    return tuple(path.replace("\\", "/").rsplit("/", 1)[-1].casefold()
                 if isinstance(path, str) else "" for path in paths)


def asset_surface(shader, variation, textures, kerb_signatures=None):
    """Identify a pack material by its shader and three maps, even after a rename."""
    if not isinstance(shader, str) or variation != "basic":
        return None
    shader = shader.replace("\\", "/").casefold()
    filenames = material_signature(textures)
    if shader.endswith(PAINT_SHADER.removeprefix("$data").casefold()):
        return next((name for name, sources in OVERLAY_SURFACES.items()
                     if filenames == material_signature(sources)), None)
    if not shader.endswith(SHADER.removeprefix("$data").casefold()):
        return None
    if kerb_signatures and filenames in kerb_signatures:
        return kerb_signatures[filenames]
    return next((name for name, sources in SURFACES.items()
                 if filenames == tuple(f"{stem}.dds" for stem in sources[:3])), None)


def is_overlay_surface(surface):
    return surface in OVERLAY_SURFACES
