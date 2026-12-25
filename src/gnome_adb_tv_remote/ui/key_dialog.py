"""
Asks for the key of a shortcut, and shows keys as keycaps.
"""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from .saved_apps import app_name  # noqa: E402
from .shortcuts import (  # noqa: E402
    ACTION_LABELS,
    all_key_names,
    app_package,
    find_action,
    get_key_display_name,
)

_CSS = """
.keycap {
    min-width: 14px;
    padding: 2px 8px;
    border-radius: 6px;
    font-size: 0.9em;
    background-color: color-mix(in srgb, currentColor 8%, transparent);
    box-shadow: inset 0 -2px color-mix(in srgb, currentColor 12%, transparent);
}
.keycap.found {
    background-color: var(--accent-bg-color);
    color: var(--accent-fg-color);
}
"""

# The main window ignores keys pressed together with one of these
_MODIFIERS = (
    Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK
    | Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.META_MASK
)


def add_keycap_css() -> None:
    css_provider = Gtk.CssProvider()
    css_provider.load_from_string(_CSS)
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def create_keycap(text: str) -> Gtk.Label:
    keycap = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    keycap.add_css_class("keycap")
    return keycap


def action_label(settings: Gio.Settings, action: str) -> str:
    """The name of an action, translated, or of the app that it opens."""
    package = app_package(action)
    return app_name(settings, package) if package else _(ACTION_LABELS[action])


def choose_key(
    parent: Gtk.Widget,
    action: str,
    shortcuts: dict[str, list[str]],
    label: Callable[[str], str],
    on_chosen: Callable[[list[str]], None],
    on_remove: Callable[[], None] | None = None,
) -> None:
    """Ask for a key for the action, and whether to take it away from another one.

    Args:
        label: Returns the name of an action.
        on_chosen: Called with all names of a key that the action doesn't have yet.
        on_remove: Called to remove the action's keys; there is no button for it without this.
    """
    def on_key(names: list[str]) -> None:
        used_for = find_action(shortcuts, names)
        if used_for == action:
            return
        if not used_for:
            on_chosen(names)
            return
        dialog = Adw.AlertDialog(
            heading=_("Reassign “{key}”?").format(key=get_key_display_name(names[0])),
            body=_("This key is already used for “{action}”.").format(action=label(used_for)),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("reassign", _("Reassign"))
        dialog.set_close_response("cancel")
        dialog.set_default_response("reassign")
        dialog.set_response_appearance("reassign", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", lambda _d, response: response == "reassign" and on_chosen(names))
        dialog.present(parent)

    _KeyDialog(label(action), on_key, on_remove).present(parent)


class _KeyDialog(Adw.AlertDialog):
    """Waits for a key and passes on all its names."""

    def __init__(
        self, label: str, on_key: Callable[[list[str]], None], on_remove: Callable[[], None] | None
    ) -> None:
        super().__init__(
            heading=_("Press a key for “{action}”").format(action=label),
            body=_("Press Escape to cancel."),
        )
        self._on_key = on_key
        self.add_response("cancel", _("Cancel"))
        self.set_close_response("cancel")
        if on_remove:
            self.add_response("remove", _("Remove"))
            self.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
            self.connect("response::remove", lambda *_: on_remove())

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key_pressed)
        self.add_controller(keys)

    def _on_key_pressed(
        self, controller: Gtk.EventControllerKey, keyval: int, _keycode: int, state: Gdk.ModifierType
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            return False  # closes the dialog
        event = controller.get_current_event()
        if event and event.is_modifier():
            return True
        if state & _MODIFIERS:
            self.set_body(_("This key can't be used. Press another one, without Ctrl, Alt or Super."))
            return True

        names = all_key_names(keyval)
        if names:
            self.close()
            self._on_key(names)
        return True
