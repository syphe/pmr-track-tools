"""Surface definitions shared by the Blender asset library and track exporter."""

SHADER = "$data/shaders/str4_terrainShader.xml"
SHADER_MAPPINGS = "$data/shaders/blenderparammappings/str4_terrainShaderMappings.xml"
TEXTURE_SLOTS = ("layer1_albedo_input", "layer1_orh_input", "layer1_normal_input")

# Albedo, ORH, normal and the world-space tile size in metres. Kerbs use the
# generated Track Tools UVs so the pattern runs along the kerb as it bends.
SURFACES = {
    "Asphalt": ("tt_main_road_det_a", "tt_main_road_det_orh", "tt_main_road_det_n", 3),
    "Pit Concrete": ("tt_conc_det_a", "tt_conc_det_orh", "tt_conc_det_n", 5),
    "Gravel": ("tt_gravel_sand_detail_a", "tt_gravel_sand_detail_orh", "tt_gravel_sand_detail_n", 4),
    "Grass": ("tt_tiling_grass_01_a", "tt_tiling_grass_01_orh", "tt_tiling_grass_01_n", 5),
    "Kerb": ("tt_kerb_flat_1_a", "tt_marino_kerb_flat_1_orh", "tt_kerb_flat_1_n", None),
}


def asset_surface(shader, variation, textures):
    """Identify a pack material by its shader and three maps, even after a rename."""
    if (not isinstance(shader, str) or not shader.replace("\\", "/").casefold().endswith(
            SHADER.removeprefix("$data").casefold()) or variation != "basic"):
        return None
    filenames = tuple(path.replace("\\", "/").rsplit("/", 1)[-1].casefold()
                      if isinstance(path, str) else "" for path in textures)
    return next((name for name, sources in SURFACES.items()
                 if filenames == tuple(f"{stem}.dds" for stem in sources[:3])), None)
