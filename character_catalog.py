"""Compatibility entry point for game asset unit names."""
from game_assets import current


def load_character_names() -> dict[str, str]:
    return current().unit_names()
