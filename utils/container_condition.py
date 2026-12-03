_DAMAGE_FLAG_ALIASES = {
    "NO": "0",
    "AV": "0",
    "YES": "1",
    "DM": "1",
    "DMG": "1",
}


def normalize_container_condition(value: str | None) -> str:
    """Return the canonical damage flag and preserve blank or custom criteria."""
    code = "" if value is None else value.strip().upper()
    return _DAMAGE_FLAG_ALIASES.get(code, code)
