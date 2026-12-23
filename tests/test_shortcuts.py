import pytest

pytest.importorskip("gi")

from gi.repository import Gdk  # noqa: E402

from gnome_adb_tv_remote.ui.shortcuts import (  # noqa: E402
    DEFAULT_SHORTCUTS,
    all_key_names,
    find_action,
    format_shortcuts,
    get_key_display_name,
    is_default,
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


def test_labels():
    assert format_shortcuts("dpad-up", DEFAULT_SHORTCUTS["dpad-up"]) == "↑ / W"
    assert format_shortcuts("dpad-up", ["KP_Up", "KP_8"]) == "Num 8"
    names = ("scedilla", "slash", "Page_Up", "F5", "idotless", "Idotabove", "KP_Divide", "comma")
    assert [get_key_display_name(n) for n in names] == ["Ş", "/", "Page Up", "F5", "ı", "I", "Num /", ","]
