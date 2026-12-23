import pytest

pytest.importorskip("gi.repository.Adw")
from gnome_adb_tv_remote.ui.link_dialog import web_address  # noqa: E402


@pytest.mark.parametrize("text, expected", [
    (" https://youtu.be/abc?t=1 ", "https://youtu.be/abc?t=1"),
    ("HTTP://example.com", "HTTP://example.com"),
    ("example.com", None),
    ("https://", None),
    ("file:///etc/passwd", None),
    ("https://a.com b", None),
    ("https://[", None),
])
def test_web_address(text, expected):
    assert web_address(text) == expected
