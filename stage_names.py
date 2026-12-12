"""Compatibility entry points for game asset stage labels."""
from game_assets import StageDisplay, current as catalog, read_stage_catalog as StageCatalog


def resolve(stage_id, saved_name='') -> StageDisplay:
    return catalog().resolve_stage(stage_id, saved_name)


def display_fields(stage_id, saved_name='') -> dict:
    """Stable display block for exports; the raw stage_id stays untouched."""
    display = resolve(stage_id, saved_name)
    return dict(stage_id=display.raw, stage_name=display.label, stage_code=display.code,
                stage_zone=display.zone, stage_known=display.known,
                catalog_version=display.version or None)
