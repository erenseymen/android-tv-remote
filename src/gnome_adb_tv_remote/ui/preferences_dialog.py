"""
Preferences Dialog for Keyboard Shortcut Configuration.

This module provides the PreferencesDialog class for customizing keyboard
shortcuts, along with helper functions for loading shortcut configurations
from GSettings and converting between key names and values.
"""

from __future__ import annotations

import json
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from ..core.i18n import N_, _  # noqa: E402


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
    N_("Other"): ["focus-keyboard", "search"],
    N_("More Keys"): [
        "rewind", "fast-forward", "stop", "channel-up", "channel-down",
        "guide", "info", "settings", "red", "green", "yellow", "blue",
    ],
}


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
        "plus": "+",
        "minus": "-",
        "equal": "=",
        "period": ".",
        "comma": ",",
        "KP_Add": "+",
        "KP_Subtract": "-",
        "Idotabove": "I",
        "grave": "`",
    }
    if key_name.startswith("KP_") and key_name not in display_map:
        return f"Num {key_name[3:]}"
    return display_map.get(key_name, key_name.upper() if len(key_name) == 1 else key_name)


def format_shortcuts(action: str, key_names: list[str]) -> str:
    """The keys of an action as text, e.g. "↑ / W".

    Default numpad keys are left out to keep it short, and keys that look the
    same (e.g. i and Idotabove) are shown once.
    """
    defaults = DEFAULT_SHORTCUTS.get(action, [])
    names = [k for k in key_names if not (k.startswith("KP_") and k in defaults)]
    return " / ".join(dict.fromkeys(get_key_display_name(k) for k in names))


def gdk_keyval_to_name(keyval: int) -> str | None:
    """Convert Gdk keyval to key name string."""
    name = Gdk.keyval_name(keyval)
    return name


def gdk_name_to_keyval(name: str) -> int | None:
    """Convert key name string to Gdk keyval."""
    keyval = Gdk.keyval_from_name(name)
    return keyval if keyval != Gdk.KEY_VoidSymbol else None


def _load_shortcuts_dict(settings: Gio.Settings) -> dict[str, list[str]]:
    """Load shortcuts from settings, merging with defaults.
    
    This is the single source of truth for loading shortcut configuration.
    Returns a dict mapping action names to lists of key names.
    """
    shortcuts = {k: v.copy() for k, v in DEFAULT_SHORTCUTS.items()}
    try:
        custom = json.loads(settings.get_string("keyboard-shortcuts"))
        if custom:
            for action, keys in custom.items():
                if action in shortcuts:
                    shortcuts[action] = keys
    except (json.JSONDecodeError, TypeError):
        pass
    return shortcuts


class ShortcutButton(Gtk.Button):
    """A button that captures keyboard input to set a shortcut."""

    def __init__(self, action: str, key_names: list[str], on_change: Callable[[str, list[str]], None]) -> None:
        super().__init__()
        self._action = action
        self._key_names = key_names.copy()
        self._on_change = on_change
        self._listening = False
        self._append = False  # add the next key instead of replacing the current ones

        self.set_hexpand(True)
        self._update_label()

        self.connect("clicked", self._on_clicked)

        # Key controller for capturing shortcuts
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)

        # Focus controller to stop listening when focus is lost
        focus_controller = Gtk.EventControllerFocus()
        focus_controller.connect("leave", self._on_focus_leave)
        self.add_controller(focus_controller)

    def _update_label(self) -> None:
        if self._listening:
            self.set_label(_("Press a key…"))
            self.add_css_class("suggested-action")
        else:
            self.set_label(format_shortcuts(self._action, self._key_names) or _("Not set"))
            self.remove_css_class("suggested-action")

    def _on_clicked(self, *_args) -> None:
        self.start_listening(append=False)

    def start_listening(self, *, append: bool) -> None:
        """Wait for a key that replaces the current shortcuts, or is added to them."""
        self.grab_focus()
        self._append = append
        self._listening = True
        self._update_label()

    def _on_focus_leave(self, *_args) -> None:
        self._listening = False
        self._update_label()

    def _on_key_pressed(self, _controller, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        if not self._listening:
            return False

        # Escape cancels editing
        if keyval == Gdk.KEY_Escape:
            self._listening = False
            self._update_label()
            return True

        # Ignore modifier keys alone
        if keyval in (Gdk.KEY_Shift_L, Gdk.KEY_Shift_R, Gdk.KEY_Control_L,
                      Gdk.KEY_Control_R, Gdk.KEY_Alt_L, Gdk.KEY_Alt_R,
                      Gdk.KEY_Super_L, Gdk.KEY_Super_R, Gdk.KEY_Caps_Lock):
            return True

        key_name = gdk_keyval_to_name(keyval)
        if key_name:
            if not self._append:
                self._key_names = [key_name]
            elif key_name not in self._key_names:
                self._key_names.append(key_name)
            self._listening = False
            self._update_label()
            self._on_change(self._action, self._key_names)
            return True

        return False

    def set_key_names(self, key_names: list[str]) -> None:
        self._key_names = key_names.copy()
        self._update_label()


class PreferencesDialog(Adw.Dialog):
    """Preferences dialog: connection, Input button and keyboard shortcuts."""

    def __init__(self, parent: Gtk.Window) -> None:
        super().__init__()
        self._parent = parent
        self._settings = Gio.Settings.new("io.github.erenseymen.android-tv-remote")
        self._shortcut_buttons: dict[str, ShortcutButton] = {}
        self._shortcuts = self._load_shortcuts()

        self.set_title(_("Preferences"))
        self.set_content_width(450)
        self.set_content_height(600)

        self._build_ui()

    def _load_shortcuts(self) -> dict[str, list[str]]:
        """Load shortcuts from settings, falling back to defaults."""
        return _load_shortcuts_dict(self._settings)

    def _save_shortcuts(self) -> None:
        """Save custom shortcuts to settings."""
        # Only save differences from defaults
        custom = {}
        for action, keys in self._shortcuts.items():
            if keys != DEFAULT_SHORTCUTS.get(action, []):
                custom[action] = keys
        self._settings.set_string("keyboard-shortcuts", json.dumps(custom))

        # Notify parent window to reload shortcuts
        if hasattr(self._parent, "reload_shortcuts"):
            self._parent.reload_shortcuts()

    def _update_input_row(self) -> None:
        tv_ip = self._settings.get_string("tv-ip").strip()
        name = f"{self._settings.get_string('tv-device-name')} {self._settings.get_string('tv-device-model')}".strip()
        if tv_ip:
            self._input_row.set_subtitle(GLib.markup_escape_text(name or _("TV")))
        else:
            self._input_row.set_subtitle(_("The connected device"))
        self._input_clear_btn.set_visible(bool(tv_ip))

    def _on_choose_input_device(self, *_args) -> None:
        opener = getattr(self._parent, "_open_input_device_dialog", None)
        if opener:
            opener()

    def _on_clear_input_device(self, *_args) -> None:
        clear = getattr(self._parent, "_clear_input_target", None)
        if clear:
            clear()
        else:
            self._settings.set_string("tv-ip", "")

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()
        self.set_child(toolbar_view)

        # Header bar
        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)

        # Reset button
        reset_btn = Gtk.Button(label=_("Reset Shortcuts"))
        reset_btn.add_css_class("destructive-action")
        reset_btn.connect("clicked", self._on_reset_all)
        header.pack_end(reset_btn)

        # Scrolled content
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        toolbar_view.set_content(scrolled)

        # Main content box
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(12)
        content.set_margin_bottom(12)
        content.set_margin_start(12)
        content.set_margin_end(12)
        scrolled.set_child(content)

        connection_group = Adw.PreferencesGroup(title=_("Connection"))
        content.append(connection_group)
        reconnect_row = Adw.SwitchRow(
            title=_("Reconnect Automatically"),
            subtitle=_("Try a few times when the connection to the device drops"),
        )
        self._settings.bind("auto-reconnect", reconnect_row, "active", Gio.SettingsBindFlags.DEFAULT)
        connection_group.add(reconnect_row)

        # Input button routing: which device receives the Input button
        tv_group = Adw.PreferencesGroup(
            title=_("Input Button"),
            description=_("For streaming boxes without TV inputs: send the Input button to your TV instead."),
        )
        content.append(tv_group)

        self._input_row = Adw.ActionRow(title=_("Controls"))
        change_btn = Gtk.Button(label=_("Choose…"), valign=Gtk.Align.CENTER)
        change_btn.connect("clicked", self._on_choose_input_device)
        self._input_clear_btn = Gtk.Button(
            icon_name="edit-clear-symbolic",
            valign=Gtk.Align.CENTER,
            tooltip_text=_("Use the connected device"),
        )
        self._input_clear_btn.add_css_class("flat")
        self._input_clear_btn.connect("clicked", self._on_clear_input_device)
        self._input_row.add_suffix(self._input_clear_btn)
        self._input_row.add_suffix(change_btn)
        tv_group.add(self._input_row)
        self._update_input_row()
        for key in ("tv-ip", "tv-device-name", "tv-device-model"):
            self._settings.connect(f"changed::{key}", lambda *_: self._update_input_row())

        info_label = Gtk.Label(
            label=_("Click a shortcut and press a key to replace it, or click + to add another key. "
                  "Press Escape to cancel."),
            wrap=True,
            xalign=0,
        )
        info_label.add_css_class("dim-label")
        content.append(info_label)

        # Create preference groups for each category
        for category, actions in ACTION_CATEGORIES.items():
            group = Adw.PreferencesGroup(title=GLib.markup_escape_text(_(category)))
            content.append(group)

            for action in actions:
                row = Adw.ActionRow(title=GLib.markup_escape_text(_(ACTION_LABELS[action])))

                # Shortcut button
                btn = ShortcutButton(
                    action,
                    self._shortcuts.get(action, []),
                    self._on_shortcut_changed,
                )
                btn.set_valign(Gtk.Align.CENTER)
                row.add_suffix(btn)
                self._shortcut_buttons[action] = btn

                add_btn = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER)
                add_btn.set_tooltip_text(_("Add another key"))
                add_btn.add_css_class("flat")
                add_btn.connect("clicked", lambda *_, b=btn: b.start_listening(append=True))
                row.add_suffix(add_btn)

                # Reset button for individual action
                reset_action_btn = Gtk.Button(icon_name="edit-undo-symbolic")
                reset_action_btn.set_valign(Gtk.Align.CENTER)
                reset_action_btn.set_tooltip_text(_("Reset to default"))
                reset_action_btn.add_css_class("flat")
                reset_action_btn.connect("clicked", self._on_reset_action, action)
                row.add_suffix(reset_action_btn)

                group.add(row)

    def _on_shortcut_changed(self, action: str, key_names: list[str]) -> None:
        """Called when a shortcut is changed."""
        self._shortcuts[action] = key_names.copy()
        # A key can only do one thing: take it away from any other action
        for other, keys in self._shortcuts.items():
            if other != action and any(k in key_names for k in keys):
                self._shortcuts[other] = [k for k in keys if k not in key_names]
                self._shortcut_buttons[other].set_key_names(self._shortcuts[other])
        self._save_shortcuts()

    def _on_reset_action(self, _btn: Gtk.Button, action: str) -> None:
        """Reset a single action to its default shortcut."""
        default_keys = DEFAULT_SHORTCUTS.get(action, [])
        self._shortcuts[action] = default_keys.copy()
        self._shortcut_buttons[action].set_key_names(default_keys)
        self._save_shortcuts()

    def _on_reset_all(self, *_args) -> None:
        """Reset all shortcuts to defaults."""
        self._shortcuts = {k: v.copy() for k, v in DEFAULT_SHORTCUTS.items()}
        for action, btn in self._shortcut_buttons.items():
            btn.set_key_names(DEFAULT_SHORTCUTS.get(action, []))
        self._save_shortcuts()


def load_shortcuts_from_settings(settings: Gio.Settings) -> dict[int, str]:
    """Load keyboard shortcuts and return a mapping of Gdk keyval -> ADB keycode.

    This function is used by MainWindow to get the current shortcut configuration.
    """
    shortcuts = _load_shortcuts_dict(settings)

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


def get_focus_keyboard_keys(settings: Gio.Settings) -> list[int]:
    """Get the Gdk keyvals for the focus-keyboard action."""
    shortcuts = _load_shortcuts_dict(settings)
    keyvals = []
    for key_name in shortcuts.get("focus-keyboard", []):
        keyval = gdk_name_to_keyval(key_name)
        if keyval is not None:
            keyvals.append(keyval)
    return keyvals


def get_search_keys(settings: Gio.Settings) -> list[int]:
    """Get the Gdk keyvals for the search action."""
    shortcuts = _load_shortcuts_dict(settings)
    keyvals = []
    for key_name in shortcuts.get("search", []):
        keyval = gdk_name_to_keyval(key_name)
        if keyval is not None:
            keyvals.append(keyval)
    return keyvals


def get_notifications_keys(settings: Gio.Settings) -> list[int]:
    """Get the Gdk keyvals for the notifications action."""
    shortcuts = _load_shortcuts_dict(settings)
    keyvals = []
    for key_name in shortcuts.get("notifications", []):
        keyval = gdk_name_to_keyval(key_name)
        if keyval is not None:
            keyvals.append(keyval)
    return keyvals


def get_action_tooltip(action: str, settings: Gio.Settings) -> str:
    """Get tooltip text showing the current shortcut for an action."""
    shortcuts = _load_shortcuts_dict(settings)
    return format_shortcuts(action, shortcuts.get(action, []))
