"""
Apps dialog: lists the apps on the TV and opens one.

Needs an ADB connection.
"""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from ..core.tv_apps import TvApp  # noqa: E402


def _search_key(text: str) -> str:
    """Text to compare in searches: ignores case, also of the Turkish i's."""
    return text.replace("İ", "i").replace("ı", "i").casefold()


def match_rank(app: TvApp, query: str) -> int | None:
    """How well an app matches the search, 0 being the best; None if it doesn't."""
    query = _search_key(query.strip())
    name = _search_key(app.name)
    if name.startswith(query):
        return 0
    if f" {query}" in name:
        return 1  # the start of another word
    if query in name:
        return 2
    return 3 if query in app.package.lower() else None


class AppsDialog(Adw.Dialog):
    """A searchable list of the TV's apps.

    Shows the known apps right away; the main window asks the TV and reports the result.
    """

    def __init__(
        self,
        apps: list[TvApp],
        *,
        pinned: list[str],
        on_pinned_changed: Callable[[list[str]], None],
        on_reload: Callable[[], None],
        on_chosen: Callable[[TvApp], None],
    ) -> None:
        """
        Args:
            apps: The apps known so far; may be empty.
            pinned: Packages of the apps to show at the top, in this order.
            on_pinned_changed: Called with the new pinned packages.
            on_reload: Called to ask the TV again.
            on_chosen: Called with the app to open.
        """
        super().__init__(title=_("Open App on TV"), content_width=420, content_height=560)
        self._pinned = list(pinned)
        self._on_pinned_changed = on_pinned_changed
        self._on_reload = on_reload
        self._on_chosen = on_chosen
        self._apps: list[TvApp] = []  # as shown
        self._rows: dict[TvApp, Adw.ActionRow] = {}
        self._build_ui()
        if apps:
            self._show(apps)

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()
        self._toast_overlay = Adw.ToastOverlay(child=toolbar_view)
        self.set_child(self._toast_overlay)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)
        self._reload_btn = Gtk.Button(tooltip_text=_("Reload"))
        self._set_loading(False)
        self._reload_btn.connect("clicked", lambda *_: self._on_reload())
        header.pack_start(self._reload_btn)

        self._search = Gtk.SearchEntry(
            placeholder_text=_("Search apps"), margin_start=12, margin_end=12, margin_bottom=6
        )
        # Not "search-changed": its delay would let Enter open an app of the previous search
        self._search.connect("changed", lambda *_: self._on_search_changed())
        self._search.connect("activate", self._on_search_activated)
        self._search.connect("stop-search", lambda *_: self.close())
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_search_key_pressed)
        self._search.add_controller(keys)
        toolbar_view.add_top_bar(self._search)

        self._stack = Gtk.Stack(vexpand=True)
        self._stack.add_named(
            Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                        width_request=32, height_request=32),
            "loading",
        )
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, valign=Gtk.Align.START)
        self._list.add_css_class("boxed-list")
        for side in ("top", "bottom", "start", "end"):
            getattr(self._list, f"set_margin_{side}")(12)
        self._list.set_filter_func(self._matches)
        self._list.set_sort_func(self._compare)
        self._list.connect("row-activated", self._on_row_activated)
        self._scroller = Gtk.ScrolledWindow(child=self._list, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._stack.add_named(self._scroller, "list")
        self._stack.add_named(
            Adw.StatusPage(title=_("No Apps Found"), icon_name="system-search-symbolic"), "empty"
        )
        self._stack.add_named(
            Adw.StatusPage(title=_("Couldn't List the Apps"), icon_name="video-display-symbolic"), "error"
        )
        toolbar_view.set_content(self._stack)
        self.set_focus(self._search)

    def _set_loading(self, loading: bool) -> None:
        """Show a spinner in the reload button while the TV is being asked."""
        self._reload_btn.set_sensitive(not loading)
        if loading:
            self._reload_btn.set_child(Gtk.Spinner(spinning=True))
        else:
            self._reload_btn.set_icon_name("view-refresh-symbolic")

    def show_loading(self) -> None:
        """The TV is being asked; the apps already shown stay usable meanwhile."""
        self._set_loading(True)
        if not self._apps:
            self._stack.set_visible_child_name("loading")

    def show_error(self) -> None:
        self._set_loading(False)
        if self._apps:
            self._toast_overlay.add_toast(Adw.Toast(title=_("Couldn't update the list of apps")))
        else:
            self._stack.set_visible_child_name("error")

    def show_apps(self, apps: list[TvApp]) -> None:
        """Show what the TV has reported."""
        self._set_loading(False)
        if apps != self._apps:
            self._show(apps)

    def _show(self, apps: list[TvApp]) -> None:
        """Show these apps; rows that don't change stay, and so do the focus and the scroll position."""
        for app in set(self._apps) - set(apps):
            self._list.remove(self._rows.pop(app))
        for app in apps:
            if app not in self._rows:
                self._rows[app] = self._create_row(app)
                self._list.append(self._rows[app])  # the list sorts it in
        self._apps = apps
        matches = self._matching_rows()
        self._stack.set_visible_child_name("list" if matches else "empty")
        if matches and self._list.get_selected_row() not in matches:
            self._list.select_row(matches[0])

    def _create_row(self, app: TvApp) -> Adw.ActionRow:
        row = Adw.ActionRow(title=app.name, use_markup=False, activatable=True)
        if app.name != app.package:
            row.set_subtitle(app.package)
        row.app = app
        pin_btn = Gtk.ToggleButton(
            icon_name="view-pin-symbolic",
            active=app.package in self._pinned,
            valign=Gtk.Align.CENTER,
            focus_on_click=False,  # keep typing in the search
        )
        pin_btn.add_css_class("flat")
        pin_btn.add_css_class("circular")
        self._update_pin_button(pin_btn)
        pin_btn.connect("toggled", self._on_pin_toggled, app)
        row.add_suffix(pin_btn)
        return row

    @staticmethod
    def _update_pin_button(button: Gtk.ToggleButton) -> None:
        pinned = button.get_active()
        button.set_tooltip_text(_("Unpin") if pinned else _("Pin to Top"))
        if pinned:
            button.remove_css_class("dim-label")
        else:
            button.add_css_class("dim-label")

    def _on_pin_toggled(self, button: Gtk.ToggleButton, app: TvApp) -> None:
        self._update_pin_button(button)
        self._pinned = [package for package in self._pinned if package != app.package]
        if button.get_active():
            self._pinned.append(app.package)
        self._list.invalidate_sort()
        self._on_pinned_changed(list(self._pinned))

    def _matches(self, row: Adw.ActionRow) -> bool:
        return match_rank(row.app, self._search.get_text()) is not None

    def _compare(self, row: Adw.ActionRow, other: Adw.ActionRow, *_args) -> int:
        """Sort by how well the apps match the search, then the pinned ones first, then by name."""
        def key(app: TvApp) -> tuple:
            rank = match_rank(app, self._search.get_text())
            pin = self._pinned.index(app.package) if app.package in self._pinned else len(self._pinned)
            return (4 if rank is None else rank, pin, app.name.casefold(), app.component)

        return (key(row.app) > key(other.app)) - (key(row.app) < key(other.app))

    def _matching_rows(self) -> list[Adw.ActionRow]:
        """The rows on show, from top to bottom."""
        rows = (self._list.get_row_at_index(index) for index in range(len(self._rows)))
        return [row for row in rows if self._matches(row)]

    def _on_search_changed(self) -> None:
        """Show the matches with the best one selected."""
        self._list.invalidate_sort()
        self._list.invalidate_filter()
        if not self._apps:
            return  # still loading, or failed
        matches = self._matching_rows()
        self._stack.set_visible_child_name("list" if matches else "empty")
        if matches:
            self._list.select_row(matches[0])
            self._scroller.get_vadjustment().set_value(0)

    def _on_search_key_pressed(self, _controller, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        """Move the selection with Up and Down while typing."""
        step = {Gdk.KEY_Up: -1, Gdk.KEY_KP_Up: -1, Gdk.KEY_Down: 1, Gdk.KEY_KP_Down: 1}.get(keyval)
        matches = self._matching_rows()
        selected = self._list.get_selected_row()
        if not step or state & Gtk.accelerator_get_default_mod_mask() or selected not in matches:
            return False
        row = matches[max(0, min(matches.index(selected) + step, len(matches) - 1))]
        self._list.select_row(row)
        found, bounds = row.compute_bounds(self._list)
        if found:
            margin = self._list.get_margin_top()
            top = bounds.get_y() + margin
            self._scroller.get_vadjustment().clamp_page(top - margin, top + bounds.get_height() + margin)
        return True

    def _on_search_activated(self, *_args) -> None:
        row = self._list.get_selected_row()
        if row in self._matching_rows():
            self._on_row_activated(self._list, row)

    def _on_row_activated(self, _list: Gtk.ListBox, row: Adw.ActionRow) -> None:
        self.close()
        self._on_chosen(row.app)
