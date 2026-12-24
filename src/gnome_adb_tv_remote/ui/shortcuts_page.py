"""
Preferences page that lists the keyboard shortcuts, and the pages to change them.
"""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from .shortcuts import (  # noqa: E402
    ACTION_CATEGORIES,
    ACTION_LABELS,
    DEFAULT_SHORTCUTS,
    all_key_names,
    find_action,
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


class _ShortcutRow(Adw.ActionRow):
    """An action with its keys; opens the page to change them."""

    def __init__(self, action: str, on_reset: Callable[[str], None]) -> None:
        super().__init__(title=GLib.markup_escape_text(_(ACTION_LABELS[action])), activatable=True)
        self.action = action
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
            keycap = Gtk.Label(label=text)
            keycap.add_css_class("keycap")
            if text in found:
                keycap.add_css_class("found")
            self._keys.append(keycap)
        if not labels:
            unset = Gtk.Label(label=_("Not set"))
            unset.add_css_class("dim-label")
            self._keys.append(unset)
        self._reset_btn.set_visible(not is_default(self.action, key_names))


class _CaptureDialog(Adw.AlertDialog):
    """Waits for a key and passes on all its names."""

    def __init__(self, action: str, on_key: Callable[[list[str]], None]) -> None:
        super().__init__(
            heading=_("Press a key for “{action}”").format(action=_(ACTION_LABELS[action])),
            body=_("Press Escape to cancel."),
        )
        self._on_key = on_key
        self.add_response("cancel", _("Cancel"))
        self.set_close_response("cancel")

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


class _ActionPage(Adw.NavigationPage):
    """Lists the keys of one action, to add and remove them."""

    def __init__(self, page: ShortcutsPage, action: str) -> None:
        super().__init__(title=_(ACTION_LABELS[action]))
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
        key_names = self._page.shortcuts[self._action]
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
        keys = self._page.shortcuts[self._action]
        self._page.change(self._action, [k for k in keys if main_key_name(k) != key])

    def _on_add(self, *_args) -> None:
        _CaptureDialog(self._action, self._on_key).present(self)

    def _on_key(self, names: list[str]) -> None:
        used_for = find_action(self._page.shortcuts, names)
        if used_for == self._action:
            return
        if not used_for:
            self._add_key(names)
            return
        dialog = Adw.AlertDialog(
            heading=_("Reassign “{key}”?").format(key=get_key_display_name(names[0])),
            body=_("This key is already used for “{action}”.").format(action=_(ACTION_LABELS[used_for])),
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("reassign", _("Reassign"))
        dialog.set_close_response("cancel")
        dialog.set_default_response("reassign")
        dialog.set_response_appearance("reassign", Adw.ResponseAppearance.SUGGESTED)
        dialog.connect("response", lambda _d, response: response == "reassign" and self._add_key(names))
        dialog.present(self)

    def _add_key(self, names: list[str]) -> None:
        self._page.change(self._action, self._page.shortcuts[self._action] + names)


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

        css_provider = Gtk.CssProvider()
        css_provider.load_from_string(_CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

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
                row = _ShortcutRow(action, on_reset=self.reset)
                row.connect("activated", self._on_row_activated, action)
                group.add(row)
                self._rows[action] = row
                result = _ShortcutRow(action, on_reset=self.reset)
                result.connect("activated", self._on_row_activated, action)
                self._result_rows.append(result)
                self._results.append(result)
            self.add(group)
            self._category_groups.append(group)

        self._reset_all_group = Adw.PreferencesGroup()
        reset_all_row = Adw.ButtonRow(title=_("Reset All Shortcuts…"))
        reset_all_row.add_css_class("destructive-action")
        reset_all_row.connect("activated", self._on_reset_all)
        self._reset_all_group.add(reset_all_row)
        self.add(self._reset_all_group)
        self._refresh()
        # The dialog is used again the next time
        dialog.connect("closed", lambda *_: self._search.set_text(""))

    def _refresh(self) -> None:
        for action, row in self._rows.items():
            row.show_keys(self.shortcuts[action])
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
            row.show_keys(self.shortcuts[row.action], query)
        self._results.invalidate_filter()
        self._results.invalidate_sort()
        found = self._best_result() is not None
        self._results.set_visible(found)
        self._no_results.set_visible(not found)

    def _rank(self, row: _ShortcutRow) -> int | None:
        return search_rank(_(ACTION_LABELS[row.action]), self.shortcuts[row.action], self._search.get_text())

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
        self.change(action, DEFAULT_SHORTCUTS[action])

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
