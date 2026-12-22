# TV Remote (GTK4/Libadwaita, Python, Flatpak)

## Build & run
- `flatpak-builder --install --force-clean build-dir flatpak/io.github.erenseymen.android-tv-remote.yml` - local build, installs as branch `master` next to Flathub `stable`
- `flatpak run --branch=master io.github.erenseymen.android-tv-remote` - run the local build (`--branch` is required while both are installed)
- No test suite; host Python lacks `rsa`/`adb_shell`, so stub `gnome_adb_tv_remote.core.keystore` in `sys.modules` to import `core/adb_client.py` outside the Flatpak
- Try source changes without rebuilding: `flatpak run --command=python3 --filesystem=$PWD:ro --env=PYTHONPATH=$PWD/src io.github.erenseymen.android-tv-remote//master <script>`

## Testing against a device
- `ADB_VENDOR_KEYS=~/.var/app/io.github.erenseymen.android-tv-remote/config/android-tv-remote/adb/adbkey adb connect <ip>:5555` - reuse the app's already-authorized key, so the TV shows no new prompt
- Run `adb kill-server` before starting the app again
- MPRIS: `gdbus call --session -d org.mpris.MediaPlayer2.io.github.erenseymen.android-tv-remote -o /org/mpris/MediaPlayer2 -m org.freedesktop.DBus.Properties.GetAll org.mpris.MediaPlayer2.Player`

## Gotchas
- `dumpsys` output format differs between Android versions (e.g. `state=3` vs `state=PLAYING(3)` on Android 14); keep parsers tolerant and check them against real dumps from old and new devices
- `dumpsys media_session` lists several sessions; parse each one on its own
- D-pad keys go through a virtual UHID device, not scrcpy key injection: Compose text fields ignore arrow keys from virtual devices (test: Play Store search, keyboard closed, Down)
- `screencap` shows playing video as black (hardware layer); this is not a bug in the capture
- MPRIS media info comes only from ADB polling (`main_window._poll_media_info`, every 3 s); PIN pairing mode has none
