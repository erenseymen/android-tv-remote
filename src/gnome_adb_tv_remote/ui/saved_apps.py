"""
Saved app list per TV, so that it can be shown before the TV has answered.
"""

from __future__ import annotations

import json

from gi.repository import Gio

from ..core.tv_apps import TvApp

_KEY = "tv-apps"


def _load(settings: Gio.Settings) -> dict:
    try:
        data = json.loads(settings.get_string(_KEY) or "{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def load_apps(settings: Gio.Settings, device_id: str) -> list[TvApp]:
    """The saved apps of a TV; empty if there are none."""
    try:
        return [TvApp(str(name), str(component)) for name, component in _load(settings).get(device_id, [])]
    except (TypeError, ValueError):
        return []


def save_apps(settings: Gio.Settings, device_id: str, apps: list[TvApp]) -> None:
    if apps == load_apps(settings, device_id):
        return
    saved = _load(settings)
    saved[device_id] = [[app.name, app.component] for app in apps]
    settings.set_string(_KEY, json.dumps(saved, ensure_ascii=False))
