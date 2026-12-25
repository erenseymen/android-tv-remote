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
gi.require_version("Graphene", "1.0")
gi.require_version("Pango", "1.0")

from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gtk, Pango  # noqa: E402

from ..core.i18n import _  # noqa: E402
from ..core.tv_apps import TvApp  # noqa: E402
from .key_dialog import add_keycap_css, choose_key, create_keycap  # noqa: E402
from .shortcuts import app_action, set_keys, shortcut_labels  # noqa: E402
from .ui_utils import search_key  # noqa: E402


_CSS = """
button.app-chip { border-radius: 999px; padding: 4px 14px; font-weight: normal; }
button.app-chip.selected { background-color: var(--accent-bg-color); color: var(--accent-fg-color); }
"""

_ARROWS = {  # key: (steps to the right, steps down)
    Gdk.KEY_Up: (0, -1), Gdk.KEY_KP_Up: (0, -1),
    Gdk.KEY_Down: (0, 1), Gdk.KEY_KP_Down: (0, 1),
    Gdk.KEY_Left: (-1, 0), Gdk.KEY_KP_Left: (-1, 0),
    Gdk.KEY_Right: (1, 0), Gdk.KEY_KP_Right: (1, 0),
}


def match_rank(app: TvApp, query: str) -> int | None:
    """How well an app matches the search, 0 being the best; None if it doesn't."""
    query = search_key(query.strip())
    name = search_key(app.name)
    if name.startswith(query):
        return 0
    if f" {query}" in name:
        return 1  # the start of another word
    if query in name:
        return 2
    return 3 if query in app.package.lower() else None


def sort_key(app: TvApp, query: str, pinned: list[str]) -> tuple:
    """Sorts the pinned apps first, then by how well they match the search, then by name.

    Apps of which only the package matches come last, also pinned ones: "com" is in most packages.
    """
    rank = match_rank(app, query)
    if rank is None:
        rank = 4
    pin = pinned.index(app.package) if app.package in pinned else len(pinned)
    return (rank >= 3, pin == len(pinned), rank, pin, app.name.casefold(), app.component)


class AppsDialog(Adw.Dialog):
    """A searchable list of the TV's apps.

    Shows the known apps right away; the main window asks the TV and reports the result.
    The pinned apps are chips above the list; a search looks for them in the list too.
    """

    def __init__(
        self,
        apps: list[TvApp],
        *,
        pinned: list[str],
        on_pinned_changed: Callable[[list[str]], None],
        shortcuts: dict[str, list[str]],
        action_label: Callable[[str], str],
        on_shortcuts_changed: Callable[[dict[str, list[str]]], None],
        on_reload: Callable[[], None],
        on_chosen: Callable[[TvApp], None],
    ) -> None:
        """
        Args:
            apps: The apps known so far; may be empty.
            pinned: Packages of the apps to show at the top, in this order.
            on_pinned_changed: Called with the new pinned packages.
            shortcuts: The keys of all actions, to set those of the apps.
            action_label: Returns the name of an action.
            on_shortcuts_changed: Called with the new shortcuts.
            on_reload: Called to ask the TV again.
            on_chosen: Called with the app to open.
        """
        super().__init__(title=_("Open App on TV"), content_width=420, content_height=560)
        self._pinned = list(pinned)
        self._on_pinned_changed = on_pinned_changed
        self._shortcuts = shortcuts
        self._action_label = action_label
        self._on_shortcuts_changed = on_shortcuts_changed
        self._on_reload = on_reload
        self._on_chosen = on_chosen
        self._apps: list[TvApp] = []  # as shown
        self._rows: dict[TvApp, Adw.ActionRow] = {}
        self._chips: list[Gtk.Button] = []
        self._selected: TvApp | None = None  # what Enter opens: a chip or a row
        self._build_ui()
        self.connect("closed", lambda *_: [chip.menu.unparent() for chip in self._chips])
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
        css = Gtk.CssProvider()
        css.load_from_string(_CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        add_keycap_css()
        self._chip_box = Adw.WrapBox(child_spacing=6, line_spacing=6)
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.BROWSE, valign=Gtk.Align.START)
        self._list.add_css_class("boxed-list")
        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(self._content, f"set_margin_{side}")(12)
        self._content.append(self._chip_box)
        self._content.append(self._list)
        self._list.set_filter_func(self._is_listed)
        self._list.set_sort_func(self._compare)
        self._list.connect("row-selected", self._on_row_selected)
        self._list.connect("row-activated", lambda _list, row: self._choose(row.app))
        self._scroller = Gtk.ScrolledWindow(child=self._content, hscrollbar_policy=Gtk.PolicyType.NEVER)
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
        self._refresh(self._selected)

    def _refresh(self, selected: TvApp | None = None) -> None:
        """Show the apps that match the search, with this one selected if it is among them."""
        self._list.invalidate_sort()
        self._list.invalidate_filter()
        self._update_chips()
        items = self._items()
        self._chip_box.set_visible(not self._searching)
        self._list.set_visible(len(items) > len(self._shown_chips))
        self._stack.set_visible_child_name("list" if items else "empty")
        self._select(next((item for item in items if item.app == selected), items[0] if items else None))

    @property
    def _searching(self) -> bool:
        return bool(self._search.get_text().strip())

    @property
    def _shown_chips(self) -> list[Gtk.Button]:
        return [] if self._searching else self._chips

    def _items(self) -> list[Gtk.Widget]:
        """The chips and rows on show, in order; each has its app as attribute."""
        rows = (self._list.get_row_at_index(index) for index in range(len(self._rows)))
        return [*self._shown_chips, *(row for row in rows if self._is_listed(row))]

    def _select(self, item: Gtk.Widget | None) -> None:
        self._selected = item.app if item else None
        for chip in self._chips:
            if chip is item:
                chip.add_css_class("selected")
            else:
                chip.remove_css_class("selected")
        row = item if isinstance(item, Gtk.ListBoxRow) else None
        if self._list.get_selected_row() is not row:
            self._list.select_row(row)

    def _on_row_selected(self, _list: Gtk.ListBox, row: Adw.ActionRow | None) -> None:
        if row and row.app != self._selected:
            self._select(row)

    def _update_chips(self) -> None:
        """Make a chip for each pinned app that the TV has."""
        by_package = {app.package: app for app in self._apps}
        apps = [by_package[package] for package in self._pinned if package in by_package]
        if apps == [chip.app for chip in self._chips]:
            return
        for chip in self._chips:
            chip.menu.unparent()
            self._chip_box.remove(chip)
        self._chips = [self._create_chip(app) for app in apps]
        for chip in self._chips:
            self._chip_box.append(chip)

    def _create_chip(self, app: TvApp) -> Gtk.Button:
        content = Gtk.Box(spacing=6)
        content.append(Gtk.Label(label=app.name, ellipsize=Pango.EllipsizeMode.END, max_width_chars=30))
        chip = Gtk.Button(
            child=content,
            tooltip_text=_("Right-click to unpin or set a key"),
            focus_on_click=False,  # keep typing in the search
        )
        chip.add_css_class("app-chip")
        chip.app = app
        chip.keycap = create_keycap("")
        content.append(chip.keycap)
        self._update_chip_key(chip)
        chip.connect("clicked", lambda *_: self._choose(app))
        chip.connect("notify::has-focus", lambda *_: chip.has_focus() and self._select(chip))

        unpin = Gio.SimpleAction.new("unpin", None)
        # Later, as this removes the chip together with the menu that is still closing
        unpin.connect("activate", lambda *_: GLib.idle_add(self._unpin_chip, app))
        group = Gio.SimpleActionGroup()
        group.add_action(unpin)
        set_key = Gio.SimpleAction.new("set-key", None)
        set_key.connect("activate", lambda *_: GLib.idle_add(self._choose_chip_key, app))
        group.add_action(set_key)
        chip.insert_action_group("chip", group)
        menu = Gio.Menu()
        menu.append(_("Set Key…"), "chip.set-key")
        menu.append(_("Unpin"), "chip.unpin")
        chip.menu = Gtk.PopoverMenu.new_from_model(menu)
        chip.menu.set_parent(chip)

        def show_menu(gesture: Gtk.Gesture, *_args) -> None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            chip.menu.popup()

        right_click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        right_click.connect("pressed", show_menu)
        chip.add_controller(right_click)
        long_press = Gtk.GestureLongPress(touch_only=True)
        long_press.connect("pressed", show_menu)
        chip.add_controller(long_press)
        # Keyboard users: the Menu key / Shift+F10 opens the same menu
        shortcut = Gtk.ShortcutController()
        shortcut.add_shortcut(Gtk.Shortcut.new(
            Gtk.ShortcutTrigger.parse_string("Menu|<Shift>F10"),
            Gtk.CallbackAction.new(lambda *_: (chip.menu.popup(), True)[1]),
        ))
        chip.add_controller(shortcut)
        return chip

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
        key_btn = Gtk.Button(valign=Gtk.Align.CENTER, focus_on_click=False)
        key_btn.add_css_class("flat")
        key_btn.connect("clicked", lambda *_: self._choose_key(app))
        row.key_btn = key_btn
        self._update_key_button(row)
        row.add_suffix(key_btn)
        row.add_suffix(pin_btn)
        row.pin_btn = pin_btn
        return row

    def _key_label(self, app: TvApp) -> str:
        """The keys that open the app as text; empty if there are none."""
        action = app_action(app.package)
        return " / ".join(shortcut_labels(action, self._shortcuts.get(action, [])))

    def _update_key_button(self, row: Adw.ActionRow) -> None:
        keys = self._key_label(row.app)
        if keys:
            row.key_btn.set_child(create_keycap(keys))
            row.key_btn.set_tooltip_text(_("Change Key"))
            row.key_btn.remove_css_class("dim-label")
            row.key_btn.remove_css_class("circular")
        else:
            row.key_btn.set_icon_name("input-keyboard-symbolic")
            row.key_btn.set_tooltip_text(_("Open with a Key"))
            row.key_btn.add_css_class("dim-label")
            row.key_btn.add_css_class("circular")

    def _update_chip_key(self, chip: Gtk.Button) -> None:
        keys = self._key_label(chip.app)
        chip.keycap.set_label(keys)
        chip.keycap.set_visible(bool(keys))

    def _choose_key(self, app: TvApp) -> None:
        action = app_action(app.package)

        def set_key(names: list[str]) -> None:
            set_keys(self._shortcuts, action, names)
            for row in self._rows.values():  # the key may have been another app's
                self._update_key_button(row)
            for chip in self._chips:
                self._update_chip_key(chip)
            self._on_shortcuts_changed(self._shortcuts)

        has_key = action in self._shortcuts
        choose_key(
            self, action, self._shortcuts, self._action_label, set_key, (lambda: set_key([])) if has_key else None
        )

    def _choose_chip_key(self, app: TvApp) -> bool:
        self._search.grab_focus()  # the menu had it
        self._choose_key(app)
        return False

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
        self._set_pinned(app, button.get_active())

    def _set_pinned(self, app: TvApp, pinned: bool) -> None:
        if pinned == (app.package in self._pinned):
            return
        self._pinned = [package for package in self._pinned if package != app.package]
        if pinned:
            self._pinned.append(app.package)
        if app in self._rows:
            self._rows[app].pin_btn.set_active(pinned)
        self._refresh(self._selected)
        self._on_pinned_changed(list(self._pinned))

    def _unpin_chip(self, app: TvApp) -> bool:
        self._set_pinned(app, False)
        self._search.grab_focus()  # the menu had it
        return False

    def _is_listed(self, row: Adw.ActionRow) -> bool:
        if not self._searching:
            return row.app.package not in self._pinned  # the pinned ones are chips
        return match_rank(row.app, self._search.get_text()) is not None

    def _compare(self, row: Adw.ActionRow, other: Adw.ActionRow, *_args) -> int:
        key, other_key = (sort_key(r.app, self._search.get_text(), self._pinned) for r in (row, other))
        return (key > other_key) - (key < other_key)

    def _on_search_changed(self) -> None:
        """Show the matches with the best one selected."""
        if not self._apps:
            return  # still loading, or failed
        self._refresh()
        self._scroller.get_vadjustment().set_value(0)

    def _on_search_key_pressed(self, _controller, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        """Move the selection with the arrow keys while typing."""
        items = self._items()
        index = next((i for i, item in enumerate(items) if item.app == self._selected), None)
        if keyval not in _ARROWS or state & Gtk.accelerator_get_default_mod_mask() or index is None:
            return False
        right, down = _ARROWS[keyval]
        chips = self._shown_chips
        if right:
            if index >= len(chips) or self._search.get_text():
                return False  # moves the text cursor
            item = chips[max(0, min(index + right, len(chips) - 1))]
        elif index < len(chips):
            item = self._chip_line_neighbor(chips[index], down)
            if not item:
                item = items[len(chips)] if down > 0 and len(items) > len(chips) else chips[index]
        elif index == len(chips) and down < 0 and chips:
            last_line = self._bounds(chips[-1]).get_y()
            item = next(chip for chip in chips if self._bounds(chip).get_y() == last_line)
        else:
            item = items[max(0, min(index + down, len(items) - 1))]
        self._select(item)
        bounds = self._bounds(item)
        # The margins scroll into view too
        self._scroller.get_vadjustment().clamp_page(bounds.get_y(), bounds.get_y() + bounds.get_height() + 24)
        return True

    def _bounds(self, item: Gtk.Widget) -> Graphene.Rect:
        """Position of a chip or row, relative to the content inside its margins."""
        return item.compute_bounds(self._content)[1]

    def _chip_line_neighbor(self, chip: Gtk.Button, down: int) -> Gtk.Button | None:
        """The nearest chip in the line below (down=1) or above (down=-1)."""
        def center(item: Gtk.Button) -> float:
            return self._bounds(item).get_x() + self._bounds(item).get_width() / 2

        y = self._bounds(chip).get_y()
        beyond = [c for c in self._chips if (self._bounds(c).get_y() - y) * down > 0]
        return min(
            beyond, key=lambda c: (abs(self._bounds(c).get_y() - y), abs(center(c) - center(chip))), default=None
        )

    def _on_search_activated(self, *_args) -> None:
        if self._selected:
            self._choose(self._selected)

    def _choose(self, app: TvApp) -> None:
        self.close()
        self._on_chosen(app)
