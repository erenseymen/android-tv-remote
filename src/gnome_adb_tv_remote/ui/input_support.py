"""
Saved TV Input support per device.

Whether a device has native TV inputs can only be detected over ADB, so the
result is kept (by IP and by model) for PIN pairing connections and for the
Input device picker.
"""

from __future__ import annotations

import json

from gi.repository import Gio

_KEY = "tv-input-support"


def _keys(ip: str | None, model: str | None) -> list[str]:
    keys = [f"ip:{ip}"] if ip else []
    if model:
        keys.append(f"model:{model}")
    return keys


def _load(settings: Gio.Settings) -> dict:
    try:
        data = json.loads(settings.get_string(_KEY) or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_input_support(settings: Gio.Settings, ip: str | None, model: str | None) -> bool | None:
    """Saved TV Input support for a device, or None if unknown. IP wins over model."""
    known = _load(settings)
    for key in _keys(ip, model):
        if isinstance(known.get(key), bool):
            return known[key]
    return None


def save_input_support(settings: Gio.Settings, ip: str | None, model: str | None, has_support: bool) -> None:
    keys = _keys(ip, model)
    if not keys:
        return
    known = _load(settings)
    for key in keys:
        known[key] = has_support
    settings.set_string(_KEY, json.dumps(known))
