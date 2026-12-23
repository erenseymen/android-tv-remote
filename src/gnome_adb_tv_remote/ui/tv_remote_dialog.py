"""
TV Remote Dialog for controlling external TV device.

This module provides the TvRemoteDialog class, a modal dialog that displays
a d-pad interface for controlling a separate TV device when the Input button
is used with an external TV IP configured. Uses scrcpy for fast command delivery.
"""

from __future__ import annotations

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .preferences_dialog import (  # noqa: E402
    ACTION_LABELS,
    _load_shortcuts_dict,
    gdk_name_to_keyval,
    get_action_tooltip,
)
from .ui_utils import create_icon, flash_button  # noqa: E402
from ..core.adb_client import DeviceInfo  # noqa: E402
from ..core.i18n import _  # noqa: E402

logger = logging.getLogger(__name__)

# CSS for compact button layout
BUTTON_CSS = """
button.tv-remote-button {
    padding: 16px;
    min-width: 110px;
    min-height: 110px;
}

button.tv-remote-button image {
    -gtk-icon-style: symbolic;
}
"""

# Keycodes that can be sent to the TV from this dialog, with their shortcut actions
KEYCODE_ACTIONS = {
    "KEYCODE_DPAD_UP": "dpad-up",
    "KEYCODE_DPAD_DOWN": "dpad-down",
    "KEYCODE_DPAD_LEFT": "dpad-left",
    "KEYCODE_DPAD_RIGHT": "dpad-right",
    "KEYCODE_DPAD_CENTER": "dpad-center",
    "KEYCODE_VOLUME_DOWN": "volume-down",
    "KEYCODE_VOLUME_MUTE": "volume-mute",
    "KEYCODE_VOLUME_UP": "volume-up",
}


class TvRemoteDialog(Adw.Window):
    """Modal dialog for controlling external TV device with d-pad via scrcpy."""

    def __init__(self, parent: Gtk.Window, tv_ip: str, settings: Gio.Settings, tv_scrcpy=None, tv_device_info: DeviceInfo | None = None) -> None:
        super().__init__(
            transient_for=parent,
            modal=True,
            title="TV Remote",
            default_width=280,
            default_height=280,
        )
        
        self._tv_ip = tv_ip
        self._settings = settings
        self._tv_scrcpy = tv_scrcpy  # ScrcpyServerController for fast commands
        self._tv_device_info = tv_device_info  # Device info for display
        self._key_map: dict[int, str] = {}
        self._title_widget: Adw.WindowTitle | None = None
        self._selection_made = False  # Track if OK/Select was pressed (to avoid re-sending TV_INPUT on close)
        
        self._build_ui()
        self._load_shortcuts()
        
        # Send Input command immediately via scrcpy
        if self._tv_scrcpy and self._tv_scrcpy.connected:
            self._send_input_command_to_tv()
        
        # Add keyboard controller for shortcuts and Escape
        key_controller = Gtk.EventControllerKey()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)
        
        self.connect("close-request", self._on_close_request)

    def _on_close_request(self, *_args) -> bool:
        """Send Input command and close the dialog."""
        # Only send Input command to TV if no selection was made
        # (If user selected an input, the menu is already closed - don't reopen it!)
        if not self._selection_made:
            self._send_input_command_to_tv()
        self.hide()
        return True

    def _on_key_pressed(self, _controller: Gtk.EventControllerKey, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        """Handle keyboard shortcuts for d-pad, Escape, and Back keys."""
        # Escape closes the dialog (Input signal will be sent in _on_close_request)
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        
        # Check for Back key (Q) - closes the dialog (Input signal will be sent in _on_close_request)
        shortcuts = _load_shortcuts_dict(self._settings)
        back_keys = shortcuts.get("back", [])
        for key_name in back_keys:
            keyval_back = gdk_name_to_keyval(key_name)
            if keyval_back and (keyval == keyval_back or Gdk.keyval_to_lower(keyval) == keyval_back):
                self.close()
                return True
        
        # Handle d-pad and volume shortcuts
        lower_keyval = Gdk.keyval_to_lower(keyval)
        keycode = self._key_map.get(keyval) or self._key_map.get(lower_keyval)
        
        if keycode:
            # If OK/Select (KEYCODE_DPAD_CENTER), close dialog after sending command
            if keycode == "KEYCODE_DPAD_CENTER":
                # Mark that a selection was made (so we don't re-send TV_INPUT on close)
                self._selection_made = True
                # Flash the button
                self._flash_button(keycode)
                # Send command to TV
                self._send_keycode_to_tv(keycode)
                # Close dialog after a short delay
                GLib.timeout_add(100, lambda: self.close() or False)
                return True
            
            # Flash the button
            self._flash_button(keycode)
            # Send command to TV
            self._send_keycode_to_tv(keycode)
            return True
        
        return False

    def _load_shortcuts(self) -> None:
        """Load the d-pad and volume keyboard shortcuts from settings."""
        shortcuts = _load_shortcuts_dict(self._settings)
        self._key_map = {}
        for keycode, action in KEYCODE_ACTIONS.items():
            for key_name in shortcuts.get(action, []):
                keyval = gdk_name_to_keyval(key_name)
                if keyval is not None:
                    self._key_map[keyval] = keycode

    def _update_button_tooltips(self) -> None:
        """Update button tooltips with keyboard shortcuts."""
        for keycode, button in self._keycode_buttons.items():
            action = KEYCODE_ACTIONS[keycode]
            label = _(ACTION_LABELS[action])
            shortcut_text = get_action_tooltip(action, self._settings)
            button.set_tooltip_text(f"{label}: {shortcut_text}" if shortcut_text else label)

    def _send_input_command_to_tv(self) -> None:
        """Send KEYCODE_TV_INPUT command to TV device via scrcpy."""
        if not self._tv_scrcpy or not self._tv_scrcpy.connected:
            return
        
        try:
            self._tv_scrcpy.send_keycode("KEYCODE_TV_INPUT")
        except Exception as e:
            logger.error(f"Failed to send Input command via scrcpy: {e}")

    def _send_keycode_to_tv(self, keycode: str) -> None:
        """Send keycode to TV device via scrcpy."""
        if not self._tv_scrcpy or not self._tv_scrcpy.connected:
            return
        
        try:
            self._tv_scrcpy.send_keycode(keycode)
        except Exception as e:
            logger.error(f"Failed to send keycode {keycode} via scrcpy: {e}")

    def _flash_button(self, keycode: str) -> None:
        """Flash the button corresponding to the keycode."""
        btn = self._keycode_buttons.get(keycode)
        if not btn:
            return
        flash_button(btn)

    def _build_ui(self) -> None:
        """Build the dialog UI."""
        toolbar_view = Adw.ToolbarView()
        self.set_content(toolbar_view)

        header = Adw.HeaderBar()
        # Show manufacturer + model if available, otherwise show IP
        if self._tv_device_info:
            subtitle = f"{self._tv_device_info.manufacturer} {self._tv_device_info.model}"
        else:
            subtitle = self._tv_ip
        self._title_widget = Adw.WindowTitle(title="TV Remote", subtitle=subtitle)
        header.set_title_widget(self._title_widget)
        toolbar_view.add_top_bar(header)

        # Apply CSS
        css_provider = Gtk.CssProvider()
        css_provider.load_from_data(BUTTON_CSS.encode())
        self.get_style_context().add_provider(css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        # Content
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(12)
        content.set_margin_bottom(12)
        content.set_margin_start(12)
        content.set_margin_end(12)
        content.set_valign(Gtk.Align.CENTER)
        content.set_halign(Gtk.Align.CENTER)

        # D-pad grid
        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        grid.set_column_homogeneous(True)
        grid.set_row_homogeneous(True)
        grid.set_halign(Gtk.Align.CENTER)
        grid.set_valign(Gtk.Align.CENTER)

        # Map to store keycode -> button
        self._keycode_buttons: dict[str, Gtk.Button] = {}

        # D-pad buttons
        self._add_key_button(_("Up"), "KEYCODE_DPAD_UP", 1, 0, grid, icon_name="keyboard_arrow_up-symbolic.svg")
        self._add_key_button(_("Left"), "KEYCODE_DPAD_LEFT", 0, 1, grid, icon_name="keyboard_arrow_left-symbolic.svg")
        self._add_key_button(_("Enter"), "KEYCODE_DPAD_CENTER", 1, 1, grid, icon_name="fiber_manual_record-symbolic.svg")
        self._add_key_button(_("Right"), "KEYCODE_DPAD_RIGHT", 2, 1, grid, icon_name="keyboard_arrow_right-symbolic.svg")
        self._add_key_button(_("Down"), "KEYCODE_DPAD_DOWN", 1, 2, grid, icon_name="keyboard_arrow_down-symbolic.svg")

        content.append(grid)

        # Volume of the TV
        volume_row = Gtk.Box(spacing=8, homogeneous=True)
        for keycode, icon_name in (
            ("KEYCODE_VOLUME_DOWN", "audio-volume-low-symbolic"),
            ("KEYCODE_VOLUME_MUTE", "audio-volume-muted-symbolic"),
            ("KEYCODE_VOLUME_UP", "audio-volume-high-symbolic"),
        ):
            btn = Gtk.Button(child=create_icon(icon_name), height_request=48)
            btn.connect("clicked", lambda *_, k=keycode: self._on_button_clicked(k))
            volume_row.append(btn)
            self._keycode_buttons[keycode] = btn
        content.append(volume_row)

        toolbar_view.set_content(content)
        
        # Update tooltips after buttons are created
        self._update_button_tooltips()

    def _add_key_button(self, label: str, keycode: str, col: int, row: int, grid: Gtk.Grid, icon_name: str | None = None) -> None:
        """Add a key button to the grid."""
        btn = Gtk.Button()
        btn.add_css_class("tv-remote-button")
        btn.set_tooltip_text(label)
        btn.set_hexpand(True)
        btn.set_vexpand(True)
        
        btn.connect("clicked", lambda *_: self._on_button_clicked(keycode))
        
        # Create icon or label
        if icon_name:
            image = create_icon(icon_name, pixel_size=40)
            btn.set_child(image)
        else:
            btn.set_label(label)
        
        grid.attach(btn, col, row, 1, 1)
        self._keycode_buttons[keycode] = btn

    def _on_button_clicked(self, keycode: str) -> None:
        """Handle button click - send keycode and close dialog if OK/Select was pressed."""
        self._send_keycode_to_tv(keycode)
        
        # If OK/Select (KEYCODE_DPAD_CENTER), close dialog after sending command
        if keycode == "KEYCODE_DPAD_CENTER":
            # Mark that a selection was made (so we don't re-send TV_INPUT on close)
            self._selection_made = True
            # Close dialog after a short delay
            GLib.timeout_add(100, lambda: self.close() or False)

