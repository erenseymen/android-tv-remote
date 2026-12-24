from gnome_adb_tv_remote.core.tv_apps import TvApp
from gnome_adb_tv_remote.ui.apps_dialog import match_rank, sort_key


def _search(query, *names):
    apps = [TvApp(name, f"com.example.app{i}/.Main") for i, name in enumerate(names)]
    ranked = [(match_rank(app, query), app.name) for app in apps]
    return [name for rank, name in sorted(r for r in ranked if r[0] is not None)]


def test_names_starting_with_the_search_come_first():
    names = ("Disney+", "Google Play Store", "Netflix", "Prime Video", "Stremio", "FX")
    assert _search("s", *names) == ["Stremio", "Google Play Store", "Disney+"]


def test_turkish_i():
    assert _search("i", "Netflix", "İnat BOX") == ["İnat BOX", "Netflix"]


def test_package_matches_come_last():
    assert _search("exa", "Hexa", "Other") == ["Hexa", "Other"]
    assert _search("xyz", "Other") == []


def test_empty_search_matches_all_alike():
    assert match_rank(TvApp("FX", "nextapp.fx/.Main"), " ") == 0


def test_pinned_matches_come_first():
    apps = [TvApp(name, f"com.{name.lower()}/.Main") for name in ("Disney", "Galeri", "Spotify", "Stremio")]

    def search(query, *pinned):
        found = [app for app in apps if match_rank(app, query) is not None]
        return [app.name for app in sorted(found, key=lambda app: sort_key(app, query, list(pinned)))]

    assert search("s") == ["Spotify", "Stremio", "Disney"]
    assert search("s", "com.disney") == ["Disney", "Spotify", "Stremio"]
    # Among the pinned ones the better match wins, then the order of pinning
    assert search("s", "com.disney", "com.stremio", "com.spotify") == ["Stremio", "Spotify", "Disney"]
    # Galeri has no "o" in its name, only in "com."
    assert search("o", "com.galeri") == ["Spotify", "Stremio", "Galeri", "Disney"]
