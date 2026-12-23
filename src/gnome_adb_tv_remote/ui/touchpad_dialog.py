"""
Touchpad: controls a mouse pointer on the TV.

The TV sees a USB mouse (created through scrcpy-server), which is plugged in
while a touchpad is attached to the connection. Needs an ADB connection.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from ..core.scrcpy_controller import ScrcpyServerController  # noqa: E402

_POINTER_SPEED = 2.0  # TV pixels per pixel dragged here
_TAP_DISTANCE = 4  # a shorter drag counts as a click
_FLUSH_INTERVAL_MS = 16
_MAX_STEP = 127  # largest value in one mouse report


def _take(value: float) -> tuple[int, float]:
    """Split off what fits in one mouse report; returns (step, rest)."""
    step = max(-_MAX_STEP, min(_MAX_STEP, int(value)))
    return step, value - step


class Touchpad(Adw.Bin):
    """Drag to move the pointer, click to click, scroll to scroll."""

    def __init__(self) -> None:
        super().__init__()
        self._scrcpy: ScrcpyServerController | None = None
        # Motion not sent yet. It is merged into one report while the TV is
        # still busy with the previous one, so the pointer never lags behind.
        self._dx = self._dy = 0.0
        self._scroll_x = self._scroll_y = 0.0
        self._flush_timer_id: int | None = None
        self._drag_x = self._drag_y = 0.0
        self._dragged = False

        pad = Gtk.Label(
            label=_("Drag to move the pointer\nClick to select · Right-click to go back\nScroll to scroll"),
            justify=Gtk.Justification.CENTER,
            hexpand=True,
            vexpand=True,
        )
        pad.add_css_class("card")
        pad.add_css_class("dim-label")
        self.set_child(pad)

        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        pad.add_controller(drag)

        back = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        back.connect("pressed", self._on_back_pressed)
        pad.add_controller(back)

        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self._on_scroll)
        pad.add_controller(scroll)

    def attach(self, scrcpy: ScrcpyServerController | None) -> None:
        """Control the TV behind this connection, or none."""
        if scrcpy is self._scrcpy:
            return
        if self._flush_timer_id is not None:
            GLib.source_remove(self._flush_timer_id)
            self._flush_timer_id = None
        self._dx = self._dy = self._scroll_x = self._scroll_y = 0.0
        if self._scrcpy:
            self._scrcpy.close_mouse()
        self._scrcpy = scrcpy
        if scrcpy:
            scrcpy.open_mouse()

    def _on_back_pressed(self, *_args) -> None:
        if self._scrcpy:
            self._scrcpy.send_keycode("KEYCODE_BACK")

    def _on_drag_begin(self, *_args) -> None:
        self._drag_x = self._drag_y = 0.0
        self._dragged = False

    def _on_drag_update(self, _gesture, x: float, y: float) -> None:
        if not self._dragged and max(abs(x), abs(y)) < _TAP_DISTANCE:
            return
        self._dragged = True
        self._dx += (x - self._drag_x) * _POINTER_SPEED
        self._dy += (y - self._drag_y) * _POINTER_SPEED
        self._drag_x, self._drag_y = x, y
        self._schedule_flush()

    def _on_drag_end(self, *_args) -> None:
        if self._scrcpy and not self._dragged:
            self._scrcpy.send_mouse(pressed=True)
            self._scrcpy.send_mouse(pressed=False)

    def _on_scroll(self, _controller, dx: float, dy: float) -> bool:
        self._scroll_x += dx
        self._scroll_y -= dy  # a mouse wheel counts upwards
        self._schedule_flush()
        return True

    def _schedule_flush(self) -> None:
        if self._flush_timer_id is None and self._flush():
            self._flush_timer_id = GLib.timeout_add(_FLUSH_INTERVAL_MS, self._on_flush_timer)

    def _on_flush_timer(self) -> bool:
        if self._flush():
            return True
        self._flush_timer_id = None
        return False

    def _flush(self) -> bool:
        """Send the pending motion if the TV is ready; returns whether some is left."""
        if not self._scrcpy:
            return False
        if not self._scrcpy.busy:
            dx, self._dx = _take(self._dx)
            dy, self._dy = _take(self._dy)
            hscroll, self._scroll_x = _take(self._scroll_x)
            vscroll, self._scroll_y = _take(self._scroll_y)
            if dx or dy or hscroll or vscroll:
                self._scrcpy.send_mouse(dx, dy, hscroll=hscroll, vscroll=vscroll)
        return any(abs(v) >= 1 for v in (self._dx, self._dy, self._scroll_x, self._scroll_y))


class TouchpadDialog(Adw.Window):
    """A touchpad in a window of its own."""

    def __init__(self, parent: Gtk.Window, scrcpy: ScrcpyServerController) -> None:
        super().__init__(
            transient_for=parent,
            title=_("Touchpad"),
            default_width=420,
            default_height=340,
        )
        toolbar_view = Adw.ToolbarView()
        self.set_content(toolbar_view)
        toolbar_view.add_top_bar(Adw.HeaderBar())

        self._touchpad = Touchpad()
        self._touchpad.set_margin_top(12)
        self._touchpad.set_margin_bottom(12)
        self._touchpad.set_margin_start(12)
        self._touchpad.set_margin_end(12)
        toolbar_view.set_content(self._touchpad)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key_pressed)
        self.add_controller(keys)

        self.connect("close-request", self._on_close_request)
        self._touchpad.attach(scrcpy)

    def _on_key_pressed(self, _controller, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def _on_close_request(self, *_args) -> bool:
        self._touchpad.attach(None)
        return False
