"""
Preferences dialog: general settings and keyboard shortcuts.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from .shortcuts_page import ShortcutsPage  # noqa: E402


class PreferencesDialog(Adw.PreferencesDialog):
    """Preferences dialog: connection, Input button and keyboard shortcuts."""

    def __init__(self, parent: Gtk.Window) -> None:
        super().__init__(title=_("Preferences"), content_width=560, content_height=640)
        self._parent = parent
        self._settings = Gio.Settings.new("io.github.erenseymen.android-tv-remote")
        self.add(self._build_general_page())
        # Has its own search, as the dialog's can't find keys
        self._shortcuts_page = ShortcutsPage(self, self._settings, on_change=parent.reload_shortcuts)
        self.add(self._shortcuts_page)

        shortcut = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        shortcut.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("<Control>f"), Gtk.CallbackAction.new(self._on_find)
        ))
        self.add_controller(shortcut)

    def _on_find(self, *_args) -> bool:
        self.pop_subpage()
        self.set_visible_page(self._shortcuts_page)
        self._shortcuts_page.focus_search()
        return True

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

    def _build_general_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title=_("General"), icon_name="preferences-system-symbolic")

        connection_group = Adw.PreferencesGroup(title=_("Connection"))
        page.add(connection_group)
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
        page.add(tv_group)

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
        return page
