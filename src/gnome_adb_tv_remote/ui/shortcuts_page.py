"""
Preferences page that lists the keyboard shortcuts, and the pages to change them.
"""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from .key_dialog import action_label, add_keycap_css, choose_key, create_keycap  # noqa: E402
from .shortcuts import (  # noqa: E402
    ACTION_CATEGORIES,
    DEFAULT_SHORTCUTS,
    app_package,
    get_key_display_name,
    is_default,
    load_shortcuts,
    main_key_name,
    matching_keys,
    save_shortcuts,
    search_rank,
    set_keys,
    shortcut_labels,
)


class _ShortcutRow(Adw.ActionRow):
    """An action with its keys; opens the page to change them."""

    def __init__(self, action: str, label: str, on_reset: Callable[[str], None]) -> None:
        super().__init__(title=GLib.markup_escape_text(label), activatable=True)
        self.action = action
        self.label = label
        self._reset_btn = Gtk.Button(
            icon_name="edit-undo-symbolic", valign=Gtk.Align.CENTER, tooltip_text=_("Reset to default")
        )
        self._reset_btn.add_css_class("flat")
        self._reset_btn.connect("clicked", lambda *_: on_reset(action))
        self._keys = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.add_suffix(self._reset_btn)
        self.add_suffix(self._keys)
        self.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))

    def show_keys(self, key_names: list[str], query: str = "") -> None:
        """Show the keys, with those that match the search highlighted."""
        while child := self._keys.get_first_child():
            self._keys.remove(child)
        found = [get_key_display_name(key) for key in matching_keys(key_names, query)]
        # With the found ones that are normally left out
        labels = list(dict.fromkeys(shortcut_labels(self.action, key_names) + found))
        for text in labels:
            keycap = create_keycap(text)
            if text in found:
                keycap.add_css_class("found")
            self._keys.append(keycap)
        if not labels:
            unset = Gtk.Label(label=_("Not set"))
            unset.add_css_class("dim-label")
            self._keys.append(unset)
        self._reset_btn.set_visible(not is_default(self.action, key_names))


class _ActionPage(Adw.NavigationPage):
    """Lists the keys of one action, to add and remove them."""

    def __init__(self, page: ShortcutsPage, action: str) -> None:
        super().__init__(title=page.label(action))
        self._page = page
        self._action = action

        self._group = Adw.PreferencesGroup(description=_("Each of these keys triggers this action."))
        self._rows: list[Gtk.Widget] = []
        self._add_row = Adw.ButtonRow(title=_("Add Key…"), start_icon_name="list-add-symbolic")
        self._add_row.connect("activated", self._on_add)
        self._reset_row = Adw.ButtonRow(title=_("Reset to default"))
        self._reset_row.connect("activated", lambda *_: page.reset(action))
        self._reset_group = Adw.PreferencesGroup()
        self._reset_group.add(self._reset_row)

        content = Adw.PreferencesPage()
        content.add(self._group)
        content.add(self._reset_group)
        view = Adw.ToolbarView(content=content)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self.refresh()

    def refresh(self) -> None:
        for row in self._rows:
            self._group.remove(row)
        self._rows = []
        key_names = self._page.keys(self._action)
        for key in dict.fromkeys(main_key_name(k) for k in key_names):
            row = Adw.ActionRow(title=GLib.markup_escape_text(get_key_display_name(key).removeprefix("Num ")))
            if key.startswith("KP_"):
                row.set_subtitle(_("Numeric keypad"))
            remove_btn = Gtk.Button(
                icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text=_("Remove")
            )
            remove_btn.add_css_class("flat")
            remove_btn.connect("clicked", lambda _btn, k=key: self._on_remove(k))
            row.add_suffix(remove_btn)
            self._rows.append(row)
        self._rows.append(self._add_row)
        for row in self._rows:
            self._group.add(row)
        self._reset_group.set_visible(not is_default(self._action, key_names))

    def _on_remove(self, key: str) -> None:
        self._add_row.grab_focus()  # the focused button is about to go away
        keys = self._page.keys(self._action)
        self._page.change(self._action, [k for k in keys if main_key_name(k) != key])

    def _on_add(self, *_args) -> None:
        choose_key(self, self._action, self._page.shortcuts, self._page.label, self._add_key)

    def _add_key(self, names: list[str]) -> None:
        self._page.change(self._action, self._page.keys(self._action) + names)


class ShortcutsPage(Adw.PreferencesPage):
    """All actions with their keys, by category, and a search for both."""

    def __init__(self, dialog: Adw.PreferencesDialog, settings: Gio.Settings, on_change: Callable[[], None]) -> None:
        super().__init__(
            title=_("Shortcuts"),
            icon_name="preferences-desktop-keyboard-shortcuts-symbolic",
            description=_("Select an action to change its keys."),
        )
        self._dialog = dialog
        self._settings = settings
        self._on_change = on_change
        self._action_page: _ActionPage | None = None
        self._rows: dict[str, _ShortcutRow] = {}
        self.shortcuts = load_shortcuts(settings)

        add_keycap_css()
        self._search = Gtk.SearchEntry(placeholder_text=_("Search by action or key"))
        self._search.set_key_capture_widget(self)  # just start typing
        self._search.connect("changed", lambda *_: self._on_search_changed())
        self._search.connect("activate", self._on_search_activated)
        self._search.connect("stop-search", self._on_search_stopped)
        search_group = Adw.PreferencesGroup()
        search_group.add(self._search)
        self.add(search_group)

        # While searching, one list replaces the categories, with the best match first
        self._results = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self._results.add_css_class("boxed-list")
        self._results.set_filter_func(lambda row: self._rank(row) is not None)
        self._results.set_sort_func(self._compare_results)
        self._no_results = Adw.StatusPage(title=_("No Shortcuts Found"), icon_name="system-search-symbolic")
        self._no_results.add_css_class("compact")
        self._results_group = Adw.PreferencesGroup(visible=False)
        self._results_group.add(self._results)
        self._results_group.add(self._no_results)
        self.add(self._results_group)
        self._result_rows: list[_ShortcutRow] = []
        self._category_groups: list[Adw.PreferencesGroup] = []

        for category, actions in ACTION_CATEGORIES.items():
            group = Adw.PreferencesGroup(title=GLib.markup_escape_text(_(category)))
            for action in actions:
                self._add_action(action, group)
            self.add(group)
            self._category_groups.append(group)
        # The apps that have a key
        self._apps_group = Adw.PreferencesGroup(
            title=_("Apps"), description=_("To give an app a key, use the keyboard button in the Open App list.")
        )
        self.add(self._apps_group)
        self._category_groups.append(self._apps_group)

        self._reset_all_group = Adw.PreferencesGroup()
        reset_all_row = Adw.ButtonRow(title=_("Reset All Shortcuts…"))
        reset_all_row.add_css_class("destructive-action")
        reset_all_row.connect("activated", self._on_reset_all)
        self._reset_all_group.add(reset_all_row)
        self.add(self._reset_all_group)
        self._refresh()
        # The dialog is used again the next time
        dialog.connect("closed", lambda *_: self._search.set_text(""))
        # Keys of apps are set outside of this dialog
        settings.connect("changed::keyboard-shortcuts", lambda *_: self._on_settings_changed())

    def label(self, action: str) -> str:
        return action_label(self._settings, action)

    def keys(self, action: str) -> list[str]:
        return self.shortcuts.get(action, [])  # an app without keys isn't in there

    def _add_action(self, action: str, group: Adw.PreferencesGroup) -> None:
        """Add the row of an action to the group, and another one to the search results."""
        row, result = (_ShortcutRow(action, self.label(action), on_reset=self.reset) for _i in range(2))
        for r in (row, result):
            r.connect("activated", self._on_row_activated, action)
        group.add(row)
        self._rows[action] = row
        self._result_rows.append(result)
        self._results.append(result)

    def _update_app_rows(self) -> None:
        """Have a row for each app with a key."""
        shown = {action: row.label for action, row in self._rows.items() if app_package(action)}
        apps = {action: self.label(action) for action in self.shortcuts if app_package(action)}
        if apps == shown:
            return
        for action in shown:
            self._apps_group.remove(self._rows.pop(action))
        for result in [r for r in self._result_rows if app_package(r.action)]:
            self._result_rows.remove(result)
            self._results.remove(result)
        for action in sorted(apps, key=lambda a: apps[a].casefold()):
            self._add_action(action, self._apps_group)

    def _on_settings_changed(self) -> None:
        shortcuts = load_shortcuts(self._settings)
        if shortcuts != self.shortcuts:
            self.shortcuts = shortcuts
            self._refresh()

    def _refresh(self) -> None:
        self._update_app_rows()
        for action, row in self._rows.items():
            row.show_keys(self.keys(action))
        self._refresh_search()
        if self._action_page:
            self._action_page.refresh()

    def focus_search(self) -> None:
        self._search.grab_focus()

    def _refresh_search(self) -> None:
        """Show the results of the search, or the categories if there is none."""
        query = self._search.get_text().strip()
        for group in self._category_groups:
            group.set_visible(not query)
        self._results_group.set_visible(bool(query))
        customized = not all(is_default(a, k) for a, k in self.shortcuts.items())
        self._reset_all_group.set_visible(customized and not query)
        if not query:
            return
        for row in self._result_rows:
            row.show_keys(self.keys(row.action), query)
        self._results.invalidate_filter()
        self._results.invalidate_sort()
        found = self._best_result() is not None
        self._results.set_visible(found)
        self._no_results.set_visible(not found)

    def _rank(self, row: _ShortcutRow) -> int | None:
        return search_rank(row.label, self.keys(row.action), self._search.get_text())

    def _compare_results(self, row: _ShortcutRow, other: _ShortcutRow, *_args) -> int:
        """Best match first; equal ones stay in the order of the categories."""
        def key(result: _ShortcutRow) -> tuple[int, int]:
            rank = self._rank(result)
            return (5 if rank is None else rank, self._result_rows.index(result))

        return (key(row) > key(other)) - (key(row) < key(other))

    def _best_result(self) -> _ShortcutRow | None:
        row = self._results.get_row_at_index(0)
        return row if self._rank(row) is not None else None

    def _on_search_changed(self) -> None:
        entry = self._search.get_delegate()
        if self._search.get_text() and self._search.get_mapped() and not entry.has_focus():
            # Typed with the focus on a row, which is hidden now
            entry.grab_focus_without_selecting()
            self._search.set_position(-1)
        self._refresh_search()
        self.scroll_to_top()

    def _on_search_activated(self, *_args) -> None:
        if self._search.get_text().strip() and (row := self._best_result()):
            row.activate()

    def _on_search_stopped(self, *_args) -> None:
        """Escape clears the search first, then closes the dialog."""
        if self._search.get_text():
            self._search.set_text("")
        else:
            self._dialog.close()

    def _save(self) -> None:
        save_shortcuts(self._settings, self.shortcuts)
        self._refresh()
        self._on_change()

    def change(self, action: str, key_names: list[str]) -> None:
        set_keys(self.shortcuts, action, key_names)
        self._save()

    def reset(self, action: str) -> None:
        self.change(action, DEFAULT_SHORTCUTS.get(action, []))

    def _on_row_activated(self, _row: Adw.ActionRow, action: str) -> None:
        self._action_page = _ActionPage(self, action)
        self._dialog.push_subpage(self._action_page)

    def _on_reset_all(self, *_args) -> None:
        def on_response(_dialog: Adw.AlertDialog, response: str) -> None:
            if response == "reset":
                self.shortcuts = {action: keys.copy() for action, keys in DEFAULT_SHORTCUTS.items()}
                self._save()

        dialog = Adw.AlertDialog(
            heading=_("Reset All Shortcuts?"), body=_("The keys you changed will go back to their defaults.")
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("reset", _("Reset"))
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", on_response)
        dialog.present(self)
