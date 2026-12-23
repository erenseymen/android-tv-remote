from gnome_adb_tv_remote.core.tv_apps import parse_app_names, parse_components


def test_components_one_per_package():
    output = (
        "com.mitv.tvhome.atv/.app.PatchWallActivity\r\n"
        "com.mitv.tvhome.atv/.app.TvPlusTrampolineActivity\r\n"
        "com.stremio.one/com.stremio.tv.MainActivity\r\n"
        "No activities found\r\n"
    )
    assert parse_components(output) == [
        "com.mitv.tvhome.atv/.app.PatchWallActivity",
        "com.stremio.one/com.stremio.tv.MainActivity",
    ]


def test_app_names():
    # From a Philips TV (Android 8) and a Xiaomi box (Android 14)
    output = """\
[server] INFO: Processing Android apps... (this may take some time)
[server] List of apps:
 * Google Play Store              com.android.vending
 - TV Bro: TV Web Browser         com.phlox.tvwebbrowser
 * org.droidtv.devicesetup.util.DevicesetupApplication
                                  org.droidtv.devicesetup
 - An app whose name is far too long
                                  com.example.long
 - İnat BOX                       com.bp.box
"""
    assert parse_app_names(output) == {
        "com.android.vending": "Google Play Store",
        "com.phlox.tvwebbrowser": "TV Bro: TV Web Browser",
        "org.droidtv.devicesetup": "org.droidtv.devicesetup.util.DevicesetupApplication",
        "com.example.long": "An app whose name is far too long",
        "com.bp.box": "İnat BOX",
    }
