"""Load API keys from the environment, then an optional env file. Never log values."""
from __future__ import annotations

import os
from pathlib import Path

TRANSLATE_KEY_NAMES = ("GEMINI_API_KEY", "SILICONFLOW_API_KEY", "OPENROUTER_API_KEY")
OPTIONAL_KEY_NAMES = ("TUBEALFRED_API_KEY",)
ALL_KEY_NAMES = TRANSLATE_KEY_NAMES + OPTIONAL_KEY_NAMES


def parse_env_file(path: Path) -> dict[str, str]:
    keys: dict[str, str] = {}
    if not path.exists():
        return keys
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        keys[k.strip()] = v.strip().strip('"').strip("'")
    return keys


def resolve_env_file(cli_path: str | None = None) -> Path | None:
    """Return an optional env-file path from CLI, API_KEYS_ENV, or ./api_keys.env."""
    if cli_path:
        return Path(cli_path).expanduser()
    env_override = os.environ.get("API_KEYS_ENV", "").strip()
    if env_override:
        return Path(env_override).expanduser()
    local = Path("api_keys.env")
    if local.exists():
        return local
    return None


def load_keys(
    names: tuple[str, ...] = TRANSLATE_KEY_NAMES,
    env_file: str | Path | None = None,
) -> dict[str, str]:
    """Environment variables win; the optional env file only fills missing names."""
    keys: dict[str, str] = {}
    path = Path(env_file).expanduser() if env_file else resolve_env_file()
    file_keys = parse_env_file(path) if path else {}
    for name in names:
        env_val = (os.environ.get(name) or "").strip()
        if env_val:
            keys[name] = env_val
        elif file_keys.get(name):
            keys[name] = file_keys[name].strip()
    return keys


def redact(text: str, keys: dict[str, str] | None = None) -> str:
    """Remove raw API key values from text before it is logged."""
    s = str(text)
    values = []
    if keys:
        values.extend(v for v in keys.values() if v)
    for name in ALL_KEY_NAMES:
        env_val = os.environ.get(name)
        if env_val:
            values.append(env_val)
    for v in values:
        if v and len(v) >= 8:
            s = s.replace(v, "***")
    return s
