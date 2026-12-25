import json
from types import SimpleNamespace

import pytest

pytest.importorskip("gi")

from gi.repository import Gdk  # noqa: E402

from gnome_adb_tv_remote.ui.shortcuts import (  # noqa: E402
    ACTION_LABELS,
    DEFAULT_SHORTCUTS,
    all_key_names,
    app_action,
    app_package,
    find_action,
    format_shortcuts,
    get_key_display_name,
    is_default,
    load_shortcuts,
    load_window_action_keys,
    matching_keys,
    save_shortcuts,
    search_rank,
    set_keys,
)


def test_default_keys_are_unique():
    for action, keys in DEFAULT_SHORTCUTS.items():
        for key in keys:
            assert find_action(DEFAULT_SHORTCUTS, [key]) == action


def test_numpad_key_works_with_and_without_num_lock():
    assert set(all_key_names(Gdk.KEY_KP_Up)) == set(all_key_names(Gdk.KEY_KP_8)) == {"KP_8", "KP_Up"}


def test_letters_ignore_case():
    assert all_key_names(Gdk.KEY_H) == ["h"]


def test_set_keys_takes_them_from_other_actions():
    shortcuts = {k: v.copy() for k, v in DEFAULT_SHORTCUTS.items()}
    set_keys(shortcuts, "info", ["i", "Idotabove"])
    assert shortcuts["menu"] == []
    set_keys(shortcuts, "menu", DEFAULT_SHORTCUTS["menu"])
    assert shortcuts["info"] == []
    assert all(is_default(a, k) for a, k in shortcuts.items())


def _settings(custom):
    return SimpleNamespace(get_string=lambda _key: json.dumps(custom))


def test_chosen_key_wins_over_the_default_of_another_action():
    shortcuts = load_shortcuts(_settings({"info": ["o"]}))
    assert shortcuts["info"] == ["o"]
    assert shortcuts["open-app"] == []


def test_window_action_keys():
    keys = load_window_action_keys(_settings({"open-app": ["F5"], "touchpad": []}))
    assert keys[Gdk.KEY_F5] == "open-app"
    assert keys[Gdk.KEY_p] == "screenshot"
    assert keys[Gdk.KEY_v] == "switch-tv"
    assert "touchpad" not in keys.values()


def test_labels():
    assert format_shortcuts("dpad-up", DEFAULT_SHORTCUTS["dpad-up"]) == "↑ / W"
    assert format_shortcuts("dpad-up", ["KP_Up", "KP_8"]) == "Num 8"
    names = ("scedilla", "slash", "Page_Up", "F5", "idotless", "Idotabove", "KP_Divide", "comma")
    assert [get_key_display_name(n) for n in names] == ["Ş", "/", "Page Up", "F5", "ı", "I", "Num /", ","]


def _search(query):
    ranks = {action: search_rank(ACTION_LABELS[action], keys, query) for action, keys in DEFAULT_SHORTCUTS.items()}
    return sorted((a for a in ranks if ranks[a] is not None), key=lambda a: ranks[a])


def test_search_finds_actions_by_key():
    for query, action in {
        "o": "open-app", "O": "open-app", "esc": "back", "escape": "back", "space": "play-pause", "del": "power",
        "enter": "dpad-center", "tab": "focus-keyboard", "num 8": "dpad-up", "8": "dpad-up", "↑": "dpad-up",
        "-": "volume-down", ",": "volume-down", "i": "menu", "ı": "menu",
    }.items():
        assert _search(query)[0] == action, query


def test_search_finds_actions_by_name():
    assert _search("volume") == ["volume-up", "volume-down"]
    assert _search("nothing like this") == []


def test_matching_keys_prefer_the_key_itself():
    assert matching_keys(["s", "space"], "s") == ["s"]
    assert matching_keys(["s", "space"], "sp") == ["space"]
    assert matching_keys(["s"], " ") == []


def test_keys_that_open_apps():
    netflix, youtube = app_action("com.netflix.ninja"), app_action("com.google.android.youtube.tv")
    assert app_package(netflix) == "com.netflix.ninja"
    assert app_package("open-app") is None

    saved = {}
    shortcuts = load_shortcuts(_settings({}))
    set_keys(shortcuts, netflix, ["o"])  # a default key of another action
    set_keys(shortcuts, youtube, ["F5"])
    save_shortcuts(SimpleNamespace(set_string=saved.__setitem__), shortcuts)
    settings = SimpleNamespace(get_string=saved.__getitem__)
    assert load_shortcuts(settings) == shortcuts
    keys = load_window_action_keys(settings)
    assert (keys[Gdk.KEY_o], keys[Gdk.KEY_F5]) == (netflix, youtube)

    set_keys(shortcuts, youtube, ["o"])
    assert netflix not in shortcuts  # its only key was taken away
    set_keys(shortcuts, "open-app", ["o"])
    assert shortcuts == load_shortcuts(_settings({}))
