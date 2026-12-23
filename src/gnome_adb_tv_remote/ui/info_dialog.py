"""
Setup Instructions Dialog.

This module provides the InfoDialog class, which displays instructions
on how to prepare an Android TV for connection and provides a link to
the project's GitHub repository.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from .. import __version__  # noqa: E402


class InfoDialog(Adw.Window):
    """A modal dialog showing setup instructions for Android TV."""

    def __init__(self, parent: Gtk.Window) -> None:
        super().__init__(
            transient_for=parent,
            modal=True,
            title=_("How to Setup"),
            default_width=450,
            default_height=550,
        )

        self._build_ui()

        self.connect("close-request", self._on_close_request)

        # Add keyboard controller for Escape key
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)

    def _on_close_request(self, *_args) -> bool:
        """Hide the window instead of destroying it."""
        self.hide()
        return True

    def _on_key_pressed(self, _controller: Gtk.EventControllerKey, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        """Handle keyboard shortcuts in the dialog."""
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _on_about_clicked(self, *_args) -> None:
        about = Adw.AboutDialog(
            application_name="TV Remote",
            application_icon="io.github.erenseymen.android-tv-remote",
            version=__version__,
            developer_name="Eren Seymen",
            license_type=Gtk.License.GPL_3_0,
            website="https://github.com/erenseymen/android-tv-remote",
            issue_url="https://github.com/erenseymen/android-tv-remote/issues",
        )
        about.present(self)

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()
        self.set_content(toolbar_view)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)

        about_btn = Gtk.Button(label=_("About"))
        about_btn.connect("clicked", self._on_about_clicked)
        header.pack_end(about_btn)

        # Content
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        content.set_margin_top(24)
        content.set_margin_bottom(24)
        content.set_margin_start(24)
        content.set_margin_end(24)

        # Quick setup: PIN pairing (no developer options needed)
        pin_group = Adw.PreferencesGroup(
            title=_("Quick Setup (PIN Pairing)"),
            description=_("Works with most Android TV and Google TV devices without developer options.")
        )
        pin_steps = [
            (_("1. Same Network"), _("Make sure your TV and this computer are on the same network.")),
            (_("2. Connect"), _("Open 'Manage devices', scan the network and click Connect on your TV.")),
            (_("3. Enter the Code"), _("Type the 6-character code shown on the TV screen. Pairing is only needed once.")),
        ]
        for step_title, step_desc in pin_steps:
            row = Adw.ActionRow(title=step_title, subtitle=step_desc)
            row.set_subtitle_lines(0)
            pin_group.add(row)
        content.append(pin_group)

        # Advanced setup: ADB (more features)
        instructions_group = Adw.PreferencesGroup(
            title=_("Advanced Setup (ADB)"),
            description=_("PIN pairing is enough for remote control. ADB adds now-playing info, device details and low-latency input via scrcpy. Used automatically when port 5555 is open. Switch between ADB and PIN pairing any time in 'Manage devices'.")
        )
        
        setup_steps = [
            (_("1. Enable Developer Options"), _("Go to Settings > Device Preferences > About. Find 'Build' and click it 7 times until developer mode is enabled.")),
            (_("2. Enable ADB Debugging"), _("Go to Settings > Device Preferences > Developer Options. Enable 'USB debugging' or 'Wireless debugging'.")),
            (_("3. Enable Network Port"), _("Ensure the TV is listening on port 5555. Some devices may require connecting via USB first and running 'adb tcpip 5555'.")),
            (_("4. Authorize Connection"), _("When you try to connect from this app, look at your TV screen and 'Always allow' the connection request."))
        ]

        for step_title, step_desc in setup_steps:
            row = Adw.ActionRow(title=step_title, subtitle=step_desc)
            row.set_subtitle_lines(0)  # Unlimited lines for subtitle
            instructions_group.add(row)
        
        content.append(instructions_group)

        # GitHub Link Section
        link_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        link_box.set_valign(Gtk.Align.END)
        link_box.set_vexpand(True)
        
        github_label = Gtk.Label(
            label=_("For more information, source code, and updates, visit the project page on GitHub:"),
            wrap=True,
            justify=Gtk.Justification.CENTER
        )
        github_label.add_css_class("dim-label")
        link_box.append(github_label)

        github_btn = Gtk.LinkButton(
            uri="https://github.com/erenseymen/android-tv-remote",
            label="github.com/erenseymen/android-tv-remote"
        )
        link_box.append(github_btn)
        
        content.append(link_box)

        # Use a ScrolledWindow to ensure content is accessible on smaller screens
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_child(content)
        scrolled.set_propagate_natural_height(True)
        toolbar_view.set_content(scrolled)
