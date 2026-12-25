"""
Link dialog: asks for a web address to open on the TV.
"""

from __future__ import annotations

from typing import Callable
from urllib.parse import urlsplit

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402


def web_address(text: str) -> str | None:
    """The text if it is a complete web address, otherwise None."""
    text = text.strip()
    try:
        parts = urlsplit(text)
        valid = parts.scheme.lower() in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return None
    return text if valid and text.isprintable() and " " not in text else None


class LinkDialog(Adw.AlertDialog):
    """Asks for a web address; suggests the one in the clipboard."""

    def __init__(self, on_open: Callable[[str], None]) -> None:
        super().__init__(
            heading=_("Open Link on TV"),
            body=_("The TV opens the link in a matching app, such as YouTube, or in a browser."),
        )
        self._on_open = on_open

        self._entry = Gtk.Entry(
            placeholder_text="https://",
            input_purpose=Gtk.InputPurpose.URL,
            activates_default=True,
        )
        self._entry.connect("changed", self._on_changed)
        tip = Gtk.Label(
            label=_("Tip: press Ctrl+V in the main window to open a copied link right away."),
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        tip.add_css_class("caption")
        tip.add_css_class("dim-label")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.append(self._entry)
        content.append(tip)
        self.set_extra_child(content)

        self.add_response("cancel", _("Cancel"))
        self.add_response("open", _("Open"))
        self.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        self.set_response_enabled("open", False)
        self.set_default_response("open")
        self.set_close_response("cancel")
        self.connect("response", self._on_response)
        self.set_focus(self._entry)

        Gdk.Display.get_default().get_clipboard().read_text_async(None, self._on_clipboard_read)

    def _on_clipboard_read(self, clipboard: Gdk.Clipboard, result: Gio.AsyncResult) -> None:
        try:
            address = web_address(clipboard.read_text_finish(result) or "")
        except GLib.Error:
            return  # no text in the clipboard
        if address and not self._entry.get_text():
            self._entry.set_text(address)
            self._entry.select_region(0, -1)

    def _on_changed(self, *_args) -> None:
        self.set_response_enabled("open", web_address(self._entry.get_text()) is not None)

    def _on_response(self, _dialog: Adw.AlertDialog, response: str) -> None:
        address = web_address(self._entry.get_text())
        if response == "open" and address:
            self._on_open(address)
