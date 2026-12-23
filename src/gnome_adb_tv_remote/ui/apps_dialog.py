"""
Apps dialog: lists the apps on the TV and opens one.

Needs an ADB connection.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from ..core.adb_client import AdbTcpClient  # noqa: E402
from ..core.tv_apps import TvApp, list_apps  # noqa: E402

logger = logging.getLogger(__name__)


def _search_key(text: str) -> str:
    """Text to compare in searches: ignores case, also of the Turkish i's."""
    return text.replace("İ", "i").replace("ı", "i").casefold()


class AppsDialog(Adw.Dialog):
    """A searchable list of the TV's apps."""

    def __init__(
        self,
        adb: AdbTcpClient,
        apps: list[TvApp] | None,
        *,
        on_loaded: Callable[[list[TvApp]], None],
        on_chosen: Callable[[TvApp], None],
    ) -> None:
        """
        Args:
            adb: Connection to the TV.
            apps: The apps if already known, or None to ask the TV.
            on_loaded: Called with the apps the TV has reported.
            on_chosen: Called with the app to open.
        """
        super().__init__(title=_("Open App on TV"), content_width=420, content_height=560)
        self._adb = adb
        self._on_loaded = on_loaded
        self._on_chosen = on_chosen
        self._build_ui()
        if apps:
            self._show(apps)
        else:
            self._load()

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()
        self.set_child(toolbar_view)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)
        self._reload_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Reload"))
        self._reload_btn.connect("clicked", lambda *_: self._load())
        header.pack_start(self._reload_btn)

        self._search = Gtk.SearchEntry(
            placeholder_text=_("Search apps"), margin_start=12, margin_end=12, margin_bottom=6
        )
        self._search.connect("search-changed", lambda *_: self._on_search_changed())
        self._search.connect("activate", self._on_search_activated)
        self._search.connect("stop-search", lambda *_: self.close())
        toolbar_view.add_top_bar(self._search)

        self._stack = Gtk.Stack(vexpand=True)
        self._stack.add_named(
            Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                        width_request=32, height_request=32),
            "loading",
        )
        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        self._list.add_css_class("boxed-list")
        for side in ("top", "bottom", "start", "end"):
            getattr(self._list, f"set_margin_{side}")(12)
        self._list.set_filter_func(self._matches)
        self._list.connect("row-activated", self._on_row_activated)
        self._stack.add_named(
            Gtk.ScrolledWindow(child=self._list, hscrollbar_policy=Gtk.PolicyType.NEVER), "list"
        )
        self._stack.add_named(
            Adw.StatusPage(title=_("No Apps Found"), icon_name="system-search-symbolic"), "empty"
        )
        self._stack.add_named(
            Adw.StatusPage(title=_("Couldn't List the Apps"), icon_name="video-display-symbolic"), "error"
        )
        toolbar_view.set_content(self._stack)
        self.set_focus(self._search)

    def _load(self) -> None:
        self._reload_btn.set_sensitive(False)
        self._stack.set_visible_child_name("loading")

        def worker() -> None:
            try:
                apps = list_apps(self._adb)
            except Exception as e:
                logger.warning(f"Could not list the apps: {e}")
                GLib.idle_add(self._on_load_failed)
                return
            GLib.idle_add(self._on_apps_listed, apps)

        threading.Thread(target=worker, name="list-apps", daemon=True).start()

    def _on_load_failed(self) -> bool:
        self._reload_btn.set_sensitive(True)
        self._stack.set_visible_child_name("error")
        return False

    def _on_apps_listed(self, apps: list[TvApp]) -> bool:
        self._on_loaded(apps)
        self._show(apps)
        return False

    def _show(self, apps: list[TvApp]) -> None:
        self._reload_btn.set_sensitive(True)
        self._list.remove_all()
        for app in apps:
            row = Adw.ActionRow(title=app.name, use_markup=False, activatable=True)
            if app.name != app.package:
                row.set_subtitle(app.package)
            row.app = app
            self._list.append(row)
        self._stack.set_visible_child_name("list")
        self._on_search_changed()

    def _matches(self, row: Adw.ActionRow) -> bool:
        query = _search_key(self._search.get_text().strip())
        return query in _search_key(row.app.name) or query in row.app.package.lower()

    def _first_match(self) -> Adw.ActionRow | None:
        index = 0
        while row := self._list.get_row_at_index(index):
            if self._matches(row):
                return row
            index += 1
        return None

    def _on_search_changed(self) -> None:
        if self._stack.get_visible_child_name() in ("loading", "error"):
            return
        self._list.invalidate_filter()
        self._stack.set_visible_child_name("list" if self._first_match() else "empty")

    def _on_search_activated(self, *_args) -> None:
        row = self._first_match()
        if row and self._stack.get_visible_child_name() == "list":
            self._on_row_activated(self._list, row)

    def _on_row_activated(self, _list: Gtk.ListBox, row: Adw.ActionRow) -> None:
        self.close()
        self._on_chosen(row.app)
