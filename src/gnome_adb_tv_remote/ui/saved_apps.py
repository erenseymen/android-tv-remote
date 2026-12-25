"""
Saved app list per TV, so that it can be shown before the TV has answered,
and the apps pinned to its top.
"""

from __future__ import annotations

import json

from gi.repository import Gio

from ..core.tv_apps import TvApp

_KEY = "tv-apps"
_PINNED_KEY = "tv-pinned-apps"


def _load(settings: Gio.Settings, key: str = _KEY) -> dict:
    try:
        data = json.loads(settings.get_string(key) or "{}")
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


def app_name(settings: Gio.Settings, package: str) -> str:
    """The name of an app on any of the TVs, or else its package."""
    for device_id in _load(settings):
        for app in load_apps(settings, device_id):
            if app.package == package:
                return app.name
    return package


def load_pinned(settings: Gio.Settings, device_id: str, ip: str) -> list[str]:
    """The packages pinned for a TV, in the order they were pinned.

    They are under its IP address if its MAC address wasn't known at that time.
    """
    saved = _load(settings, _PINNED_KEY)
    packages = saved.get(device_id, saved.get(ip))
    return [p for p in packages if isinstance(p, str)] if isinstance(packages, list) else []


def save_pinned(settings: Gio.Settings, device_id: str, packages: list[str]) -> None:
    saved = _load(settings, _PINNED_KEY)
    saved[device_id] = packages  # also when empty, see load_pinned
    settings.set_string(_PINNED_KEY, json.dumps(saved))
