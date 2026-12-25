"""
Keyboard shortcuts: the actions, their default keys and the user's changes.

Keys are stored as Gdk key names. Every key belongs to at most one action.
Opening an app on the TV is an action too, see app_action(); it has no default keys.
"""

from __future__ import annotations

import json

import gi

gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, Gio  # noqa: E402

from ..core.i18n import N_  # noqa: E402
from .ui_utils import search_key  # noqa: E402


# Default keyboard shortcuts mapping: action -> list of Gdk key names
DEFAULT_SHORTCUTS: dict[str, list[str]] = {
    "dpad-up": ["Up", "w", "KP_Up", "KP_8"],
    "dpad-down": ["Down", "s", "KP_Down", "KP_2"],
    "dpad-left": ["Left", "a", "KP_Left", "KP_4"],
    "dpad-right": ["Right", "d", "KP_Right", "KP_6"],
    "dpad-center": ["Return", "KP_Enter", "e", "KP_Begin", "KP_5"],
    "back": ["Escape", "q", "BackSpace"],
    "home": ["h"],
    "menu": ["i", "Idotabove"],
    "volume-up": ["plus", "KP_Add", "period"],
    "volume-down": ["minus", "KP_Subtract", "comma"],
    "volume-mute": ["m"],
    "power": ["Delete"],
    "play-pause": ["space"],
    "previous": ["z"],
    "next": ["x"],
    "apps": ["r"],
    "assistant": ["g"],
    "captions": ["c"],
    "tv-input": ["t"],
    "focus-keyboard": ["Tab"],
    "search": ["f"],
    "notifications": ["n"],
    "switch-tv": ["v"],
    "open-app": ["o"],
    # The More menu
    "open-link": ["l"],
    "touchpad": ["b"],
    "screenshot": ["p"],
    # Keys without a button in the window; they do nothing until a key is assigned
    "rewind": [],
    "fast-forward": [],
    "stop": [],
    "channel-up": [],
    "channel-down": [],
    "guide": [],
    "info": [],
    "settings": [],
    "red": [],
    "green": [],
    "yellow": [],
    "blue": [],
}

# Action to ADB keycode mapping
ACTION_TO_KEYCODE: dict[str, str] = {
    "dpad-up": "KEYCODE_DPAD_UP",
    "dpad-down": "KEYCODE_DPAD_DOWN",
    "dpad-left": "KEYCODE_DPAD_LEFT",
    "dpad-right": "KEYCODE_DPAD_RIGHT",
    "dpad-center": "KEYCODE_DPAD_CENTER",
    "back": "KEYCODE_BACK",
    "home": "KEYCODE_HOME",
    "menu": "KEYCODE_MENU",
    "volume-up": "KEYCODE_VOLUME_UP",
    "volume-down": "KEYCODE_VOLUME_DOWN",
    "volume-mute": "KEYCODE_VOLUME_MUTE",
    "power": "KEYCODE_POWER",
    "play-pause": "KEYCODE_MEDIA_PLAY_PAUSE",
    "previous": "KEYCODE_MEDIA_PREVIOUS",
    "next": "KEYCODE_MEDIA_NEXT",
    "apps": "KEYCODE_ALL_APPS",
    "assistant": "KEYCODE_ASSIST",
    "captions": "KEYCODE_CAPTIONS",
    "tv-input": "KEYCODE_TV_INPUT",
    "focus-keyboard": None,  # Special action, not an ADB keycode
    "search": None,  # Special action, sends text "s" instead of keycode
    "notifications": None,  # Special action, expands notification panel
    "rewind": "KEYCODE_MEDIA_REWIND",
    "fast-forward": "KEYCODE_MEDIA_FAST_FORWARD",
    "stop": "KEYCODE_MEDIA_STOP",
    "channel-up": "KEYCODE_CHANNEL_UP",
    "channel-down": "KEYCODE_CHANNEL_DOWN",
    "guide": "KEYCODE_GUIDE",
    "info": "KEYCODE_INFO",
    "settings": "KEYCODE_SETTINGS",
    "red": "KEYCODE_PROG_RED",
    "green": "KEYCODE_PROG_GREEN",
    "yellow": "KEYCODE_PROG_YELLOW",
    "blue": "KEYCODE_PROG_BLUE",
}

# Actions of the main window ("win.<name>") instead of keys for the TV
_MORE_MENU_ACTIONS = ("open-link", "touchpad", "screenshot")
WINDOW_ACTIONS = ("switch-tv", "open-app", *_MORE_MENU_ACTIONS)

_APP_PREFIX = "app:"

# Human-readable action names; translate them with _() when shown
ACTION_LABELS: dict[str, str] = {
    "dpad-up": N_("Up"),
    "dpad-down": N_("Down"),
    "dpad-left": N_("Left"),
    "dpad-right": N_("Right"),
    "dpad-center": N_("OK/Select"),
    "back": N_("Back"),
    "home": N_("Home"),
    "menu": N_("Menu"),
    "volume-up": N_("Volume Up"),
    "volume-down": N_("Volume Down"),
    "volume-mute": N_("Mute"),
    "power": N_("Power"),
    "play-pause": N_("Play/Pause"),
    "previous": N_("Previous"),
    "next": N_("Next"),
    "apps": N_("Apps"),
    "assistant": N_("Google Assistant"),
    "captions": N_("Captions/Subtitles"),
    "tv-input": N_("Input"),
    "focus-keyboard": N_("Focus Keyboard"),
    "search": N_("Find (YouTube)"),
    "notifications": N_("Notifications"),
    "switch-tv": N_("Switch TV"),
    "open-app": N_("Open App"),
    "open-link": N_("Open Link"),
    "touchpad": N_("Touchpad"),
    "screenshot": N_("Take Screenshot"),
    "rewind": N_("Rewind"),
    "fast-forward": N_("Fast Forward"),
    "stop": N_("Stop"),
    "channel-up": N_("Channel Up"),
    "channel-down": N_("Channel Down"),
    "guide": N_("TV Guide"),
    "info": N_("Info"),
    "settings": N_("Settings"),
    "red": N_("Red"),
    "green": N_("Green"),
    "yellow": N_("Yellow"),
    "blue": N_("Blue"),
}

ACTION_CATEGORIES: dict[str, list[str]] = {
    N_("Navigation"): ["dpad-up", "dpad-down", "dpad-left", "dpad-right", "dpad-center"],
    N_("System"): ["back", "home", "menu", "apps", "assistant"],
    N_("Volume"): ["volume-up", "volume-down", "volume-mute"],
    N_("Media"): ["play-pause", "previous", "next"],
    N_("TV Controls"): ["power", "captions", "tv-input", "notifications"],
    N_("Other"): ["focus-keyboard", "search", "switch-tv", "open-app"],
    N_("More Menu"): list(_MORE_MENU_ACTIONS),
    N_("More Keys"): [
        "rewind", "fast-forward", "stop", "channel-up", "channel-down",
        "guide", "info", "settings", "red", "green", "yellow", "blue",
    ],
}


def app_action(package: str) -> str:
    """The action that opens this app, on any TV that has it."""
    return _APP_PREFIX + package


def app_package(action: str) -> str | None:
    """The package of the app that the action opens; None for other actions."""
    return action.removeprefix(_APP_PREFIX) if action.startswith(_APP_PREFIX) else None


# Names that the same physical key can also have, e.g. numpad keys without Num Lock
_ALIASES = {
    "KP_Insert": "KP_0",
    "KP_End": "KP_1",
    "KP_Down": "KP_2",
    "KP_Page_Down": "KP_3",
    "KP_Next": "KP_3",
    "KP_Left": "KP_4",
    "KP_Begin": "KP_5",
    "KP_Right": "KP_6",
    "KP_Home": "KP_7",
    "KP_Up": "KP_8",
    "KP_Page_Up": "KP_9",
    "KP_Prior": "KP_9",
    "KP_Delete": "KP_Decimal",
    "KP_Separator": "KP_Decimal",
    "Idotabove": "i",
}


def main_key_name(key_name: str) -> str:
    """One name for all names of a physical key."""
    if len(key_name) == 1:
        key_name = key_name.lower()
    return _ALIASES.get(key_name, key_name)


def all_key_names(keyval: int) -> list[str]:
    """Every name of the pressed key, so that it works with and without Num Lock."""
    name = Gdk.keyval_name(Gdk.keyval_to_lower(keyval))
    if not name:
        return []
    main = main_key_name(name)
    return [main, *(alias for alias, key in _ALIASES.items() if key == main)]


def get_key_display_name(key_name: str) -> str:
    """Convert Gdk key name to human-readable display name."""
    display_map = {
        "Up": "↑",
        "Down": "↓",
        "Left": "←",
        "Right": "→",
        "Return": "Enter",
        "KP_Enter": "Enter",
        "Escape": "Esc",
        "BackSpace": "Backspace",
        "space": "Space",
        "KP_Add": "+",
        "KP_Subtract": "-",
    }
    key_name = main_key_name(key_name)
    if key_name in display_map:
        return display_map[key_name]
    symbol = chr(Gdk.keyval_to_unicode(Gdk.keyval_from_name(key_name)))
    if not symbol.isprintable() or symbol.isspace():
        symbol = ""
    if key_name.startswith("KP_"):
        return f"Num {symbol or key_name[3:]}"
    if symbol:
        # A capital ı would look like the key i
        return symbol if symbol == "ı" or len(symbol.upper()) != 1 else symbol.upper()
    return key_name.replace("_", " ")


def shortcut_labels(action: str, key_names: list[str]) -> list[str]:
    """The keys of an action as short texts, e.g. ["↑", "W"].

    Default numpad keys are left out to keep it short, unless there are no
    others, and keys that look the same (e.g. i and Idotabove) are shown once.
    """
    defaults = DEFAULT_SHORTCUTS.get(action, [])
    names = [k for k in key_names if not (k.startswith("KP_") and k in defaults)]
    return list(dict.fromkeys(get_key_display_name(k) for k in names or key_names))


def matching_keys(key_names: list[str], query: str) -> list[str]:
    """The keys whose name starts with the search, or only the key itself if there is one, e.g. S and not Space."""
    query = search_key(query.strip())
    if not query:
        return []

    def names(key: str) -> list[str]:
        """What a key can be searched by, e.g. "Num 8", "8" and "KP_8"."""
        shown = get_key_display_name(key)
        return [search_key(name) for name in (shown, shown.removeprefix("Num "), key, main_key_name(key))]

    exact = [key for key in key_names if query in names(key)]
    return exact or [key for key in key_names if any(name.startswith(query) for name in names(key))]


def search_rank(label: str, key_names: list[str], query: str) -> int | None:
    """How well an action matches a search for its name or keys, 0 being the best; None if it doesn't."""
    keys = matching_keys(key_names, query)
    query = search_key(query.strip())
    label = search_key(label)
    if any(query in (search_key(get_key_display_name(key)), search_key(key)) for key in keys):
        return 0
    if label.startswith(query):
        return 1
    if keys:
        return 2
    if f" {query}" in label:
        return 3
    return 4 if query in label else None


def format_shortcuts(action: str, key_names: list[str]) -> str:
    """The keys of an action as text, e.g. "↑ / W"."""
    return " / ".join(shortcut_labels(action, key_names))


def is_default(action: str, key_names: list[str]) -> bool:
    return set(key_names) == set(DEFAULT_SHORTCUTS.get(action, []))


def find_action(shortcuts: dict[str, list[str]], key_names: list[str]) -> str | None:
    """The action that uses one of these keys."""
    wanted = {main_key_name(k) for k in key_names}
    return next((a for a, keys in shortcuts.items() if wanted & {main_key_name(k) for k in keys}), None)


def set_keys(shortcuts: dict[str, list[str]], action: str, key_names: list[str]) -> None:
    """Give an action these keys, and take them away from any other action.

    Apps are only in the shortcuts while they have keys.
    """
    taken = {main_key_name(k) for k in key_names}
    for other, keys in shortcuts.items():
        if other != action:
            shortcuts[other] = [k for k in keys if main_key_name(k) not in taken]
    shortcuts[action] = list(key_names)
    for app in [a for a, keys in shortcuts.items() if app_package(a) and not keys]:
        del shortcuts[app]


def save_shortcuts(settings: Gio.Settings, shortcuts: dict[str, list[str]]) -> None:
    """Save the actions whose keys differ from the defaults."""
    custom = {action: keys for action, keys in shortcuts.items() if not is_default(action, keys)}
    settings.set_string("keyboard-shortcuts", json.dumps(custom))


def gdk_name_to_keyval(name: str) -> int | None:
    """Convert key name string to Gdk keyval."""
    keyval = Gdk.keyval_from_name(name)
    return keyval if keyval != Gdk.KEY_VoidSymbol else None


def load_shortcuts(settings: Gio.Settings) -> dict[str, list[str]]:
    """Load shortcuts from settings, merging with defaults.
    
    This is the single source of truth for loading shortcut configuration.
    Returns a dict mapping action names to lists of key names.
    """
    shortcuts = {k: v.copy() for k, v in DEFAULT_SHORTCUTS.items()}
    try:
        custom = json.loads(settings.get_string("keyboard-shortcuts"))
        if custom:
            custom = {action: keys for action, keys in custom.items() if action in shortcuts or app_package(action)}
            # A key the user chose may since have become the default of a new action
            taken = {main_key_name(k) for keys in custom.values() for k in keys}
            for action, keys in shortcuts.items():
                shortcuts[action] = [k for k in keys if main_key_name(k) not in taken]
            shortcuts.update(custom)
    except (json.JSONDecodeError, TypeError):
        pass
    return shortcuts


def load_shortcuts_from_settings(settings: Gio.Settings) -> dict[int, str]:
    """Load keyboard shortcuts and return a mapping of Gdk keyval -> ADB keycode.

    This function is used by MainWindow to get the current shortcut configuration.
    """
    shortcuts = load_shortcuts(settings)

    # Build keyval -> keycode mapping
    key_map: dict[int, str] = {}
    for action, key_names in shortcuts.items():
        keycode = ACTION_TO_KEYCODE.get(action)
        if keycode is None:
            continue  # Skip special actions like focus-keyboard
        for key_name in key_names:
            keyval = gdk_name_to_keyval(key_name)
            if keyval is not None:
                key_map[keyval] = keycode

    return key_map


def load_window_action_keys(settings: Gio.Settings) -> dict[int, str]:
    """Return a mapping of Gdk keyval -> name of the main window's action, or the action of an app."""
    keyvals = (
        (gdk_name_to_keyval(key), action)
        for action, keys in load_shortcuts(settings).items() if action in WINDOW_ACTIONS or app_package(action)
        for key in keys
    )
    return {keyval: action for keyval, action in keyvals if keyval is not None}


def get_focus_keyboard_keys(settings: Gio.Settings) -> list[int]:
    """Get the Gdk keyvals for the focus-keyboard action."""
    shortcuts = load_shortcuts(settings)
    keyvals = []
    for key_name in shortcuts.get("focus-keyboard", []):
        keyval = gdk_name_to_keyval(key_name)
        if keyval is not None:
            keyvals.append(keyval)
    return keyvals


def get_search_keys(settings: Gio.Settings) -> list[int]:
    """Get the Gdk keyvals for the search action."""
    shortcuts = load_shortcuts(settings)
    keyvals = []
    for key_name in shortcuts.get("search", []):
        keyval = gdk_name_to_keyval(key_name)
        if keyval is not None:
            keyvals.append(keyval)
    return keyvals


def get_notifications_keys(settings: Gio.Settings) -> list[int]:
    """Get the Gdk keyvals for the notifications action."""
    shortcuts = load_shortcuts(settings)
    keyvals = []
    for key_name in shortcuts.get("notifications", []):
        keyval = gdk_name_to_keyval(key_name)
        if keyval is not None:
            keyvals.append(keyval)
    return keyvals


def get_action_tooltip(action: str, settings: Gio.Settings) -> str:
    """Get tooltip text showing the current shortcut for an action."""
    shortcuts = load_shortcuts(settings)
    return format_shortcuts(action, shortcuts.get(action, []))
