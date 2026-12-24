# TV Remote (GTK4/Libadwaita, Python, Flatpak)

## Build & run
- `flatpak-builder --install --force-clean build-dir flatpak/io.github.erenseymen.android-tv-remote.yml` - local build, installs as branch `master` next to Flathub `stable`
- `flatpak run --branch=master io.github.erenseymen.android-tv-remote` - run the local build (`--branch` is required while both are installed)
- `python3 -m pytest tests` - unit tests; `tests/conftest.py` stubs the modules host Python lacks (`rsa`, `keystore`)
- `tests/dumps/` - real `dumpsys` output of both TVs for the parser tests; the repo is public, so remove titles, accounts and names before adding one
- `.github/workflows/tests.yml` - runs the tests; untranslated or fuzzy texts are only a warning, except on a release tag, where they fail
- Translations: do NOT run `po/update.sh`, edit `po/*.po` or commit them as part of a code change, even when UI texts change; new texts stay English until then. Only wrap texts in `_()` and list new files in `po/POTFILES`. Translate only when the user asks for it or for a release: run `po/update.sh`, fill in the missing and fuzzy entries, and commit `po/*.po` on their own. If a build changed `po/*.po`, leave them out of the commit
- Try source changes without rebuilding: `flatpak run --command=python3 --filesystem=$PWD:ro --env=PYTHONPATH=$PWD/src io.github.erenseymen.android-tv-remote//master <script>`
- UI scripts: drive the real `MainWindow` with `GSETTINGS_BACKEND=memory`, another application id and `Gio.ApplicationFlags.NON_UNIQUE`, so a running app and its settings stay untouched
- Real key presses without touching the desktop: run the script in `XDG_RUNTIME_DIR=$(mktemp -d) dbus-run-session -- mutter --headless --wayland --virtual-monitor 1280x1000 -- python3 <script>` and send keys with `org.gnome.Mutter.RemoteDesktop` (`NotifyKeyboardKeysym`). Without its own `XDG_RUNTIME_DIR`, the session's document portal unmounts the desktop's `/run/user/<uid>/doc`, and Flatpak apps no longer start

## Testing against a device
- `ADB_VENDOR_KEYS=~/.var/app/io.github.erenseymen.android-tv-remote/config/android-tv-remote/adb/adbkey adb connect <ip>:5555` - reuse the app's already-authorized key, so the TV shows no new prompt
- Run `adb kill-server` before starting the app again
- Starting scrcpy on a TV kills any other scrcpy server there, which disconnects a running app from that TV
- Before sending keys, check `dumpsys window | grep mCurrentFocus` and `dumpsys input_method | grep mInputShown`; blind keys can hit whatever is playing
- MPRIS: `gdbus call --session -d org.mpris.MediaPlayer2.io.github.erenseymen.android-tv-remote -o /org/mpris/MediaPlayer2 -m org.freedesktop.DBus.Properties.GetAll org.mpris.MediaPlayer2.Player`

## Gotchas
- scrcpy types text on a US keyboard and drops other characters (`ş`, `ı`); `pack_text` pastes those through the TV's clipboard, which needs `_PASTE_INTERVAL_S` between pastes
- Before typing on a TV, check that a text field has the focus (`mInputShown=true`): a space or Enter presses the focused button, e.g. Install
- App names come only from scrcpy-server's `list_apps=true`; with `cleanup=true` (input server) the jar deletes itself on the TV
- `dumpsys` output format differs between Android versions (e.g. `state=3` vs `state=PLAYING(3)` on Android 14); keep parsers tolerant and check them against real dumps from old and new devices
- `dumpsys media_session` lists several sessions; parse each one on its own
- Chromecast sessions (package `com.google.android.apps.mediashell`) have only a title in `dumpsys media_session`; the artist comes from `dumpsys notification --noredact`
- D-pad keys go through a virtual UHID device, not scrcpy key injection: Compose text fields ignore arrow keys from virtual devices (test: Play Store search, keyboard closed, Down)
- UHID needs a writable `/dev/uhid` (not on the Android 8 Philips), and a new device drops keys for about a second; keep the injection fallback in `scrcpy_controller._send_key_event`
- `screencap` shows playing video as black (hardware layer); this is not a bug in the capture
- MPRIS media info comes only from ADB polling (`main_window._poll_media_info`, every 3 s); PIN pairing mode has none
