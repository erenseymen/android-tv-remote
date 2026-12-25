# TV Remote

A GTK-based remote control for Android TV devices. Pair with a PIN like Google's own remote app, or connect over ADB with [scrcpy](https://github.com/Genymobile/scrcpy) for extra features. Features low-latency input, keyboard shortcuts, and an intuitive interface.

![License](https://img.shields.io/badge/license-GPL--3.0-blue.svg) ![Platform](https://img.shields.io/badge/platform-Linux-green.svg) ![GTK](https://img.shields.io/badge/GTK-4.0-orange.svg)

<br>

<div align="center">
  <a href="https://flathub.org/apps/io.github.erenseymen.android-tv-remote">
    <img src="https://dl.flathub.org/assets/badges/flathub-badge-en.png" width="300" alt="Download on Flathub">
  </a>
</div>

| Light Mode | Dark Mode |
| :---: | :---: |
| ![Light Mode](screenshots/light.png) | ![Dark Mode](screenshots/dark.png) |

- **Smart Connectivity**: Automatically discovers and reconnects to devices even if their IP addresses change, using background network scanning and model verification.
- **Precision Input**: Ultra-low latency input injection (~35-70ms) powered by scrcpy-server, providing smooth navigation and tactile responsiveness.
- **Long Press Support**: Hold buttons (both in UI and keyboard) for secondary actions:
    - **Power**: Long-press for Power Menu (Restart/Sleep/Shutdown).
    - **OK/Select**: Long-press for Context Menus (options, add to favorites).
    - **Home/Back/Menu/Apps**: Long-press for various app-specific shortcuts.
- **Instant Seeking**: Hold any D-pad direction button (mouse or keyboard) for high-speed "Hold-to-Repeat" navigation.
- **Premium Interface Dashboard**: Modern GTK4/Libadwaita design featuring:
    - **Dynamic Dash**: A real-time "Now Playing" dashboard with glassmorphism effects and gradients. For YouTube *(ADB)*, click the title or the channel to open it on your computer.
    - **Media Control**: Play/Pause, Previous/Next track with automatic status synchronization.
- **Multiple TVs**: Switch between the TVs you've used from the menu next to **Manage devices** or with the **V** key; each one remembers whether it uses PIN pairing or ADB. Switching between a streaming box and the TV that its Input button controls is instant, as both stay connected.
- **Touchpad** *(ADB)*: Control a real mouse pointer on the TV: drag to move, click to select, right-click to go back, scroll with two fingers or the wheel. Opens next to the remote, and stays open for the next start. Not available on some older TVs (e.g. Android 8).
- **Open Apps and Links**: Pick any app of the TV from a searchable list *(ADB)* with the app grid button in the header bar; the list opens right away, as it is kept and updated once when the app connects to the TV. Pin your favorites to keep them at the top; right-click one to unpin it. Give an app its own key with the keyboard button next to it, to open it right from the remote. Or send a web address such as a YouTube video to the TV.
- **Power On and Off**: The power button also turns on a sleeping TV you've connected to before with Wake-on-LAN, if it supports that.
- **TV Screenshot** *(ADB)*: Capture the TV's screen, then copy it or save it to a file. Playing video usually appears black.
- **TV Input Routing**: Dedicated dialog for switching HDMI sources, with smart support for multi-device setups (e.g., controlling TV inputs while connected to a streaming box).
- **Desktop Integration**: Full MPRIS support for controlling playback from your desktop's media widgets, lock screen, and notifications.
- **Customizable Shortcuts**: All keyboard shortcuts are fully configurable in Preferences; search them by action or by key.
- **Languages**: English, Brazilian Portuguese, Chinese (Simplified), French, German, Italian, Polish, Russian, Spanish and Turkish. [Corrections and new languages](CONTRIBUTING.md#translations) are welcome.

## Keyboard Shortcuts

*Essential shortcuts listed below. All are configurable in Preferences. Most shortcuts support **Long Press** for secondary actions.*

| Key | Action |
| --- | --- |
| Arrow Keys / **W A S D** | Navigate (Up/Down/Left/Right) — *Supports Hold-to-Repeat* |
| Numpad **8 2 4 6** / **5** | Navigate / OK (with or without Num Lock) |
| **Enter** / **E** | OK/Select — *Long Press for Context Menu* |
| **Esc** / **Q** / **Backspace** | Back |
| **H** | Home |
| **I** | Menu |
| **R** | Apps |
| **G** | Google Assistant |
| **Space** | Play/Pause |
| **Z** | Previous |
| **X** | Next |
| **M** | Mute |
| **+** or **.** | Volume Up |
| **-** or **,** | Volume Down |
| **Delete** | Power on/off — *Long Press for Power Menu* |
| **C** | Captions/Subtitles |
| **T** | TV Input (Switch HDMI source) |
| **F** | Search (YouTube) |
| **Tab** | Focus Keyboard (Input text directly) |
| **N** | Notifications |
| **V** | Switch to the next TV |
| **O** | Open App |
| **L** | Open Link |
| **Ctrl+V** | Open the link in the clipboard on the TV — *while typing on the TV, paste the text* |
| **B** | Touchpad |
| **P** | Take Screenshot |

Rewind, Fast Forward, Stop, Channel Up/Down, TV Guide, Info, Settings and the red, green, yellow and blue keys have no default shortcut; assign one under **More Keys** in Preferences. Keys that open an app are set in the **Open App** list.


## Installation

```bash
flatpak install flathub io.github.erenseymen.android-tv-remote
flatpak run io.github.erenseymen.android-tv-remote
```

Other packages, maintained by third-party developers:

- Arch Linux (AUR): [android-tv-remote](https://aur.archlinux.org/packages/android-tv-remote)
- Nix: `android-tv-remote` in nixpkgs

## Setup

### Quick setup: PIN pairing

Works with most Android TV and Google TV devices, no developer options needed.

1. Make sure the TV and your computer are on the same network.
2. Open **Manage devices**, scan the network and click **Connect** on your TV.
3. Type the 6-character code shown on the TV. Pairing is only needed once.

This uses the Android TV Remote protocol (ports 6466/6467). The Apps and Assistant buttons, app list, now-playing info, touchpad, screenshots and Android version display need ADB.

### Advanced setup: ADB

Adds the app list, now-playing info, the touchpad, screenshots, device details and scrcpy-based input. Used automatically when port 5555 is open.

1. Enable **Developer options** and **USB/Wireless debugging** on your TV.
2. Ensure ADB over network is enabled on **port 5555**.
3. Accept the authorization prompt on your TV during first connection.

## Tested Devices

- [Xiaomi TV Box S (2nd Gen)](https://www.epey.com/medya-oynatici/xiaomi-tv-box-s-2nd-gen.html) — Android 14
- [Philips 50PUS7000](https://www.epey.com/televizyon/philips-50pus7000.html) — Android 8.0

## Development

```bash
# Build and install locally
flatpak-builder --install --force-clean build-dir flatpak/io.github.erenseymen.android-tv-remote.yml

# Run locally; --debug prints what the app is doing, please include it in bug reports
flatpak run --branch=master io.github.erenseymen.android-tv-remote --debug

# Run the unit tests
python3 -m pytest tests
```

## Project Structure

```
android-tv-remote/
├── src/gnome_adb_tv_remote/     # Main Application Package
│   ├── core/                  # Engine & Domain Logic
│   │   ├── adb_client.py         # Pure-Python ADB client, media & status parsing
│   │   ├── atv_remote.py         # Android TV Remote protocol v2 (PIN pairing + remote)
│   │   ├── tls_identity.py       # Self-signed TLS client certificate for PIN pairing
│   │   ├── protobuf_lite.py      # Minimal protobuf wire-format encoder/decoder
│   │   ├── scanner.py            # High-concurrency network discovery engine
│   │   ├── scrcpy_controller.py  # Low-latency scrcpy-server protocol handler
│   │   ├── adb_input.py          # Slow fallback input for TVs without scrcpy support
│   │   ├── tv_apps.py            # List of the apps on the TV
│   │   ├── youtube.py            # Web address of the YouTube video on the TV
│   │   ├── wol.py                # Wake-on-LAN
│   │   ├── mpris_service.py      # Linux Media Player (MPRIS) D-Bus integration
│   │   ├── keystore.py           # Secure RSA key management for ADB Auth
│   │   ├── i18n.py               # Translations of the user interface
│   │   └── network_info.py       # Local network interface & subnet detection
│   ├── ui/                    # Gtk4/Libadwaita Interface
│   │   ├── main_window.py        # Application coordinator & event handling
│   │   ├── remote_panel.py       # Remote controls & Now Playing dashboard
│   │   ├── device_dialog.py      # Device discovery & pairing manager
│   │   ├── touchpad.py           # Touchpad that moves a mouse pointer on the TV
│   │   ├── screenshot_dialog.py  # TV screenshot preview, copy & save
│   │   ├── apps_dialog.py        # Searchable list of the TV's apps
│   │   ├── link_dialog.py        # Opens a web address on the TV
│   │   ├── tv_remote_dialog.py   # HDMI/Input switching overlay
│   │   ├── input_device_dialog.py # Multi-device routing selector
│   │   ├── preferences_dialog.py # Connection & routing settings
│   │   ├── shortcuts_page.py     # Preferences page to change the keyboard shortcuts
│   │   ├── shortcuts.py          # Keyboard shortcut defaults, loading & saving
│   │   ├── info_dialog.py        # Help, about and instructions
│   │   └── ui_utils.py           # Reusable UI components & animations
│   ├── app.py                 # Adw.Application lifecycle management
│   └── __main__.py            # CLI entry point
├── data/                      # GSettings schemas, .desktop, Icons
├── flatpak/                   # Flatpak manifests & build configuration
├── po/                        # Translations
├── pyproject.toml             # Dependency & build metadata
└── screenshots/               # UI presentation assets
```


## Technical Overview

The application utilizes **[PyGObject](https://gitlab.gnome.org/GNOME/pygobject)** (GTK4/Libadwaita) to deliver a modern, native Linux user interface. Core communication with Android TV devices is handled by the **[adb-shell](https://github.com/JeffLIrion/adb_shell)** library, providing a pure Python implementation of the ADB protocol, while **[rsa](https://github.com/sybrenstuvel/python-rsa)** and **[pyasn1](https://github.com/pyasn1/pyasn1)** ensure secure key generation and authentication. Device discovery is managed via **[psutil](https://github.com/giampaolo/psutil)**, which enumerates network interfaces to locate available devices. For high-performance, low-latency input injection (~35-70ms), the app integrates **[scrcpy-server](https://github.com/Genymobile/scrcpy)**, communicating directly via a multiplexed pure-Python ADB stream without relying on any external native binaries. This completely architecture-agnostic approach natively supports both `x86_64` and `aarch64` ARM platforms seamlessly.

## License

Licensed under **GPL v3.0**. See [LICENSE](LICENSE).
Third-party licenses: [THIRD-PARTY-LICENSES.md](THIRD-PARTY-LICENSES.md).
