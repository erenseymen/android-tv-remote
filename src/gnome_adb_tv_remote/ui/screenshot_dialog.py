"""
Screenshot dialog: captures the TV's screen, to copy it or save it to a file.

Needs an ADB connection.
"""

from __future__ import annotations

import logging
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from ..core.adb_client import AdbTcpClient  # noqa: E402

logger = logging.getLogger(__name__)


class ScreenshotDialog(Adw.Dialog):
    """Shows a screenshot of the TV, taken when the dialog opens."""

    def __init__(self, adb: AdbTcpClient) -> None:
        super().__init__(title=_("TV Screenshot"), content_width=640, content_height=460)
        self._adb = adb
        self._png: GLib.Bytes | None = None
        self._texture: Gdk.Texture | None = None
        self._build_ui()
        self._capture()

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()
        self.set_child(toolbar_view)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)
        self._retake_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Take again"))
        self._retake_btn.connect("clicked", lambda *_: self._capture())
        header.pack_start(self._retake_btn)

        self._stack = Gtk.Stack(vexpand=True)
        self._stack.add_named(
            Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                        width_request=32, height_request=32),
            "loading",
        )
        self._picture = Gtk.Picture(margin_start=12, margin_end=12)
        self._stack.add_named(self._picture, "picture")
        self._stack.add_named(
            Adw.StatusPage(title=_("Couldn't Take a Screenshot"), icon_name="video-display-symbolic"), "error"
        )
        self._toasts = Adw.ToastOverlay(child=self._stack)
        toolbar_view.set_content(self._toasts)

        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for side in ("top", "bottom", "start", "end"):
            getattr(bottom, f"set_margin_{side}")(12)
        note = Gtk.Label(label=_("Playing video usually appears black; menus and apps are captured."), wrap=True)
        note.add_css_class("dim-label")
        note.add_css_class("caption")
        bottom.append(note)
        buttons = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        self._copy_btn = Gtk.Button(label=_("Copy"))
        self._copy_btn.connect("clicked", self._on_copy)
        self._save_btn = Gtk.Button(label=_("Save…"))
        self._save_btn.add_css_class("suggested-action")
        self._save_btn.connect("clicked", self._on_save)
        buttons.append(self._copy_btn)
        buttons.append(self._save_btn)
        bottom.append(buttons)
        toolbar_view.add_bottom_bar(bottom)

    def _set_state(self, page: str) -> None:
        self._stack.set_visible_child_name(page)
        self._retake_btn.set_sensitive(page != "loading")
        self._copy_btn.set_sensitive(page == "picture")
        self._save_btn.set_sensitive(page == "picture")

    def _capture(self) -> None:
        self._set_state("loading")

        def worker() -> None:
            try:
                png = GLib.Bytes.new(self._adb.take_screenshot())
                texture = Gdk.Texture.new_from_bytes(png)
            except Exception as e:
                logger.warning(f"Screenshot failed: {e}")
                GLib.idle_add(self._set_state, "error")
                return
            GLib.idle_add(self._show, png, texture)

        threading.Thread(target=worker, name="screenshot", daemon=True).start()

    def _show(self, png: GLib.Bytes, texture: Gdk.Texture) -> bool:
        self._png, self._texture = png, texture
        self._picture.set_paintable(texture)
        self._set_state("picture")
        return False

    def _toast(self, text: str) -> None:
        self._toasts.add_toast(Adw.Toast(title=text))

    def _on_copy(self, *_args) -> None:
        # Not the texture: GTK offers no image formats to other apps for its Python type (Gdk.MemoryTexture)
        self.get_clipboard().set_content(Gdk.ContentProvider.new_for_bytes("image/png", self._png))
        self._toast(_("Copied to the clipboard"))

    def _on_save(self, *_args) -> None:
        png = self._png  # retaking must not change what is being saved
        name = GLib.DateTime.new_now_local().format("TV Screenshot %Y-%m-%d %H-%M-%S.png")
        dialog = Gtk.FileDialog(title=_("Save Screenshot"), initial_name=name)

        def on_written(file: Gio.File, result: Gio.AsyncResult) -> None:
            try:
                file.replace_contents_finish(result)
                self._toast(_("Screenshot saved"))
            except GLib.Error as e:
                logger.error(f"Saving the screenshot failed: {e.message}")
                self._toast(_("Could not save the screenshot"))

        def on_chosen(_dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                file = dialog.save_finish(result)
            except GLib.Error:
                return  # cancelled
            file.replace_contents_bytes_async(
                png, None, False, Gio.FileCreateFlags.REPLACE_DESTINATION, None, on_written
            )

        dialog.save(self.get_root(), None, on_chosen)
