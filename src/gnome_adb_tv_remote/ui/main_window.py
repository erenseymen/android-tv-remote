"""
Main Application Window.

This module contains the MainWindow class which serves as the primary window
for the TV Remote application. It coordinates device connections, remote control
input, and integrates with the scrcpy-server for low-latency input injection.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Callable, NamedTuple

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from ..core.i18n import N_, _  # noqa: E402
from ..core.adb_client import AdbAuthRequiredError, AdbConnectError, AdbTcpClient, DeviceInfo, MediaInfo  # noqa: E402
from ..core.scanner import SubnetScanner, HostFound  # noqa: E402
from ..core.network_info import get_ipv4_interface_networks  # noqa: E402
from ..core.scrcpy_controller import ScrcpyServerController  # noqa: E402
from ..core.adb_input import AdbShellInput  # noqa: E402
from ..core.atv_remote import (  # noqa: E402
    AtvNotPairedError,
    AtvRemoteClient,
    AtvRemoteError,
    REMOTE_PORT,
    is_port_open,
    probe_device_model,
)
from .device_dialog import DeviceDialog  # noqa: E402
from .preferences_dialog import PreferencesDialog  # noqa: E402
from .key_dialog import action_label  # noqa: E402
from .shortcuts import (  # noqa: E402
    app_package,
    load_shortcuts,
    load_shortcuts_from_settings,
    load_window_action_keys,
    get_action_tooltip,
    get_focus_keyboard_keys,
    get_search_keys,
    get_notifications_keys,
    save_shortcuts,
)
from .remote_panel import RemotePanel  # noqa: E402
from .info_dialog import InfoDialog  # noqa: E402
from .apps_dialog import AppsDialog  # noqa: E402
from .link_dialog import LinkDialog, web_address  # noqa: E402
from .tv_remote_dialog import TvRemoteDialog  # noqa: E402
from .screenshot_dialog import ScreenshotDialog  # noqa: E402
from .touchpad import Touchpad  # noqa: E402
from .input_device_dialog import InputDeviceDialog  # noqa: E402
from .pin_pairing import PinPairingFlow, remote_client_name  # noqa: E402
from .input_support import load_input_support, save_input_support  # noqa: E402
from .saved_apps import app_name, load_apps, load_pinned, save_apps, save_pinned  # noqa: E402
from ..core.mpris_service import MprisService  # noqa: E402
from ..core.tv_apps import TvApp, list_apps  # noqa: E402
from ..core import wol, youtube  # noqa: E402

logger = logging.getLogger(__name__)

# Keys pressed together with one of these are for the desktop or the app, not the
# TV. AltGr is not among them: it is needed to type some characters.
_COMMAND_MODIFIERS = (
    Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK
    | Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.META_MASK
)

# Keys that a TV's remote service (PIN pairing) ignores, and what to tell then
_ADB_ONLY_KEYS = {
    "KEYCODE_ALL_APPS": N_("The Apps button needs an ADB connection."),
    "KEYCODE_ASSIST": N_("The Assistant button needs an ADB connection."),
}

_MIN_WIDTH, _MIN_HEIGHT = 350, 680  # keeps all controls visible
_TOUCHPAD_WIDTH = 420  # what an open touchpad adds to the window
_TOUCHPAD_MARGIN = 8


class _Connection(NamedTuple):
    """An open connection to a TV that is ready for input."""

    ip: str
    adb: AdbTcpClient | None  # None in PIN pairing mode
    input: ScrcpyServerController | AdbShellInput | AtvRemoteClient
    info: DeviceInfo


class MainWindow(Adw.ApplicationWindow):
    """Main application window for TV Remote.
    
    Handles:
    - Device connection lifecycle (ADB and scrcpy-server)
    - Keyboard shortcut processing
    - Coordination between UI components (RemotePanel, DeviceDialog, PreferencesDialog)
    - Window state persistence
    """

    def __init__(self, application: Adw.Application) -> None:
        super().__init__(application=application, title="TV Remote")

        self._connected_ip: str | None = None
        self._adb: AdbTcpClient | None = None
        self._scrcpy: ScrcpyServerController | AdbShellInput | AtvRemoteClient | None = None
        # Android TV Remote protocol connection (PIN pairing, no ADB). When set,
        # it is also stored in self._scrcpy so all input goes through it.
        self._remote_client: AtvRemoteClient | None = None
        self._pairing_flow: PinPairingFlow | None = None
        # Automatic reconnection after a connection drops
        self._reconnect_ip: str | None = None
        self._reconnect_protocol = ""
        self._reconnect_attempts = 0
        self._reconnect_timer: int | None = None
        self._waking = False  # the user asked to wake the TV, and it isn't on yet
        self._tv_off = False  # connected, but the TV's screen is off
        # TVs (see _device_id) whose app list is up to date, or being fetched. It is
        # fetched once per run, on the first connection.
        self._apps_fetched: set[str] = set()
        self._apps_fetching: set[str] = set()
        self._apps_dialog: tuple[str, AppsDialog] | None = None  # the open one and its TV
        # Text of the connection status line; None when nothing is in progress
        self._status: str | None = _("Starting…")
        # When a held key was last sent again (see _on_remote_keyevent)
        self._last_repeat_time = 0.0
        # Polled playback states are ignored until then (see _send_media_key)
        self._media_state_hold_until = 0.0
        self._media_poll_running = False
        # Videos that the TV opened lately, the latest first, and the title at that time
        self._youtube_ids: list[str] = []
        self._youtube_title: str | None = None
        # Changes whenever the Input TV connection is replaced or dropped, so
        # results from an earlier attempt can be recognized and discarded
        self._tv_generation = 0
        # Secondary scrcpy connection for TV Input Routing
        self._tv_adb: AdbTcpClient | None = None
        self._tv_scrcpy: ScrcpyServerController | None = None
        self._tv_connected_ip: str | None = None  # address of _tv_scrcpy
        self._connected_info: DeviceInfo | None = None
        # The previous device, kept open while the Input TV itself is the
        # connected device, so switching back is instant
        self._standby: _Connection | None = None
        self._connect_thread: threading.Thread | None = None
        self._switch_ip: str | None = None  # TV the user switched to, until one is connected
        self._connecting_ip: str | None = None  # known device that _connect_thread is for
        self._connect_silent: bool = False
        self._device_dialog: DeviceDialog | None = None
        self._preferences_dialog: PreferencesDialog | None = None
        self._info_dialog: InfoDialog | None = None
        self._tv_remote_dialog: TvRemoteDialog | None = None
        self._touchpad_open: bool = False  # next to the remote
        self._tv_device_info: DeviceInfo | None = None
        self._tv_scrcpy_required: bool = False  # True when TV scrcpy is needed but not yet connected
        self._ip_discovery_in_progress: bool = False  # Flag to prevent reconnect loop during IP discovery
        self._tv_discovery_attempted: bool = False  # Flag to prevent retrying TV discovery infinitely
        # Whether the connected device has native TV Input support.
        # None = unknown (PIN pairing mode with no earlier ADB result for this device).
        self._device_has_input_support: bool | None = True
        self._input_hint_shown: bool = False  # "Choose a device" hint shown for this connection
        self._input_device_dialog: InputDeviceDialog | None = None
        self._pending_tv_remote_dialog_ip: str | None = None
        self._tv_needs_pairing: bool = False  # Input TV rejected our PIN pairing certificate
        
        # Initialize MPRIS service for desktop media control integration
        self._mpris = MprisService(
            on_play_pause=self._on_mpris_play_pause,
            on_play=self._on_mpris_play,
            on_pause=self._on_mpris_pause,
            on_stop=self._on_mpris_stop,
            on_next=self._on_mpris_next,
            on_previous=self._on_mpris_previous,
            on_raise=self._on_mpris_raise,
            on_quit=self._on_mpris_quit,
            on_volume=self._on_mpris_volume,
        )
        self._mpris.start()
        self._mpris_poll_timer_id: int = 0  # Timer ID for media info polling

        # Initialize GSettings
        self._settings = Gio.Settings.new("io.github.erenseymen.android-tv-remote")

        # Load window size
        width = self._settings.get_int("window-width")
        height = self._settings.get_int("window-height")
        self.set_default_size(width, height)
        self._windowed_size = (width, height)  # size to return to from maximized
        self._is_windowed = True  # not maximized, nor made full screen by the window manager
        
        # Set minimum window size to ensure all controls remain visible
        self.set_size_request(_MIN_WIDTH, _MIN_HEIGHT)
        if self._settings.get_boolean("window-is-maximized"):
            self.maximize()

        self.connect("close-request", self._on_close_request)

        # Load keyboard shortcuts from settings
        self._key_map: dict[int, str] = {}
        self._focus_keyboard_keys: list[int] = []
        self._search_keys: list[int] = []
        self.reload_shortcuts()

        self._create_actions()
        self._build_ui()
        self._remote_panel.set_handlers(
            on_keyevent=self._on_remote_keyevent,
            on_text=self._on_remote_text,
            on_volume_change=self._on_volume_change,
            on_notifications=self._on_notifications,
            on_long_press=self._on_remote_long_press,
        )
        self._remote_panel.set_input_menu_handlers(
            on_change=self._open_input_device_dialog,
            on_use_connected=self._clear_input_target,
        )
        self._update_input_target_ui()
        
        # Track current volume for slider changes
        self._current_volume: int = 0
        self._last_volume_change_time: float = 0.0
        self._volume_refresh_timeout_id: int | None = None  # For debounced volume refresh
        
        # Arrow/volume/More menu key being held down, to tell key repeats from new presses
        self._held_keyval: int | None = None
        # Keyboard long-press state (for shortcuts)
        self._kb_long_press_timer_id: int | None = None
        self._kb_long_press_keyval: int | None = None
        self._kb_long_press_keycode: str | None = None
        self._kb_long_press_triggered: bool = False
        
        self._remote_panel.update_tooltips(self._settings)
        # Update Power button tooltip
        self.reload_shortcuts()
        
        # Load last connected IP and auto-connect
        self._auto_connect_last_ip()
        
        # Listen for TV IP setting changes
        self._settings.connect("changed::tv-ip", self._on_tv_ip_setting_changed)

        # A retry has better chances right after the network came back, e.g. on resume
        Gio.NetworkMonitor.get_default().connect("network-changed", self._on_network_changed)

        self._settings.connect("changed::discovered-devices", lambda *_: self._update_devices_menu())
        self._update_devices_menu()

    def _on_close_request(self, *_args) -> bool:
        """Save window state before closing."""
        # The window manager can still make it full screen; keep the size saved before that
        if not self.is_fullscreen():
            is_maximized = self.is_maximized()

            if not is_maximized:
                width = self.get_width()
                if self._touchpad_open:
                    width -= _TOUCHPAD_WIDTH  # added again when it opens
                height = self.get_height()
                self._settings.set_int("window-width", width)
                self._settings.set_int("window-height", height)

            self._settings.set_boolean("window-is-maximized", is_maximized)
        
        # Stop MPRIS media polling and service
        self._stop_mpris_media_polling()
        self._mpris.stop()

        return False  # allow closing

    def reload_shortcuts(self) -> None:
        """Reload keyboard shortcuts from settings."""
        self._key_map = load_shortcuts_from_settings(self._settings)
        self._focus_keyboard_keys = get_focus_keyboard_keys(self._settings)
        self._search_keys = get_search_keys(self._settings)
        self._notifications_keys = get_notifications_keys(self._settings)
        self._window_action_keys = load_window_action_keys(self._settings)
        if hasattr(self, "_tools_menu"):
            self._update_tools_menu()
        # Update button tooltips
        if hasattr(self, "_remote_panel"):
            self._remote_panel.update_tooltips(self._settings)
        if hasattr(self, "_devices_btn"):
            self._update_switch_tooltip()
        if hasattr(self, "_open_app_btn"):
            self._update_open_app_tooltip()
        self._update_power_button()

    def _update_open_app_tooltip(self) -> None:
        keys = get_action_tooltip("open-app", self._settings)
        tooltip = _("Open App") + (f": {keys}" if keys else "")
        if self._remote_client:
            tooltip += "\n" + _("Needs an ADB connection")
        self._open_app_btn.set_tooltip_text(tooltip)

    def _update_switch_tooltip(self) -> None:
        keys = get_action_tooltip("switch-tv", self._settings)
        self._devices_btn.set_dropdown_tooltip(_("Switch TV") + (f": {keys}" if keys else ""))

    def _update_power_button(self) -> None:
        """Say in the tooltip whether the button turns the TV on or off."""
        if not hasattr(self, "_power_button"):
            return
        keys = get_action_tooltip("power", self._settings)
        if self._tv_off or (not self._connected_ip and self._last_device_mac()):
            tooltip = _("Wake TV") + (f": {keys}" if keys else "")
        else:
            tooltip = _("Power: {keys}").format(keys=keys) if keys else _("Power")
        self._power_button.set_tooltip_text(tooltip)

    def _update_tools_menu(self) -> None:
        """Fill the More menu, with the current shortcuts next to the items."""
        shortcuts = load_shortcuts(self._settings)
        self._tools_menu.remove_all()
        for label, action in (
            (_("Open Link…"), "open-link"),
            (_("Touchpad"), "touchpad"),
            (_("Take Screenshot"), "screenshot"),
        ):
            item = Gio.MenuItem.new(label, f"win.{action}")
            if shortcuts[action]:
                item.set_attribute_value("accel", GLib.Variant("s", shortcuts[action][0]))
            self._tools_menu.append_item(item)

    def _build_ui(self) -> None:
        self._toast_overlay = Adw.ToastOverlay()
        self.set_content(self._toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)

        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(True)
        toolbar_view.add_top_bar(header)

        # Devices button in top bar, with a menu to switch between known TVs
        self._devices_menu = Gio.Menu()
        self._devices_btn = Adw.SplitButton(icon_name="video-display-symbolic", menu_model=self._devices_menu)
        self._devices_btn.set_tooltip_text(_("Manage devices"))
        self._update_switch_tooltip()
        self._devices_btn.connect("clicked", self._on_devices_clicked)
        header.pack_start(self._devices_btn)

        # Info button in top bar
        info_btn = Gtk.Button(icon_name="help-about-symbolic")
        info_btn.set_tooltip_text(_("Instructions"))
        info_btn.connect("clicked", self._on_info_clicked)
        header.pack_start(info_btn)

        # Power button in header bar with long-press support
        self._power_button = Gtk.Button(icon_name="system-shutdown-symbolic")
        self._power_button.add_css_class("power-button")
        
        # Add long-press gesture for power menu
        power_gesture = Gtk.GestureClick()
        power_gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        power_gesture.connect("pressed", self._on_power_button_pressed)
        power_gesture.connect("released", self._on_power_button_released)
        power_gesture.connect("unpaired-release", self._on_power_button_unpaired_release)
        self._power_button.add_controller(power_gesture)
        
        # Long-press state for power button
        self._power_long_press_timer_id: int | None = None
        self._power_long_press_triggered: bool = False
        
        header.pack_start(self._power_button)

        # Apply CSS for power button hover effect (red on hover)
        css_provider = Gtk.CssProvider()
        css_provider.load_from_string("""
            button.power-button:hover {
                background-color: #e74c3c;
                color: white;
            }
        """)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        # Preferences button
        prefs_btn = Gtk.Button(icon_name="preferences-system-symbolic")
        prefs_btn.set_tooltip_text(_("Preferences"))
        prefs_btn.connect("clicked", self._on_preferences_clicked)
        header.pack_end(prefs_btn)

        self._tools_menu = Gio.Menu()  # filled by _update_tools_menu
        tools_btn = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=self._tools_menu)
        tools_btn.set_tooltip_text(_("More"))
        header.pack_end(tools_btn)

        self._open_app_btn = Gtk.Button(icon_name="view-app-grid-symbolic", action_name="win.open-app")
        self._update_open_app_tooltip()
        header.pack_end(self._open_app_btn)

        # Offers to reconnect while disconnected
        self._reconnect_banner = Adw.Banner(title=_("Not connected"), button_label=_("Reconnect"))
        self._reconnect_banner.connect("button-clicked", self._on_reconnect_clicked)
        toolbar_view.add_top_bar(self._reconnect_banner)

        # Content: the remote, with a touchpad next to it when opened
        self._remote_panel = RemotePanel()
        self._remote_panel.set_hexpand(True)
        self._touchpad = Touchpad()
        self._touchpad_close_btn = Gtk.Button(
            icon_name="window-close-symbolic",
            tooltip_text=_("Close Touchpad"),
            action_name="win.touchpad",
            halign=Gtk.Align.END,
            valign=Gtk.Align.START,
            margin_top=6,
            margin_end=6,
            focus_on_click=False,
        )
        self._touchpad_close_btn.add_css_class("flat")
        self._touchpad_close_btn.add_css_class("circular")
        self._touchpad_pane = Gtk.Overlay(
            child=self._touchpad,
            margin_top=_TOUCHPAD_MARGIN,
            margin_bottom=_TOUCHPAD_MARGIN,
            margin_end=_TOUCHPAD_MARGIN,
            visible=False,
        )
        self._touchpad_pane.add_overlay(self._touchpad_close_btn)
        self._content = Gtk.Box()
        self._content.append(self._remote_panel)
        self._content.append(self._touchpad_pane)
        toolbar_view.set_content(self._content)
        self.connect("notify::fullscreened", self._on_window_state_changed)
        self.connect("notify::maximized", self._on_window_state_changed)

        # Keyboard shortcuts controller
        # Use CAPTURE phase to catch keys before they're consumed by focused widgets
        key_controller = Gtk.EventControllerKey()
        key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_controller.connect("key-pressed", self._on_key_pressed)
        key_controller.connect("key-released", self._on_key_released)
        self.add_controller(key_controller)
        # A key released in another window is not held here anymore
        self.connect("notify::is-active", lambda *_: setattr(self, "_held_keyval", None))

        self._set_connected(False)
        # PIN pairing has no touchpad; it opens later if an ADB connection follows
        if self._settings.get_string("last-connection-protocol") != "remote":
            self._set_touchpad_open(self._settings.get_boolean("touchpad-open"))

    def _on_devices_clicked(self, *_args) -> None:
        if self._device_dialog is None:
            self._device_dialog = DeviceDialog(self)
        else:
            self._device_dialog.update_last_ip()
        self._device_dialog.present()

    def _on_preferences_clicked(self, *_args) -> None:
        if self._preferences_dialog is None:
            self._preferences_dialog = PreferencesDialog(self)
        self._preferences_dialog.present(self)

    def _on_info_clicked(self, *_args) -> None:
        if self._info_dialog is None:
            self._info_dialog = InfoDialog(self)
        self._info_dialog.present()


    def _auto_connect_last_ip(self) -> None:
        """Load the last successfully connected IP address from settings and auto-connect.
        
        If connection fails, triggers network discovery to find paired devices
        that may have changed IP addresses.
        """
        last_ip = self._settings.get_string("last-connected-ip")
        if last_ip:
            # Automatically attempt connection after UI is fully initialized
            GLib.idle_add(lambda: (self._connect_ip_with_discovery_fallback(last_ip), False)[1])
    
    def _on_reconnect_clicked(self, *_args) -> None:
        self._cancel_reconnect()
        self._connect_ip_with_discovery_fallback(self._settings.get_string("last-connected-ip"))

    def _set_status(self, status: str | None) -> None:
        """Show what the connection is doing, or None when nothing is in progress."""
        self._status = status
        self._remote_panel.set_connection_status(status)
        self._update_reconnect_banner()

    def _update_reconnect_banner(self) -> None:
        self._reconnect_banner.set_revealed(
            not self._connected_ip
            and not self._status
            and bool(self._settings.get_string("last-connected-ip"))
        )

    @staticmethod
    def _known_model(model: str | None) -> str | None:
        """The model, or None if it is only a placeholder for an unknown one."""
        return None if model in (None, "", "Android TV", "Android Device") else model

    def _saved_model(self, key: str) -> str | None:
        return self._known_model(self._settings.get_string(key))

    def _connect_ip_with_discovery_fallback(self, ip: str) -> None:
        """Connect to the last device, wherever it is on the network."""
        self._connect_known_device(
            ip,
            self._settings.get_string("last-connected-device-model"),
            self._settings.get_string("last-connection-protocol"),
        )

    def _connect_known_device(self, ip: str, model: str | None, protocol: str | None) -> None:
        """Connect to a device that was connected before.

        If the saved IP is unreachable or now belongs to another device, the
        network is scanned for the device by its model name.
        """
        if not ip or self._connect_thread:
            return

        expected_model = self._known_model(model)
        self._connect_silent = True
        self._set_status(_("Connecting…"))

        def discover() -> None:
            GLib.idle_add(self._start_last_device_discovery, ip, expected_model, protocol)

        def is_other_device(model: str | None) -> bool:
            if expected_model and model and model != expected_model:
                logger.info(f"{ip} is now '{model}', not '{expected_model}'")
                return True
            return False

        def remote_worker() -> None:
            if not is_port_open(ip, REMOTE_PORT, timeout_s=3.0) or is_other_device(probe_device_model(ip)):
                discover()
                return
            self._connect_remote_worker(ip)

        def adb_worker() -> None:
            client = AdbTcpClient(ip, port=5555, timeout_s=8.0)
            try:
                client.connect()
                device_info = client.get_device_info()
            except Exception as e:
                logger.info(f"Could not connect to {ip}: {e}")
                client.disconnect()
                if isinstance(e, AdbAuthRequiredError):
                    # Every further attempt would show the prompt on the TV again
                    GLib.idle_add(self._cancel_reconnect)
                discover()
                return
            if is_other_device(device_info.model):
                client.disconnect()
                discover()
                return
            GLib.idle_add(self._on_connect_success_ui, ip, client, device_info)

        def worker() -> None:
            nonlocal protocol
            if not protocol:
                remote_only = not is_port_open(ip, 5555) and is_port_open(ip, REMOTE_PORT)
                protocol = "remote" if remote_only else "adb"
            try:
                remote_worker() if protocol == "remote" else adb_worker()
            finally:
                GLib.idle_add(self._on_connect_done_ui)

        self._connecting_ip = ip
        self._connect_thread = threading.Thread(target=worker, name="auto-connect", daemon=True)
        self._connect_thread.start()

    def _start_last_device_discovery(self, old_ip: str, model: str | None, protocol: str) -> bool:
        """Look for the last device at another IP address."""
        self._connect_thread = None
        if not model:
            if self._on_reconnect_failed(old_ip):
                return False
            self._set_status(None)
            self._toast(_("Could not connect to {ip}").format(ip=old_ip))
            return False
        self._set_status(_("Searching for device…"))

        def worker() -> None:
            ip = self._find_device_ip(model, protocol)
            GLib.idle_add(self._on_last_device_discovery_done, ip, old_ip, model, protocol)

        threading.Thread(target=worker, name="ip-discovery", daemon=True).start()
        return False

    def _on_last_device_discovery_done(self, ip: str | None, old_ip: str, model: str, protocol: str) -> bool:
        if self._connected_ip or self._connect_thread or self._pairing_flow:
            return False  # the user connected to something meanwhile
        if not ip and self._on_reconnect_failed(old_ip):
            return False
        self._cancel_reconnect()
        self._set_status(None)
        if not ip:
            logger.info(f"'{model}' was not found on the network")
            self._toast(_("{model} was not found on the network").format(model=model))
            return False
        self._update_stored_ip(model, old_ip, ip)
        self._connect_ip(ip, silent=True, protocol=protocol)
        return False

    def _find_device_ip(self, model: str, protocol: str) -> str | None:
        """Scan the network for a device by model name. Blocking.

        Only finds devices this computer is already paired with, so nothing
        is shown on other TVs.
        """
        remote = protocol == "remote"
        nets = [n.network for n in get_ipv4_interface_networks(limit_to_slash24_if_broader=True)]
        found: list[HostFound] = []
        try:
            scanner = SubnetScanner(port=REMOTE_PORT if remote else 5555, timeout_s=0.35, concurrency=256)
            scanner.scan(nets, on_found=found.append)
        except Exception as e:
            logger.error(f"Network scan failed: {e}")

        for host in found:
            ip = str(host.ip)
            if remote:
                # The pairing port's certificate names the model; no pairing needed.
                found_model = probe_device_model(ip)
            else:
                client = AdbTcpClient(ip, port=5555, timeout_s=3.0)
                try:
                    if not client.is_paired_silent():
                        continue
                    client.connect()
                    found_model = client.get_device_info().model
                except Exception as e:
                    logger.debug(f"Failed to check device at {ip}: {e}")
                    continue
                finally:
                    client.disconnect()
            if found_model == model:
                logger.info(f"Found '{model}' at {ip}")
                return ip
        return None

    def _load_stored_devices(self) -> list[dict]:
        try:
            devices = json.loads(self._settings.get_string("discovered-devices") or "[]")
        except ValueError:
            return []
        for device in devices:
            device.pop("latency_ms", None)  # saved by versions up to 1.2.0
        return devices

    def _update_stored_ip(self, model: str, old_ip: str, new_ip: str) -> None:
        """Move a device in the saved device list to its new IP address."""
        if old_ip == new_ip:
            return
        devices = [d for d in self._load_stored_devices() if d.get("ip") != new_ip]
        for device in devices:
            if device.get("ip") == old_ip and device.get("model") in (None, model):
                device["ip"] = new_ip
        self._settings.set_string("discovered-devices", json.dumps(devices))

    def _save_last_device(self, ip: str, device_info: DeviceInfo | None = None) -> None:
        """Save the successfully connected device info to settings.
        
        Args:
            ip: The device's IP address.
            device_info: Optional device info to save name and model.
        """
        self._settings.set_string("last-connected-ip", ip)
        if device_info:
            self._settings.set_string("last-connected-device-name", device_info.manufacturer or "")
            self._settings.set_string("last-connected-device-model", device_info.model or "")
        return False  # For GLib.idle_add compatibility

    def _create_actions(self) -> None:
        connect_ip = Gio.SimpleAction.new("connect_ip", GLib.VariantType.new("s"))
        connect_ip.connect("activate", self._on_connect_ip_action)
        self.add_action(connect_ip)

        disconnect = Gio.SimpleAction.new("disconnect", None)
        disconnect.connect("activate", self._on_disconnect)
        self.add_action(disconnect)

        # Its state is the connected device's IP, which checks that menu item
        self._switch_action = Gio.SimpleAction.new_stateful(
            "switch-device", GLib.VariantType.new("s"), GLib.Variant("s", "")
        )
        self._switch_action.connect("activate", lambda _a, ip: self._switch_device(ip.get_string()))
        self.add_action(self._switch_action)

        self._touchpad_action = Gio.SimpleAction.new_stateful("touchpad", None, GLib.Variant("b", False))
        self._touchpad_action.connect("activate", self._on_touchpad)
        self.add_action(self._touchpad_action)
        self._screenshot_action = Gio.SimpleAction.new("screenshot", None)
        self._screenshot_action.connect("activate", self._on_screenshot)
        self.add_action(self._screenshot_action)
        for name, handler in (
            ("open-app", self._on_open_app),
            ("open-link", self._on_open_link),
            ("switch-tv", self._on_switch_tv),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)

    def _known_tvs(self) -> list[dict]:
        """The TVs to switch between: those with a name or that were connected before."""
        # Unpaired TVs from a scan have at most a model
        return [
            d for d in self._load_stored_devices()
            if d.get("ip") and (d.get("device_name") or d.get("protocol"))
        ]

    def _update_devices_menu(self) -> None:
        """List the known TVs."""
        self._devices_menu.remove_all()
        for device in self._known_tvs():
            ip = device["ip"]
            name = device.get("device_name") or device.get("model")
            item = Gio.MenuItem.new((name or ip).replace("_", "__"), None)
            item.set_action_and_target_value("win.switch-device", GLib.Variant("s", ip))
            self._devices_menu.append_item(item)
        self._update_power_button()

    def _on_switch_tv(self, *_args) -> None:
        """Switch to the next TV in the devices menu, and from the last to the first."""
        ips = [d["ip"] for d in self._known_tvs()]
        # After a failed switch, go on from the TV that didn't answer
        current = self._connected_ip or self._switch_ip or self._settings.get_string("last-connected-ip")
        start = ips.index(current) + 1 if current in ips else 0
        next_ip = next((ip for ip in ips[start:] + ips[:start] if ip != current), None)
        if next_ip:
            self._switch_device(next_ip)
        else:
            self._toast(_("There is no other TV to switch to."))

    def _switch_device(self, ip: str) -> None:
        """Connect to another known TV, the way it was connected last time."""
        if ip == self._connected_ip:
            return
        if self._connect_thread:
            self._toast(_("Already connecting…"))
            return
        self._switch_ip = ip

        def connect() -> None:
            device = next((d for d in self._load_stored_devices() if d.get("ip") == ip), {})
            self._cancel_reconnect()
            self._set_connected(False)
            self._connect_known_device(ip, device.get("model"), device.get("protocol"))

        connection = self._open_connection_to(ip)
        if connection:
            self._switch_to_open_connection(connection, silent=True, fallback=connect)
        else:
            connect()

    def _open_connection_to(self, ip: str) -> _Connection | None:
        """The connection that is already open to a device other than the connected one."""
        if self._tv_scrcpy and self._tv_scrcpy.connected and self._tv_connected_ip == ip and self._tv_device_info:
            return _Connection(ip, self._tv_adb, self._tv_scrcpy, self._tv_device_info)
        if self._standby and self._standby.ip == ip and self._standby.input.connected:
            return self._standby
        return None

    def _switch_to_open_connection(self, connection: _Connection, *, silent: bool, fallback: Callable[[], None]) -> None:
        """Make an already open connection the main one; call fallback if it is dead."""
        def on_checked(alive: bool) -> bool:
            self._connect_thread = None
            if alive and self._open_connection_to(connection.ip) == connection:
                self._use_open_connection(connection, silent=silent)
            else:
                logger.info(f"The open connection to {connection.ip} is no longer usable")
                fallback()
            return False

        def worker() -> None:
            # An idle ADB connection doesn't notice that the TV went away
            GLib.idle_add(on_checked, connection.input.is_alive())

        self._connect_thread = threading.Thread(target=worker, name="connection-check", daemon=True)
        self._connect_thread.start()

    def _use_open_connection(self, connection: _Connection, *, silent: bool) -> None:
        """Swap the main connection with an open one, keeping the old one open."""
        logger.info(f"Switching to the open connection to {connection.ip}")
        previous = None
        if self._connected_ip and self._connected_info and self._scrcpy and self._scrcpy.connected:
            previous = _Connection(self._connected_ip, self._adb, self._scrcpy, self._connected_info)
            self._scrcpy = self._remote_client = self._adb = None
        # Take the connection out of its role, so that _set_connected() leaves it open
        if self._tv_scrcpy is connection.input:
            self._tv_scrcpy = self._tv_adb = None
        if self._standby is not None and self._standby.input is connection.input:
            self._standby = None
        self._set_connected(False)
        # _reconnect_tv() uses it for the Input button or keeps it for switching back
        self._standby = previous

        self._connect_silent = silent
        if connection.adb:
            self._on_connect_success_ui(connection.ip, connection.adb, connection.info, connection.input)
        else:
            self._on_remote_connect_success_ui(connection.ip, connection.input)

    def _on_touchpad(self, *_args) -> None:
        if self._touchpad_open:
            self._settings.set_boolean("touchpad-open", False)
            self._set_touchpad_open(False)
            return
        if self._remote_client:
            self._toast(_("The touchpad needs an ADB connection."))
            return
        # While disconnected it can open too; it works once a TV is connected
        if self._scrcpy and self._scrcpy.connected and not self._scrcpy.has_mouse:
            self._toast(_("This TV doesn't allow a virtual mouse."))
            return
        self._settings.set_boolean("touchpad-open", True)
        self._set_touchpad_open(True)

    def _set_touchpad_open(self, is_open: bool) -> None:
        """Open or close the touchpad next to the remote; the remote keeps its size."""
        if is_open == self._touchpad_open:
            return
        self._touchpad_open = is_open
        change = _TOUCHPAD_WIDTH if is_open else -_TOUCHPAD_WIDTH
        if self._is_windowed:
            width, height = self.get_default_size()
            self.set_default_size(width + change, height)
        else:
            width, height = self._windowed_size
            self._windowed_size = (width + change, height)
        self._update_touchpad()

    def _on_window_state_changed(self, *_args) -> None:
        was_windowed = self._is_windowed
        self._is_windowed = not self.is_fullscreen() and not self.is_maximized()
        if was_windowed and not self._is_windowed:
            self._windowed_size = self.get_default_size()
        self._update_touchpad()
        if self._is_windowed and not was_windowed:
            # The touchpad may have opened or closed meanwhile, which leaves the
            # wrong size. GTK ignores a new size until this change is handled.
            GLib.idle_add(lambda: self.set_default_size(*self._windowed_size))

    def _update_touchpad(self) -> None:
        """Show the touchpad if it is open, and connect it to the TV."""
        scrcpy = self._scrcpy
        usable = (
            scrcpy is not None
            and scrcpy is not self._remote_client
            and scrcpy.connected
            and scrcpy.has_mouse
        )
        if self._touchpad_open and scrcpy and scrcpy.connected and not usable:
            self._set_touchpad_open(False)  # now connected to a TV without mouse support
            return
        if usable and not self._touchpad_open and self._settings.get_boolean("touchpad-open"):
            self._set_touchpad_open(True)  # back on a TV with mouse support
            return
        # An open touchpad stays while disconnected, so reconnecting doesn't resize the window
        visible = self._touchpad_open
        self._touchpad.attach(scrcpy if usable and visible else None)
        self._touchpad.set_sensitive(usable)
        self._touchpad_pane.set_visible(visible)
        # When maximized, both get half of the window
        self._content.set_homogeneous(not self._is_windowed)
        self._touchpad_pane.set_hexpand(not self._is_windowed)
        self._touchpad_pane.set_size_request(_TOUCHPAD_WIDTH - _TOUCHPAD_MARGIN if self._is_windowed else -1, -1)
        extra_width = _TOUCHPAD_WIDTH if visible and self._is_windowed else 0
        self.set_size_request(_MIN_WIDTH + extra_width, _MIN_HEIGHT)
        self._touchpad_action.set_state(GLib.Variant("b", visible))

    def _on_open_app(self, *_args) -> None:
        adb, ip = self._adb, self._connected_ip
        if not adb:
            self._toast(_("Opening apps needs an ADB connection."))
            return
        device_id = self._device_id(ip)
        apps = load_apps(self._settings, device_id)
        dialog = AppsDialog(
            apps,
            pinned=load_pinned(self._settings, device_id, ip),
            on_pinned_changed=lambda packages: save_pinned(self._settings, device_id, packages),
            shortcuts=load_shortcuts(self._settings),
            action_label=lambda action: action_label(self._settings, action),
            on_shortcuts_changed=self._on_app_shortcuts_changed,
            on_reload=lambda: self._fetch_apps(adb, device_id),
            on_chosen=lambda app: self._launch_app(adb, app),
        )
        self._apps_dialog = (device_id, dialog)
        dialog.connect("closed", self._on_apps_dialog_closed)
        # Normally fetched already when the TV was connected
        if device_id not in self._apps_fetched or not apps:
            self._fetch_apps(adb, device_id)
        dialog.present(self)

    def _launch_app(self, adb: AdbTcpClient, app: TvApp) -> None:
        self._run_on_tv(lambda: adb.launch_app(app.component), _("Could not open {app}").format(app=app.name))

    def _on_app_shortcuts_changed(self, shortcuts: dict[str, list[str]]) -> None:
        save_shortcuts(self._settings, shortcuts)
        self.reload_shortcuts()

    def _open_app_by_key(self, package: str) -> None:
        """Open the app on the connected TV, if it has it."""
        adb = self._adb
        if not adb:
            self._toast(_("Opening apps needs an ADB connection."))
            return
        device_id = self._device_id(self._connected_ip)
        apps = load_apps(self._settings, device_id)
        app = next((app for app in apps if app.package == package), None)
        if app:
            self._launch_app(adb, app)
        elif apps:
            self._toast(_("{app} isn't on this TV").format(app=app_name(self._settings, package)))
        else:
            self._toast(_("The TV's apps aren't known yet. Try again in a moment."))
            self._fetch_apps(adb, device_id)

    def _on_apps_dialog_closed(self, dialog: AppsDialog) -> None:
        if self._apps_dialog and self._apps_dialog[1] is dialog:
            self._apps_dialog = None

    def _device_id(self, ip: str) -> str:
        """Identifies a TV: its MAC address, which stays when the IP address changes, if known."""
        return self._device_mac(ip) or ip

    def _fetch_apps(self, adb: AdbTcpClient, device_id: str) -> None:
        """Get the TV's current app list in the background, and save and show it."""
        def dialog() -> AppsDialog | None:
            return self._apps_dialog[1] if self._apps_dialog and self._apps_dialog[0] == device_id else None

        if open_dialog := dialog():
            open_dialog.show_loading()
        if device_id in self._apps_fetching:
            return
        self._apps_fetching.add(device_id)
        known = load_apps(self._settings, device_id)

        def on_done(apps: list[TvApp] | None) -> bool:
            self._apps_fetching.discard(device_id)
            if apps:
                self._apps_fetched.add(device_id)
                save_apps(self._settings, device_id, apps)
            if open_dialog := dialog():
                open_dialog.show_apps(apps) if apps else open_dialog.show_error()
            return False

        def worker() -> None:
            try:
                apps = list_apps(adb, known)
            except Exception as e:
                logger.warning(f"Could not list the apps: {e}")
                apps = None
            GLib.idle_add(on_done, apps)

        threading.Thread(target=worker, name="list-apps", daemon=True).start()

    def _on_open_link(self, *_args) -> None:
        LinkDialog(self._open_link).present(self)

    def _open_link(self, url: str) -> bool:
        """Open a web address on the TV; returns whether one is connected."""
        connection = self._remote_client or self._adb
        if not connection:
            self._toast(_("Device is not connected."))
            return False
        self._run_on_tv(lambda: connection.open_link(url), _("The TV couldn't open the link"))
        return True

    def _paste_link(self) -> None:
        """Open the web address in the clipboard on the TV."""
        def on_read(clipboard: Gdk.Clipboard, result: Gio.AsyncResult) -> None:
            try:
                url = web_address(clipboard.read_text_finish(result) or "")
            except GLib.Error:
                url = None  # no text in the clipboard
            if not url:
                self._toast(_("There is no link in the clipboard"))
            elif self._open_link(url):
                self._toast(_("Opening the link on the TV…"))

        self.get_clipboard().read_text_async(None, on_read)

    def _run_on_tv(self, command: Callable[[], None], error_text: str) -> None:
        """Run a blocking command in the background; show error_text if it fails."""
        def worker() -> None:
            try:
                command()
            except Exception as e:
                logger.warning(f"{error_text}: {e}")
                GLib.idle_add(self._toast, error_text)

        threading.Thread(target=worker, name="tv-command", daemon=True).start()

    def _last_device_mac(self) -> str | None:
        return self._device_mac(self._settings.get_string("last-connected-ip"))

    def _device_mac(self, ip: str) -> str | None:
        return next((d.get("mac") for d in self._load_stored_devices() if ip and d.get("ip") == ip), None)

    def _on_power(self) -> None:
        """Turn the TV off, or on again."""
        scrcpy = self._scrcpy
        if not scrcpy or not scrcpy.connected:
            self._wake()
        elif self._tv_off:
            # The TV may be asleep without the connection having dropped yet. Unlike
            # Power, this key can't turn it off again if it arrives late.
            self._set_tv_off(False)
            self._waking = True
            self._send_wake_packet(self._connected_ip)
            self._on_remote_keyevent("KEYCODE_WAKEUP")
        else:
            self._on_remote_keyevent("KEYCODE_POWER")
            # Some boxes leave the network a few seconds later: check the screen before that
            GLib.timeout_add(1000, lambda: (self._poll_media_info(), False)[1])

    def _set_tv_off(self, off: bool) -> None:
        self._tv_off = off
        if not off:
            self._waking = False
        self._update_power_button()

    def _wake(self) -> None:
        """Turn on the last connected TV and connect to it."""
        if self._connected_ip:
            self._toast(_("Already connecting…"))  # the input channel isn't ready yet
            return
        ip, mac = self._settings.get_string("last-connected-ip"), self._last_device_mac()
        if not mac:
            self._toast(_("Device is not connected."))
            return
        if self._connect_thread and ip not in (self._connecting_ip, self._reconnect_ip):
            self._toast(_("Already connecting…"))
            return
        try:
            wol.wake(mac, ip)
        except (OSError, ValueError) as e:
            logger.warning(f"Could not send the wake-up packet: {e}")
            self._toast(_("Could not reach the network"))
            return
        protocol = self._settings.get_string("last-connection-protocol")
        if self._connect_thread:
            # An automatic attempt is already running: let it find the TV, and retry if it fails
            self._cancel_reconnect()
            self._reconnect_ip = ip
            self._reconnect_protocol = protocol
        else:
            self._reconnect(ip, protocol)
        self._waking = True
        self._set_status(_("Waking TV…"))

    def _send_wake_packet(self, ip: str) -> None:
        mac = self._last_device_mac()
        try:
            if mac:
                wol.wake(mac, ip)
        except (OSError, ValueError) as e:
            logger.warning(f"Could not send the wake-up packet: {e}")

    def _on_screenshot(self, *_args) -> None:
        if not self._adb:
            self._toast(_("Screenshots need an ADB connection."))
            return
        ScreenshotDialog(self._adb).present(self)

    def _toast(self, text: str) -> None:
        self._toast_overlay.add_toast(Adw.Toast(title=text))

    def _set_connected(self, connected: bool, ip: str | None = None, *, scrcpy_ready: bool = False) -> None:
        self._connected_ip = ip if connected else None
        if connected:
            self._switch_ip = None
        self._tv_off = False
        # Only enable buttons when scrcpy is ready
        self._remote_panel.set_sensitive(connected and scrcpy_ready)
        if not connected:
            self._remote_panel.update_device_info(None, None)
            self._remote_panel.reset_volume()
            self._stop_mpris_media_polling()
            self._mpris.set_device_connected(False)
            self._remote_panel.update_now_playing(playback_status="Stopped")
            self._youtube_ids, self._youtube_title = [], None
            self._tv_generation += 1
            self._close_in_background(
                self._scrcpy, self._remote_client, self._adb, self._tv_scrcpy, self._tv_adb
            )
            self._close_standby()
            self._scrcpy = self._remote_client = self._adb = None
            self._tv_scrcpy = self._tv_adb = None
        self._switch_action.set_state(GLib.Variant("s", self._connected_ip or ""))
        self._update_touchpad()
        self._screenshot_action.set_enabled(connected)
        self.lookup_action("open-app").set_enabled(connected)
        self.lookup_action("open-link").set_enabled(connected)
        self._update_adb_only_buttons()
        self._update_power_button()
        self._update_reconnect_banner()
        if self._device_dialog:
            self._device_dialog.refresh_current_connection()

    def _close_standby(self) -> None:
        if self._standby:
            self._close_in_background(self._standby.input, self._standby.adb)
            self._standby = None

    @staticmethod
    def _close_in_background(*connections) -> None:
        """Disconnect clients without blocking the UI; a dead connection can take seconds."""
        open_connections = [c for c in connections if c]

        def worker() -> None:
            for connection in open_connections:
                try:
                    connection.disconnect()
                except Exception as e:
                    logger.debug(f"Disconnect failed: {e}")

        if open_connections:
            threading.Thread(target=worker, name="disconnect", daemon=True).start()

    @property
    def connection_protocol(self) -> str | None:
        """How the current device is connected: "adb", "remote" (PIN pairing) or None."""
        if not self._connected_ip:
            return None
        if self._remote_client:
            return "remote"
        if self._adb:
            return "adb"
        return None

    def _on_connect_ip_action(self, _action: Gio.SimpleAction, parameter: GLib.Variant) -> None:
        """Handler for the connect_ip action."""
        ip = parameter.get_string()
        self._connect_ip(ip, silent=False)

    def _connect_ip(self, ip: str, *, silent: bool = False, protocol: str | None = None) -> None:
        """Connect to the given IP address.

        Args:
            ip: The IP address to connect to.
            silent: If True, suppress "Connecting..." notification (for auto-connect).
            protocol: "adb", "remote" (Android TV Remote with PIN pairing), or None
                to pick automatically: ADB when port 5555 is open, otherwise remote.
        """
        if not ip:
            return

        if self._connect_thread:
            if not silent:
                self._toast(_("Already connecting…"))
            return
        if not silent:
            self._cancel_reconnect()  # the user picked a device

        connection = self._open_connection_to(ip)
        if connection and (protocol or "adb") == ("adb" if connection.adb else "remote"):
            def connect() -> None:
                self._set_connected(False)
                self._connect_ip(ip, silent=silent, protocol=protocol)

            self._switch_to_open_connection(connection, silent=silent, fallback=connect)
            return

        # If already connected (to another device, or to this one over the
        # other protocol), disconnect first.
        if self._adb or self._remote_client:
            self._set_connected(False)

        if not silent:
            self._toast(_("Connecting to {ip}…").format(ip=ip))
        self._connect_silent = silent
        self._set_status(_("Connecting…"))

        def worker() -> None:
            client: AdbTcpClient | None = AdbTcpClient(ip, port=5555, timeout_s=8.0)
            try:
                chosen = protocol
                if chosen is None:
                    if is_port_open(ip, 5555):
                        chosen = "adb"
                    elif is_port_open(ip, REMOTE_PORT):
                        chosen = "remote"
                    else:
                        chosen = "adb"
                if chosen == "remote":
                    self._connect_remote_worker(ip)
                    return
                try:
                    client.connect()
                    # Get device info immediately after connection
                    device_info = client.get_device_info()
                except AdbAuthRequiredError as e:
                    GLib.idle_add(self._on_connect_failed_ui, str(e) or _("Authorization required"))
                    return
                except AdbConnectError as e:
                    GLib.idle_add(self._on_connect_failed_ui, str(e) or _("Connection failed"))
                    return
                except Exception as e:  # pragma: no cover
                    GLib.idle_add(self._on_connect_failed_ui, str(e) or _("Connection failed"))
                    return

                GLib.idle_add(self._on_connect_success_ui, ip, client, device_info)
                client = None  # now belongs to the window
            finally:
                if client:
                    client.disconnect()
                GLib.idle_add(self._on_connect_done_ui)

        self._connect_thread = threading.Thread(target=worker, name="adb-connect", daemon=True)
        self._connect_thread.start()

    # -------------------------------------------------------------------------
    # Android TV Remote protocol (PIN pairing)
    # -------------------------------------------------------------------------

    def _connect_remote_worker(self, ip: str) -> None:
        """Connect over the Android TV Remote protocol. Runs in the connect thread."""
        GLib.idle_add(self._set_status, _("Connecting…"))
        client = AtvRemoteClient(ip, client_name=remote_client_name())
        try:
            client.connect()
        except AtvNotPairedError:
            GLib.idle_add(self._start_remote_pairing, ip)
            return
        except AtvRemoteError as e:
            logger.info(f"Remote protocol connection to {ip} failed: {e}")
            if self._reconnect_ip == ip:
                GLib.idle_add(lambda: (self._on_reconnect_failed(ip), False)[1])
            else:
                GLib.idle_add(self._on_connect_failed_ui, _("Could not connect to {ip}").format(ip=ip))
            return
        except Exception as e:  # pragma: no cover
            logger.error(f"Remote protocol connection error: {e}")
            GLib.idle_add(self._on_connect_failed_ui, _("Could not connect to {ip}").format(ip=ip))
            return
        GLib.idle_add(self._on_remote_connect_success_ui, ip, client)

    def _on_remote_connect_success_ui(self, ip: str, client: AtvRemoteClient) -> bool:
        self._cancel_reconnect()
        self._remote_client = client
        client.set_disconnect_handler(lambda: GLib.idle_add(self._on_remote_disconnected, client))
        client.set_state_handler(lambda: GLib.idle_add(self._on_remote_state_changed, client))

        device_info = client.device_info or DeviceInfo(manufacturer="", model="Android TV", version="")
        self._connected_info = device_info
        self._set_connected(True, ip=ip)
        self._remote_panel.update_device_info(device_info, ip, protocol="remote")
        self._save_last_device(ip, device_info)
        self._settings.set_string("last-connection-protocol", "remote")
        self._remember_device(ip, device_info, "remote")
        if not self._connect_silent:
            self._toast(_("Successfully connected to {ip}!").format(ip=ip))
        self._connect_silent = False

        # The remote client offers the same input API as scrcpy.
        self._on_scrcpy_connected(client)
        self._on_remote_state_changed(client)
        return False

    def _on_remote_state_changed(self, client: AtvRemoteClient) -> bool:
        if client is not self._remote_client:
            return False
        if client.is_on is not None:
            self._set_tv_off(not client.is_on)
        if client.volume:
            level, max_vol, muted = client.volume
            self._on_volume_fetched(level, max_vol, muted)
        return False

    def _on_remote_disconnected(self, client: AtvRemoteClient) -> bool:
        if client is not self._remote_client:
            return False
        ip = self._connected_ip
        logger.warning(f"Remote protocol connection to {ip} lost")
        self._set_connected(False)
        if not ip:
            return False
        if not self._settings.get_boolean("auto-reconnect"):
            self._toast(_("Lost connection to {ip}").format(ip=ip))
            return False
        # The TV may be briefly off the network (e.g. a box going to standby
        # when the TV switches away from its HDMI input): retry a few times.
        self._reconnect(ip, "remote")
        return False

    def _reconnect(self, ip: str, protocol: str) -> None:
        """Connect to a device again after the connection dropped, with a few retries."""
        self._cancel_reconnect()
        self._reconnect_ip = ip
        self._reconnect_protocol = protocol
        self._try_reconnect()

    def _try_reconnect(self) -> None:
        if self._reconnect_protocol == "remote":
            self._connect_ip(self._reconnect_ip, silent=True, protocol="remote")
        else:
            # Also looks for the device at another address
            self._connect_ip_with_discovery_fallback(self._reconnect_ip)

    # Waits before each retry; after the last one the user has to reconnect
    _RECONNECT_DELAYS_S = (5, 15, 30)

    def _on_reconnect_failed(self, ip: str) -> bool:
        """Schedule the next retry. Returns False if this device isn't being reconnected."""
        if self._reconnect_ip != ip:
            return False
        self._connect_thread = None
        if self._reconnect_attempts >= len(self._RECONNECT_DELAYS_S):
            logger.warning(f"Giving up reconnecting to {ip}")
            text = _("Lost connection to {ip}").format(ip=ip)
            if self._waking:
                text = _("The TV didn't wake up. It may not support waking over the network.")
            self._cancel_reconnect()
            self._set_status(None)
            self._toast(text)
            return True
        delay_s = self._RECONNECT_DELAYS_S[self._reconnect_attempts]
        self._reconnect_attempts += 1
        self._set_status(_("Waking TV…") if self._waking else _("Reconnecting…"))
        self._schedule_reconnect(delay_s)
        return True

    def _schedule_reconnect(self, delay_s: int) -> None:
        def retry() -> bool:
            self._reconnect_timer = None
            if self._reconnect_ip and not self._connected_ip:
                if self._waking:  # the first packet may have been lost
                    self._send_wake_packet(self._reconnect_ip)
                self._try_reconnect()
            return False

        if self._reconnect_timer is not None:
            GLib.source_remove(self._reconnect_timer)
        self._reconnect_timer = GLib.timeout_add_seconds(delay_s, retry)

    def _on_network_changed(self, _monitor: Gio.NetworkMonitor, available: bool) -> None:
        if available and self._reconnect_timer is not None:
            self._reconnect_attempts = 0
            self._schedule_reconnect(1)

    def _cancel_reconnect(self) -> None:
        if self._reconnect_timer is not None:
            GLib.source_remove(self._reconnect_timer)
            self._reconnect_timer = None
        self._reconnect_ip = None
        self._reconnect_attempts = 0
        self._waking = False

    def _start_remote_pairing(self, ip: str) -> bool:
        """Ask the TV to show a pairing code, then prompt the user for it."""
        if self._pairing_flow:
            self._pairing_flow.cancel()

        def on_finished(success: bool, message: str | None) -> None:
            if flow is self._pairing_flow:
                self._pairing_flow = None
            if success:
                self._toast(_("Paired with TV"))
                self._connect_ip(ip, silent=True, protocol="remote")
            elif message:
                self._toast(message)

        flow = PinPairingFlow(
            self, ip,
            on_finished=on_finished,
            on_status=self._set_status,
        )
        self._pairing_flow = flow
        flow.start()
        return False

    def _on_connect_success_ui(
        self,
        ip: str,
        client: AdbTcpClient,
        device_info: DeviceInfo,
        scrcpy: ScrcpyServerController | AdbShellInput | None = None,
    ) -> None:
        """Use this ADB connection; scrcpy is its input channel if that is already open."""
        self._cancel_reconnect()
        self._adb = client
        self._connected_info = device_info
        self._set_connected(True, ip=ip)
        self._remote_panel.update_device_info(device_info, ip, protocol="adb")
        self._save_last_device(ip, device_info)
        self._settings.set_string("last-connection-protocol", "adb")
        self._remember_device(ip, device_info, "adb")
        if not self._connect_silent:
            self._toast(_("Successfully connected to {ip}!").format(ip=ip))
        self._connect_silent = False

        if scrcpy:
            scrcpy.set_disconnect_handler(lambda: GLib.idle_add(self._on_scrcpy_disconnected, scrcpy))
            self._on_scrcpy_connected(scrcpy)
        else:
            # Start scrcpy in background for low-latency input
            self._start_scrcpy_async(ip)

    def _start_scrcpy_async(self, ip: str) -> None:
        """Start scrcpy-server controller in background thread for low-latency input.
        
        This uses direct communication with scrcpy-server on the device,
        which means NO WINDOW is opened - all control happens in the background.
        """
        adb = self._adb

        def on_connected(scrcpy: ScrcpyServerController) -> bool:
            if adb is self._adb:
                self._on_scrcpy_connected(scrcpy)
            else:
                self._close_in_background(scrcpy)  # switched to another device meanwhile
            return False

        def on_fallback(fallback: AdbShellInput) -> bool:
            if adb is self._adb:
                self._on_scrcpy_connected(fallback)
                self._toast(_("Fast input isn't available on this TV, so it will respond slowly"))
            else:
                self._close_in_background(fallback)
            return False

        def on_failed() -> bool:
            if adb is self._adb:
                self._handle_connection_drop()
            return False

        def start_fallback() -> None:
            """Send keys with shell commands, as scrcpy-server doesn't run on the TV."""
            client = AdbTcpClient(ip, port=5555, timeout_s=8.0)
            try:
                client.connect()
            except Exception as e:
                logger.warning(f"Could not open a connection for shell input: {e}")
                GLib.idle_add(on_failed)
                return
            fallback = AdbShellInput(client)
            fallback.set_disconnect_handler(lambda: GLib.idle_add(self._on_scrcpy_disconnected, fallback))
            GLib.idle_add(on_fallback, fallback)

        def worker():
            try:
                scrcpy = ScrcpyServerController(adb)
                scrcpy.set_disconnect_handler(
                    lambda: GLib.idle_add(self._on_scrcpy_disconnected, scrcpy)
                )
                scrcpy.connect()
                GLib.idle_add(on_connected, scrcpy)
            except Exception as e:
                logger.warning(f"scrcpy-server connection failed: {e}")
                start_fallback()

        threading.Thread(target=worker, name="scrcpy-connect", daemon=True).start()

    def _on_scrcpy_connected(self, scrcpy: ScrcpyServerController | AdbShellInput | AtvRemoteClient) -> None:
        """Called when the input channel (scrcpy-server or remote protocol) is ready."""
        self._scrcpy = scrcpy
        self._update_touchpad()
        # Enable buttons when scrcpy is ready
        if self._connected_ip:
            self._remote_panel.set_sensitive(True)
            # Update MPRIS with device connection (get device name if available)
            device_name = self._connected_device_model() or "Android TV"
            self._mpris.set_device_connected(True, device_name)

            # Start MPRIS media info polling (every 3 seconds). Needs ADB.
            if self._adb:
                self._start_mpris_media_polling()
                device_id = self._device_id(self._connected_ip)
                if device_id not in self._apps_fetched:
                    self._fetch_apps(self._adb, device_id)
        self._set_status(None)  # Hide status on success
        if scrcpy is self._remote_client:
            logger.info("Input ready via Android TV Remote protocol (PIN pairing)")
        elif isinstance(scrcpy, AdbShellInput):
            logger.info("Input ready via shell commands (ADB)")
        else:
            logger.info("Input ready via scrcpy-server (ADB)")
        
        # Fetch initial volume level
        self._update_volume_slider()
        
        # Check if device supports TV Input in background
        self._check_tv_input_support_async()
        
        # Connect to the TV that the Input button controls, if one is configured
        self._reconnect_tv()

    def _check_tv_input_support_async(self) -> None:
        """Check if connected device has TV Input support in background thread."""
        self._input_hint_shown = False
        adb = self._adb
        if not adb:
            # PIN pairing mode can't query the device; use a result saved
            # from an earlier ADB connection, if any.
            self._on_tv_input_support_checked(self._load_input_support())
            return

        # Don't treat this device like the previous one until the check is done
        saved = self._load_input_support()
        if saved is not None:
            self._on_tv_input_support_checked(saved)

        def on_checked(has_support: bool, remember: bool) -> bool:
            if adb is self._adb:  # not switched to another device meanwhile
                self._on_tv_input_support_checked(has_support, remember)
            return False

        def worker():
            try:
                has_support = adb.has_tv_input_support()
                GLib.idle_add(on_checked, has_support, True)
            except Exception as e:
                logger.debug(f"Failed to check TV Input support: {e}")
                # Assume supported if check fails
                GLib.idle_add(on_checked, True, False)
        
        threading.Thread(target=worker, name="tv-input-check", daemon=True).start()

    def _on_tv_input_support_checked(self, has_support: bool | None, remember: bool = False) -> bool:
        """Called when TV Input support check completes.
        
        Args:
            has_support: Whether the device has native TV Input support (None = unknown).
            remember: Save the result for later PIN pairing connections.
            
        Returns:
            False for GLib.idle_add compatibility.
        """
        self._device_has_input_support = has_support
        if remember and has_support is not None:
            self._save_input_support(has_support)
        
        if has_support is False:
            # Device doesn't support Input - dim the button
            self._remote_panel.set_input_button_dimmed(True)
            logger.info("Connected device doesn't support TV Input - button dimmed")
        else:
            self._remote_panel.set_input_button_dimmed(False)
        
        return False

    def _connected_device_model(self) -> str:
        if self._remote_client and self._remote_client.device_info:
            return self._remote_client.device_info.model or ""
        return self._settings.get_string("last-connected-device-model")

    def _load_input_support(self) -> bool | None:
        return load_input_support(self._settings, self._connected_ip, self._connected_device_model())

    def _save_input_support(self, has_support: bool) -> None:
        save_input_support(self._settings, self._connected_ip, self._connected_device_model(), has_support)

    def _show_input_device_hint(self) -> None:
        """After Input was sent to a device whose Input support is unknown, offer the device picker."""
        if self._input_hint_shown:
            return
        self._input_hint_shown = True
        toast = Adw.Toast(title=_("Nothing happened? Choose a device with TV inputs."), timeout=6)
        toast.set_button_label(_("Choose…"))
        toast.connect("button-clicked", lambda *_: self._open_input_device_dialog())
        self._toast_overlay.add_toast(toast)

    def _on_scrcpy_disconnected(self, scrcpy: ScrcpyServerController | AdbShellInput) -> bool:
        """Called when scrcpy disconnects unexpectedly."""
        if scrcpy is self._scrcpy:
            logger.info("scrcpy disconnected")
            self._handle_connection_drop()
        return False

    def _on_connect_failed_ui(self, msg: str) -> None:
        self._set_connected(False)
        self._set_status(None)  # Hide status on failure
        self._toast(msg)

    def _on_connect_done_ui(self) -> None:
        self._connect_thread = None
        self._connecting_ip = None

    def _on_disconnect(self, *_args) -> None:
        if self._connect_thread:
            self._toast(_("Still connecting…"))
            return
        self._cancel_reconnect()
        # Cancel any pending volume refresh
        if self._volume_refresh_timeout_id is not None:
            GLib.source_remove(self._volume_refresh_timeout_id)
            self._volume_refresh_timeout_id = None
        self._set_connected(False)
        self._toast(_("Disconnected from device."))

    def _on_key_pressed(self, _controller: Gtk.EventControllerKey, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        """Handle global keyboard shortcuts with long-press support.
        
        For most shortcuts (except D-pad directions), we start a timer on key-press.
        If the key is released before 500ms, it's a normal short press.
        If held for 500ms+, it triggers a long-press action.
        """
        if self.get_visible_dialog():
            return False  # the key is for the dialog, e.g. a new shortcut

        # Prepare lower-case keyval for fallback (handling Caps Lock)
        lower_keyval = Gdk.keyval_to_lower(keyval)
        repeat = self._held_keyval == keyval

        # Ignore keyboard shortcuts if scrcpy is not ready, except the window's own
        # and Power, which wakes the TV
        scrcpy = self._scrcpy
        ready = bool(scrcpy and scrcpy.connected)
        typing = ready and self._remote_panel.keyboard_focused
        if not typing and lower_keyval == Gdk.KEY_v and state & _COMMAND_MODIFIERS == Gdk.ModifierType.CONTROL_MASK:
            self._held_keyval = keyval
            if not repeat:
                self._paste_link()
            return True

        if not ready:
            if state & _COMMAND_MODIFIERS:
                return False
            if (self._key_map.get(keyval) or self._key_map.get(lower_keyval)) == "KEYCODE_POWER":
                self._held_keyval = keyval
                if not repeat:
                    self._on_power()
                return True
            return self._run_window_action(keyval, repeat=repeat)

        if state & _COMMAND_MODIFIERS:
            if typing and state & Gdk.ModifierType.CONTROL_MASK and lower_keyval == Gdk.KEY_v:
                self._paste_clipboard()
                return True
            return False  # e.g. Ctrl+Q: not a key for the TV

        # If keyboard input mode is active, handle keys here (before Entry can consume them)
        if typing:
            self._held_keyval = keyval
            if self._remote_panel.handle_keyboard_key(keyval, repeat=repeat):
                return True
            # Keys that type nothing, e.g. F11, keep their action
            return self._run_window_action(keyval, repeat=repeat)

        # If an entry/editable is focused (e.g., in DeviceDialog), don't intercept keys
        focus = self.get_focus()
        if focus and isinstance(focus, (Gtk.Editable, Gtk.Entry)):
            return False

        if self._run_window_action(keyval, repeat=repeat):
            return True

        # Handle focus keyboard shortcut (configurable) - no long-press needed
        if keyval in self._focus_keyboard_keys or lower_keyval in self._focus_keyboard_keys:
            self._remote_panel.focus_keyboard()
            return True

        # Handle search shortcut (sends text "s" for YouTube search, then activates keyboard) - no long-press
        if keyval in self._search_keys or lower_keyval in self._search_keys:
            self._on_remote_text("s")
            self._remote_panel.focus_keyboard()
            return True

        # Handle notifications shortcut (opens notification panel) - no long-press needed
        if keyval in self._notifications_keys or lower_keyval in self._notifications_keys:
            self._remote_panel.flash_notifications_button()
            self._on_notifications()
            return True

        # Handle keyboard shortcuts
        # Check original keyval first, then fallback to lower-case (ignores Caps Lock)
        keycode = self._key_map.get(keyval) or self._key_map.get(lower_keyval)

        if keycode:
            if keycode == "KEYCODE_TV_INPUT" and self._tv_scrcpy_required:
                return True  # Ignore keypress while TV scrcpy is connecting

            # D-pad directions: send immediately (they have their own repeat behavior)
            if keycode in ("KEYCODE_DPAD_UP", "KEYCODE_DPAD_DOWN", "KEYCODE_DPAD_LEFT", "KEYCODE_DPAD_RIGHT",
                           "KEYCODE_VOLUME_UP", "KEYCODE_VOLUME_DOWN"):
                self._held_keyval = keyval
                if not repeat:
                    self._remote_panel.flash_button(keycode)
                self._on_remote_keyevent(keycode, repeat=repeat)
                return True
            
            # All other keycodes: start long-press timer
            self._start_kb_long_press_timer(keyval, keycode)
            return True
        return False
    
    def _run_window_action(self, keyval: int, *, repeat: bool) -> bool:
        """Run the window's action for this key, once per press; returns whether there is one."""
        action = self._window_action_keys.get(keyval) or self._window_action_keys.get(Gdk.keyval_to_lower(keyval))
        if not action:
            return False
        self._held_keyval = keyval
        if repeat:
            return True
        # Does nothing while disabled, like the menu item
        if not (package := app_package(action)):
            self.lookup_action(action).activate(None)
        elif self.lookup_action("open-app").get_enabled():
            self._open_app_by_key(package)
        return True

    def _start_kb_long_press_timer(self, keyval: int, keycode: str) -> None:
        """Start the keyboard long-press timer for a key.
        
        If the same key is already being tracked (auto-repeat), don't restart the timer.
        """
        lower_keyval = Gdk.keyval_to_lower(keyval)
        
        # If we're already tracking this same key, don't restart timer (auto-repeat)
        if self._kb_long_press_keyval is not None:
            tracked_lower = Gdk.keyval_to_lower(self._kb_long_press_keyval)
            if lower_keyval == tracked_lower:
                # Same key, ignore auto-repeat
                return
        
        # Stop any existing timer for different key
        self._stop_kb_long_press_timer()
        
        # Store state
        self._kb_long_press_keyval = keyval
        self._kb_long_press_keycode = keycode
        self._kb_long_press_triggered = False
        
        # Start timer (500ms for long-press)
        self._kb_long_press_timer_id = GLib.timeout_add(500, self._on_kb_long_press_fired)
    
    def _on_kb_long_press_fired(self) -> bool:
        """Called when keyboard long-press timer fires (500ms held)."""
        self._kb_long_press_triggered = True
        
        if self._kb_long_press_keycode:
            # Flash button and send long-press
            self._remote_panel.flash_button(self._kb_long_press_keycode)
            self._on_remote_long_press(self._kb_long_press_keycode)
        
        self._kb_long_press_timer_id = None
        return False  # Don't repeat
    
    def _stop_kb_long_press_timer(self) -> None:
        """Stop the keyboard long-press timer and clear state."""
        if self._kb_long_press_timer_id is not None:
            GLib.source_remove(self._kb_long_press_timer_id)
            self._kb_long_press_timer_id = None
    
    def _on_key_released(self, _controller: Gtk.EventControllerKey, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> None:
        """Handle key release for long-press detection.
        
        If the key was released before the long-press timer fired,
        send the normal keyevent. If long-press was already triggered,
        do nothing (the long-press callback already handled it).
        """
        lower_keyval = Gdk.keyval_to_lower(keyval)
        self._held_keyval = None
        
        # Check if this is the key we're tracking for long-press
        if self._kb_long_press_keyval is None:
            return
        
        # Match either original or lower-case keyval
        if keyval != self._kb_long_press_keyval and lower_keyval != Gdk.keyval_to_lower(self._kb_long_press_keyval):
            return
        
        keycode = self._kb_long_press_keycode
        was_triggered = self._kb_long_press_triggered
        
        # Stop timer and clear state
        self._stop_kb_long_press_timer()
        self._kb_long_press_keyval = None
        self._kb_long_press_keycode = None
        self._kb_long_press_triggered = False
        
        # If long-press was already triggered, don't send normal keyevent
        if was_triggered:
            return
        
        # Short press - send normal keyevent
        if keycode:
            self._remote_panel.flash_button(keycode)
            if keycode == "KEYCODE_POWER":
                self._on_power()
            else:
                self._on_remote_keyevent(keycode)

    _KEY_REPEAT_INTERVAL_S = 0.08

    def _on_remote_keyevent(self, keycode: str, *, repeat: bool = False) -> bool | None:
        """Send a key event to the device using scrcpy-server.

        Requires scrcpy-server connection for low-latency input (~35-70ms).
        Special handling: If keycode is KEYCODE_TV_INPUT and TV scrcpy is connected,
        send command directly to TV device for faster response.

        Repeats of a held key are dropped rather than queued when the TV can't
        keep up, so it stops moving as soon as the key is released. Returns False
        for a dropped one.
        """
        # Special handling for Input button
        if keycode == "KEYCODE_TV_INPUT":
            tv_ip = self._settings.get_string("tv-ip")
            
            # If device doesn't support Input and no TV IP configured, show device selection dialog
            if self._device_has_input_support is False and (not tv_ip or not tv_ip.strip() or tv_ip.strip() == self._connected_ip):
                self._open_input_device_dialog()
                return
            
            # If TV IP is configured and different from connected device, open TV remote dialog
            if tv_ip and tv_ip.strip() and tv_ip.strip() != self._connected_ip:
                if self._tv_needs_pairing:
                    self._open_input_device_dialog()
                    return
                if not self._tv_scrcpy or not self._tv_scrcpy.connected:
                    # Connection dropped (or never came up): reconnect, then open the dialog
                    if not self._tv_scrcpy_required:
                        self._pending_tv_remote_dialog_ip = tv_ip.strip()
                        self._tv_discovery_attempted = False
                        self._reconnect_tv()
                    return
                # Open dialog - it will send Input command automatically when connected
                self._open_tv_remote_dialog(tv_ip.strip())
                return
        
        scrcpy = self._scrcpy
        if not scrcpy or not scrcpy.connected:
            self._toast(_("Device is not connected."))
            return

        if repeat:
            now = time.monotonic()
            if scrcpy.busy or now - self._last_repeat_time < self._KEY_REPEAT_INTERVAL_S:
                return False
            self._last_repeat_time = now

        if self._refuse_adb_only_key(keycode):
            return

        try:
            scrcpy.send_keycode(keycode)

            if keycode == "KEYCODE_TV_INPUT" and self._device_has_input_support is None:
                self._show_input_device_hint()

            # Optimistically update Play/Pause state in UI and MPRIS
            if keycode == "KEYCODE_MEDIA_PLAY_PAUSE":
                current = self._mpris._playback_status
                self._show_playback_status("Paused" if current == "Playing" else "Playing")
            
            # Update volume state in UI when volume keys are pressed
            if not self._remote_panel.volume_known:
                pass  # shown once the TV has reported it
            elif keycode == "KEYCODE_VOLUME_MUTE":
                self._last_volume_change_time = time.time()
                self._remote_panel.toggle_mute()
                self._schedule_volume_refresh()
            elif keycode == "KEYCODE_VOLUME_UP":
                self._last_volume_change_time = time.time()
                self._current_volume = min(self._current_volume + 1, self._remote_panel.volume_max)
                self._remote_panel.update_volume(self._current_volume, self._remote_panel.volume_max, False)
                self._schedule_volume_refresh()
            elif keycode == "KEYCODE_VOLUME_DOWN":
                self._last_volume_change_time = time.time()
                self._current_volume = max(self._current_volume - 1, 0)
                self._remote_panel.update_volume(self._current_volume, self._remote_panel.volume_max, False)
                self._schedule_volume_refresh()
        except Exception as e:
            logger.error(f"scrcpy keyevent failed: {e}")
            self._toast(_("Failed to send command to TV."))

    def _refuse_adb_only_key(self, keycode: str) -> bool:
        """Tell the user if this key doesn't work with the current connection."""
        if keycode not in _ADB_ONLY_KEYS or not self._remote_client:
            return False
        self._toast(_(_ADB_ONLY_KEYS[keycode]))
        return True

    def _update_adb_only_buttons(self) -> None:
        """Fade the buttons that don't work over PIN pairing."""
        self._remote_panel.set_adb_only_buttons(_ADB_ONLY_KEYS if self._remote_client else (), self._settings)
        if self._remote_client:
            self._open_app_btn.add_css_class("dimmed-button")
        else:
            self._open_app_btn.remove_css_class("dimmed-button")
        self._update_open_app_tooltip()

    def _on_remote_long_press(self, keycode: str) -> None:
        """Send a long-press event to the device using scrcpy-server.
        
        This is used for the OK/Enter button to trigger context menus on Android TV.
        For example, long-pressing on an app in the app drawer opens the app options menu.
        
        The long-press is sent in a background thread to avoid blocking the UI.
        """
        scrcpy = self._scrcpy
        if not scrcpy or not scrcpy.connected:
            self._toast(_("Device is not connected."))
            return
        if self._refuse_adb_only_key(keycode):
            return

        def worker():
            try:
                # Send long-press (600ms hold time for reliable detection)
                scrcpy.send_long_press(keycode, duration_ms=600)
                logger.debug(f"Long-press sent: {keycode}")
            except Exception as e:
                logger.error(f"scrcpy long-press failed: {e}")
                GLib.idle_add(self._toast, _("Failed to send long-press to TV."))
        
        # Run in background thread to avoid UI freeze
        threading.Thread(target=worker, name="long-press", daemon=True).start()

    def _on_power_button_pressed(self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float) -> None:
        """Handle power button press - start long-press timer."""
        self._stop_power_long_press_timer()
        self._power_long_press_triggered = False
        self._power_long_press_timer_id = GLib.timeout_add(500, self._on_power_long_press_fired)
    
    def _on_power_button_released(self, gesture: Gtk.GestureClick, n_press: int, x: float, y: float) -> None:
        """Handle power button release."""
        if not self._power_long_press_triggered:
            self._on_power()
        self._stop_power_long_press_timer()
    
    def _on_power_button_unpaired_release(self, gesture: Gtk.GestureClick, x: float, y: float, button: int, sequence) -> None:
        """Handle unpaired release of power button."""
        self._stop_power_long_press_timer()
    
    def _on_power_long_press_fired(self) -> bool:
        """Called when power button long-press timer fires (500ms held)."""
        self._power_long_press_triggered = True
        self._on_remote_long_press("KEYCODE_POWER")
        self._power_long_press_timer_id = None
        return False
    
    def _stop_power_long_press_timer(self) -> None:
        """Stop the power button long-press timer."""
        if self._power_long_press_timer_id is not None:
            GLib.source_remove(self._power_long_press_timer_id)
            self._power_long_press_timer_id = None
        self._power_long_press_triggered = False

    def _on_remote_text(self, text: str) -> None:
        """Send text input to the device using scrcpy-server.

        Requires scrcpy-server connection for low-latency input.
        """
        scrcpy = self._scrcpy
        if not scrcpy or not scrcpy.connected:
            self._toast(_("Device is not connected."))
            return

        try:
            scrcpy.send_text(text)
        except Exception as e:
            logger.error(f"scrcpy text input failed: {e}")
            self._toast(_("Failed to send text input to TV."))

    def _on_notifications(self) -> None:
        """Expand the notification panel on the device.
        
        This opens the notification/quick settings panel on Android TV.
        """
        scrcpy = self._scrcpy
        if not scrcpy or not scrcpy.connected:
            self._toast(_("Device is not connected."))
            return

        try:
            scrcpy.expand_notification_panel()
        except Exception as e:
            logger.error(f"Failed to expand notification panel: {e}")
            self._toast(_("Failed to open notifications."))

    def _open_tv_remote_dialog(self, tv_ip: str) -> None:
        """Open the TV remote dialog for controlling the external TV device.
        
        This is used when a TV IP is configured separately from the connected device
        (e.g., when connected to Mi Box but want to control TV Input).
        """
        # Destroy existing dialog if it exists
        if self._tv_remote_dialog:
            self._tv_remote_dialog.destroy()
            self._tv_remote_dialog = None
        
        # Always create a fresh dialog, passing TV scrcpy for fast commands
        self._tv_remote_dialog = TvRemoteDialog(self, tv_ip, self._settings, self._tv_scrcpy, self._tv_device_info)
        self._tv_remote_dialog.present()

    def _open_input_device_dialog(self) -> None:
        """Open the Input Device Selection dialog.
        
        This is shown when the connected device doesn't support TV Input
        and no alternative TV is configured. Allows user to select
        a device with Input support from discovered devices.
        """
        # Close existing dialog if any
        if self._input_device_dialog:
            self._input_device_dialog.close()
            self._input_device_dialog = None
        
        self._input_device_dialog = InputDeviceDialog(
            self._settings,
            connected_ip=self._connected_ip,
            connected_has_inputs=self._device_has_input_support if self._connected_ip else None,
            on_device_selected=self._on_input_device_selected,
            on_use_connected=self._clear_input_target,
        )
        dialog = self._input_device_dialog
        dialog.connect("closed", lambda *_: self._input_device_dialog is dialog and setattr(self, "_input_device_dialog", None))
        self._input_device_dialog.present(self)

    def _on_input_device_selected(self, ip: str, protocol: str, manufacturer: str, model: str) -> None:
        """Called when the user picks the TV that the Input button controls."""
        self._ip_discovery_in_progress = True  # don't let changed::tv-ip reconnect too
        try:
            self._settings.set_string("tv-connection-protocol", protocol)
            self._settings.set_string("tv-device-name", manufacturer)
            self._settings.set_string("tv-device-model", model)
            self._settings.set_string("tv-ip", ip)
        finally:
            self._ip_discovery_in_progress = False
        self._tv_device_info = None  # belonged to the previous TV
        self._toast(_("Input button now controls {device}").format(device=self._tv_display_name()))
        if self._scrcpy and self._scrcpy.connected and ip != self._connected_ip:
            # Open the TV's input menu once connected
            self._pending_tv_remote_dialog_ip = ip
            self._reconnect_tv()

    def _forget_device(self, ip: str) -> None:
        """Drop everything saved about a device, disconnecting from it if needed."""
        settings = self._settings
        devices = [d for d in self._load_stored_devices() if d.get("ip") != ip]
        settings.set_string("discovered-devices", json.dumps(devices))
        if settings.get_string("last-connected-ip") == ip:
            for key in ("last-connected-ip", "last-connected-device-name", "last-connected-device-model"):
                settings.set_string(key, "")
        if self._reconnect_ip == ip:
            self._cancel_reconnect()
            self._set_status(None)
        if self._connected_ip == ip:
            self._set_connected(False)
        if self._standby and self._standby.ip == ip:
            self._close_standby()
        if settings.get_string("tv-ip") == ip:
            self._clear_input_target()
        self._update_reconnect_banner()

    def _clear_input_target(self) -> None:
        """Send the Input button to the connected device again."""
        self._ip_discovery_in_progress = True
        try:
            self._settings.set_string("tv-ip", "")
            self._settings.set_string("tv-device-name", "")
            self._settings.set_string("tv-device-model", "")
        finally:
            self._ip_discovery_in_progress = False
        self._reconnect_tv()
        self._toast(_("Input button now controls the connected device"))

    def _tv_display_name(self) -> str:
        info = self._tv_device_info
        manufacturer = (info.manufacturer if info else "") or self._settings.get_string("tv-device-name")
        model = (info.model if info else "") or self._settings.get_string("tv-device-model")
        name = f"{manufacturer} {model}".strip()
        return name or self._settings.get_string("tv-ip") or _("the TV")

    def _update_input_target_ui(self) -> None:
        tv_ip = self._settings.get_string("tv-ip").strip()
        routed = bool(tv_ip) and tv_ip != self._connected_ip
        self._remote_panel.set_input_target(self._tv_display_name() if routed else None)

    def _paste_clipboard(self) -> None:
        """Read text from clipboard and send it to the device."""
        display = Gdk.Display.get_default()
        if not display:
            return
        clipboard = display.get_clipboard()
        # In Gtk 4, clipboard reading is asynchronous
        clipboard.read_text_async(None, self._on_clipboard_read_ready, None)

    def _on_clipboard_read_ready(self, clipboard: Gdk.Clipboard, result: Gio.AsyncResult, _data: None) -> None:
        """Callback for clipboard.read_text_async."""
        try:
            text = clipboard.read_text_finish(result)
            if text:
                self._on_remote_text(text)
                # Display pasted text in the keyboard entry
                self._remote_panel.append_text(text)
        except Exception as e:
            logger.error(f"Failed to read clipboard: {e}")

    def _update_volume_slider(self) -> None:
        """Fetch volume level from device and update the slider."""
        if self._remote_client:
            # The TV pushes volume changes itself; use the latest report.
            self._on_remote_state_changed(self._remote_client)
            return
        adb = self._adb
        if not adb or not adb.connected:
            return
        
        def on_done(*volume) -> bool:
            if adb is self._adb:  # not switched to another device meanwhile
                self._on_volume_fetched(*volume)
            return False

        def worker():
            try:
                current, max_vol, is_muted = adb.get_volume_level()
            except Exception as e:
                if adb is self._adb:  # not just disconnected
                    logger.error(f"Failed to get volume level: {e}")
                return
            GLib.idle_add(on_done, current, max_vol, is_muted)
        
        threading.Thread(target=worker, daemon=True).start()

    def _on_volume_fetched(self, current: int, max_vol: int, is_muted: bool) -> None:
        """Called when volume level is fetched from device."""
        # Skip updating if user recently changed volume (within 1 second)
        # This prevents the slider from jumping back to old values
        if time.time() - self._last_volume_change_time < 1.0:
            return
        
        self._current_volume = current
        self._remote_panel.update_volume(current, max_vol, is_muted)
        # Update MPRIS volume (0.0 to 1.0 range)
        if max_vol > 0:
            mpris_volume = current / max_vol
            self._mpris.set_volume(mpris_volume)

    def _on_volume_change(self, new_volume: int) -> None:
        """Handle volume slider change.
        
        Since Android doesn't have a direct "set volume" command via scrcpy,
        we send VOLUME_UP or VOLUME_DOWN events to adjust the volume.
        """
        scrcpy = self._scrcpy
        if not scrcpy or not scrcpy.connected:
            return
        
        # Record the time of this volume change
        self._last_volume_change_time = time.time()
        
        diff = new_volume - self._current_volume
        if diff == 0:
            return
            
        keycode = "KEYCODE_VOLUME_UP" if diff > 0 else "KEYCODE_VOLUME_DOWN"
        
        try:
            for _ in range(abs(diff)):
                scrcpy.send_keycode(keycode)
            self._current_volume = new_volume
            self._mpris.set_volume(new_volume / self._remote_panel.volume_max)
            # Schedule debounced refresh to sync with actual device volume
            self._schedule_volume_refresh()
        except Exception as e:
            logger.error(f"Failed to adjust volume: {e}")

    def _schedule_volume_refresh(self) -> None:
        """Schedule a debounced volume refresh from the device.
        
        Cancels any pending refresh and schedules a new one after 1 second.
        This ensures that rapid volume changes don't trigger multiple refreshes,
        and only the final state is synced with the device.
        """
        # Cancel any pending refresh
        if self._volume_refresh_timeout_id is not None:
            GLib.source_remove(self._volume_refresh_timeout_id)
            self._volume_refresh_timeout_id = None
        
        # Schedule new refresh after 1 second
        self._volume_refresh_timeout_id = GLib.timeout_add(
            1000,  # 1 second
            self._on_volume_refresh_timeout
        )

    def _on_volume_refresh_timeout(self) -> bool:
        """Called after 1 second of no volume changes to sync with device.
        
        Returns:
            False to prevent the timeout from repeating.
        """
        self._volume_refresh_timeout_id = None
        self._update_volume_slider()
        return False  # Don't repeat

    def _start_tv_scrcpy_async(self, tv_ip: str) -> None:
        """Start scrcpy-server for TV Input Routing in background.
        
        This establishes a second scrcpy connection to the TV device specified
        in settings, enabling faster Input button operations.
        """
        # Get expected TV device model for verification
        expected_tv_model = self._saved_model("tv-device-model")
        
        protocol = self._settings.get_string("tv-connection-protocol")
        generation = self._tv_generation

        def on_ui(callback, *args) -> None:
            """Run callback on the UI thread, unless this attempt is outdated."""
            def run() -> bool:
                if generation == self._tv_generation:
                    callback(*args)
                else:
                    self._close_in_background(*(a for a in args if hasattr(a, "disconnect")))
                return False
            GLib.idle_add(run)

        def remote_worker():
            client = AtvRemoteClient(tv_ip, client_name=remote_client_name())
            try:
                client.connect()
            except AtvNotPairedError:
                logger.warning(f"TV {tv_ip} is no longer paired")
                on_ui(self._on_tv_not_paired)
                return
            except AtvRemoteError as e:
                logger.warning(f"TV remote connection failed for {tv_ip}: {e}")
                on_ui(self._on_tv_scrcpy_failed)
                return
            info = client.device_info or DeviceInfo(manufacturer="", model="", version="")
            if expected_tv_model and info.model and info.model != expected_tv_model:
                logger.info(f"TV device model mismatch: expected '{expected_tv_model}', got '{info.model}'.")
                client.disconnect()
                on_ui(self._on_tv_scrcpy_failed)
                return
            client.set_disconnect_handler(lambda: GLib.idle_add(self._on_tv_client_lost, client))
            on_ui(self._on_tv_scrcpy_connected, tv_ip, None, client, info)

        def worker():
            if protocol == "remote":
                remote_worker()
                return
            tv_client = AdbTcpClient(tv_ip, port=5555, timeout_s=8.0)
            try:
                tv_client.connect()
                
                # Get device info for display in dialog
                tv_device_info = tv_client.get_device_info()
                
                # Verify device model matches expected TV device
                if expected_tv_model and tv_device_info.model != expected_tv_model:
                    logger.info(
                        f"TV device model mismatch: expected '{expected_tv_model}', "
                        f"got '{tv_device_info.model}'. Starting discovery."
                    )
                    try:
                        tv_client.disconnect()
                    except Exception:
                        pass
                    on_ui(self._on_tv_scrcpy_failed)
                    return
                
                # Create scrcpy controller for TV
                tv_scrcpy = ScrcpyServerController(tv_client)
                tv_scrcpy.connect()
                
                on_ui(self._on_tv_scrcpy_connected, tv_ip, tv_client, tv_scrcpy, tv_device_info)
            except Exception as e:
                logger.warning(f"TV scrcpy connection failed for {tv_ip}: {e}")
                tv_client.disconnect()
                on_ui(self._on_tv_scrcpy_failed)
        
        threading.Thread(target=worker, name="tv-scrcpy-connect", daemon=True).start()
    
    def _on_tv_scrcpy_connected(
        self,
        tv_ip: str,
        tv_adb: AdbTcpClient | None,
        tv_scrcpy: ScrcpyServerController | AdbShellInput | AtvRemoteClient,
        tv_device_info: DeviceInfo,
    ) -> None:
        """Called when the connection to the TV for Input routing is ready (ADB or PIN pairing)."""
        self._tv_adb = tv_adb
        self._tv_scrcpy = tv_scrcpy
        self._tv_connected_ip = tv_ip
        self._tv_device_info = tv_device_info
        self._tv_scrcpy_required = False  # Connection established
        self._tv_needs_pairing = False
        # Enable Input button now that TV scrcpy is ready
        self._remote_panel.set_input_button_sensitive(True)
        # Update tooltip to show connected TV device (manufacturer + model)
        # Save TV device info to settings (keep what we have if the TV reports nothing)
        if tv_device_info and tv_device_info.model:
            self._settings.set_string("tv-device-name", tv_device_info.manufacturer or "")
            self._settings.set_string("tv-device-model", tv_device_info.model)
        device_name = self._tv_display_name()
        self._update_input_target_ui()
        kind = "ADB" if tv_adb else "PIN pairing"
        logger.info(f"Connected to TV {tv_ip} ({device_name}) over {kind} for the Input button")
        
        self._remember_device(tv_ip, tv_device_info, "adb" if tv_adb else "remote")
        
        # If we have a pending TV remote dialog to open, do it now
        if self._pending_tv_remote_dialog_ip:
            ip = self._pending_tv_remote_dialog_ip
            self._pending_tv_remote_dialog_ip = None
            self._open_tv_remote_dialog(ip)
    
    def _remember_device(self, ip: str, info: DeviceInfo, protocol: str) -> None:
        """Save a connected device: for the TV menu, and to find it if its IP changes."""
        entry: dict = {"ip": ip, "protocol": protocol}
        if self._known_model(info.model):
            entry["model"] = info.model
            entry["device_name"] = f"{info.manufacturer} {info.model}".strip()
        if info.version:
            entry["version"] = info.version
        mac = wol.find_mac(ip)
        if mac:
            entry["mac"] = mac

        devices = self._load_stored_devices()
        for device in devices:
            if device.get("ip") == ip:
                device.update(entry)
                break
        else:
            devices.append(entry)
        self._settings.set_string("discovered-devices", json.dumps(devices))

    def _on_tv_not_paired(self) -> bool:
        """The TV forgot our pairing; the next Input press opens the picker to pair again."""
        self._tv_scrcpy_required = False
        self._pending_tv_remote_dialog_ip = None
        self._remote_panel.set_input_button_sensitive(True)
        self._remote_panel.set_input_target(self._tv_display_name(), status=_("needs pairing"))
        self._tv_needs_pairing = True
        return False

    def _on_tv_client_lost(self, client: AtvRemoteClient) -> bool:
        """The PIN pairing connection to the Input TV dropped; reconnect on the next Input press."""
        if client is not self._tv_scrcpy:
            return False
        logger.info("Connection to the Input TV was lost")
        self._tv_scrcpy = None
        return False

    def _on_tv_scrcpy_failed(self) -> None:
        """Called when TV scrcpy fails to connect.
        
        Triggers IP discovery to find the TV device at its new IP address,
        then retries the connection. Only attempts discovery once per connection
        session to prevent infinite loops if the device is offline.
        """
        # Check if we already tried discovery - if so, the device is likely offline
        if self._tv_discovery_attempted:
            logger.info("TV scrcpy failed after discovery - device likely offline")
            self._tv_scrcpy_required = False
            self._pending_tv_remote_dialog_ip = None
            self._remote_panel.set_input_button_sensitive(True)
            self._remote_panel.set_input_target(self._tv_display_name(), status=_("not reachable"))
            return
        
        self._tv_discovery_attempted = True
        logger.info("TV scrcpy connection failed - starting IP discovery for TV device")
        
        # Keep Input button disabled during discovery
        self._remote_panel.set_input_button_sensitive(False)
        self._remote_panel.set_input_target(self._tv_display_name(), status=_("searching…"))
        
        old_ip = self._settings.get_string("tv-ip")
        model = self._saved_model("tv-device-model")
        protocol = self._settings.get_string("tv-connection-protocol")
        generation = self._tv_generation

        def on_done(new_ip: str | None) -> bool:
            if generation != self._tv_generation:
                return False  # the Input TV or the main connection changed meanwhile
            if new_ip and model and new_ip != old_ip:
                self._ip_discovery_in_progress = True
                self._settings.set_string("tv-ip", new_ip)
                self._ip_discovery_in_progress = False
                self._update_stored_ip(model, old_ip, new_ip)
            self._on_tv_discovery_complete(new_ip)
            return False

        def worker() -> None:
            GLib.idle_add(on_done, self._find_device_ip(model, protocol) if model else None)

        threading.Thread(target=worker, name="tv-ip-discovery", daemon=True).start()

    def _on_tv_discovery_complete(self, new_tv_ip: str | None) -> bool:
        """Called when TV device IP discovery completes.
        
        Args:
            new_tv_ip: New IP for TV device, or None if not found.
            
        Returns:
            False for GLib.idle_add compatibility.
        """
        if new_tv_ip:
            logger.info(f"TV device found at {new_tv_ip}, retrying connection...")
            # Retry TV scrcpy connection with new IP
            self._tv_scrcpy_required = True
            self._remote_panel.set_input_target(self._tv_display_name(), status=_("connecting…"))
            self._start_tv_scrcpy_async(new_tv_ip)
        else:
            # Discovery failed - give up on TV connection
            self._tv_scrcpy_required = False
            self._pending_tv_remote_dialog_ip = None
            self._remote_panel.set_input_button_sensitive(True)
            self._remote_panel.set_input_target(self._tv_display_name(), status=_("not found"))
            logger.info("TV device not found - Input button will use normal mode")
        
        return False

    def _on_tv_ip_setting_changed(self, settings: Gio.Settings, key: str) -> None:
        """Called when TV IP setting changes - reconnect TV scrcpy if needed."""
        # Skip if this change is from IP discovery (to prevent reconnection loop)
        if self._ip_discovery_in_progress:
            return
        self._reconnect_tv()

    def _reconnect_tv(self) -> None:
        """(Re)connect to the TV that the Input button controls, per the settings."""
        settings = self._settings
        self._update_input_target_ui()
        # Only process if we have an active main connection
        if not self._scrcpy or not self._scrcpy.connected:
            return
        
        # Disconnect existing TV scrcpy
        self._tv_generation += 1
        self._close_in_background(self._tv_scrcpy, self._tv_adb)
        self._tv_scrcpy = self._tv_adb = None
        self._tv_device_info = None
        
        # Get new TV IP
        tv_ip = settings.get_string("tv-ip").strip()

        standby = self._standby
        if standby and standby.ip == tv_ip and standby.input.connected:
            # The device we just switched away from is the Input TV
            self._standby = None
            if not standby.adb:
                standby.input.set_disconnect_handler(
                    lambda: GLib.idle_add(self._on_tv_client_lost, standby.input)
                )
            self._on_tv_scrcpy_connected(tv_ip, standby.adb, standby.input, standby.info)
            return
        if tv_ip != self._connected_ip:
            self._close_standby()  # only useful while the Input TV is the connected device

        # Start new connection if TV IP is set and different from connected device
        if tv_ip and tv_ip != self._connected_ip:
            # Disable Input button until TV scrcpy connects
            self._tv_scrcpy_required = True
            self._tv_discovery_attempted = False  # Reset discovery flag for fresh connection attempt
            self._tv_needs_pairing = False
            self._remote_panel.set_input_button_sensitive(False)
            self._remote_panel.set_input_target(self._tv_display_name(), status=_("connecting…"))
            self._start_tv_scrcpy_async(tv_ip)
            logger.info(f"Connecting to Input TV {tv_ip}")
        else:
            # No TV routing needed - enable Input button
            self._tv_scrcpy_required = False
            self._remote_panel.set_input_button_sensitive(True)
            self._tv_needs_pairing = False
            logger.info("Input button controls the connected device")

    # -------------------------------------------------------------------------
    # MPRIS Callbacks - Desktop media control integration
    # -------------------------------------------------------------------------
    
    def _show_playback_status(self, status: str) -> None:
        """Show a playback state right away, then check it against the TV."""
        # A poll that started before the key press would still report the old state
        self._media_state_hold_until = time.monotonic() + 1.0
        self._mpris.set_playback_status(status)
        self._remote_panel.update_now_playing(
            title=self._mpris._track_title,
            artist=self._mpris._track_artist,
            playback_status=status,
        )
        if self._adb:
            GLib.timeout_add(1200, lambda: (self._poll_media_info(), False)[1])

    def _send_media_key(self, keycode: str, button: str, status: str | None = None) -> None:
        """Send a media key from the desktop's media controls."""
        scrcpy = self._scrcpy
        if not scrcpy or not scrcpy.connected:
            return
        try:
            scrcpy.send_keycode(keycode)
        except Exception as e:
            logger.error(f"MPRIS {keycode} failed: {e}")
            return
        self._remote_panel.flash_button(button)
        if status:
            self._show_playback_status(status)

    def _on_mpris_play_pause(self) -> None:
        playing = self._mpris._playback_status == "Playing"
        self._send_media_key(
            "KEYCODE_MEDIA_PLAY_PAUSE", "KEYCODE_MEDIA_PLAY_PAUSE", "Paused" if playing else "Playing"
        )

    def _on_mpris_play(self) -> None:
        self._send_media_key("KEYCODE_MEDIA_PLAY", "KEYCODE_MEDIA_PLAY_PAUSE", "Playing")

    def _on_mpris_pause(self) -> None:
        self._send_media_key("KEYCODE_MEDIA_PAUSE", "KEYCODE_MEDIA_PLAY_PAUSE", "Paused")

    def _on_mpris_stop(self) -> None:
        self._send_media_key("KEYCODE_MEDIA_STOP", "KEYCODE_MEDIA_STOP", "Stopped")

    def _on_mpris_next(self) -> None:
        self._send_media_key("KEYCODE_MEDIA_NEXT", "KEYCODE_MEDIA_NEXT")

    def _on_mpris_previous(self) -> None:
        self._send_media_key("KEYCODE_MEDIA_PREVIOUS", "KEYCODE_MEDIA_PREVIOUS")

    def _on_mpris_volume(self, volume: float) -> None:
        if not self._remote_panel.volume_known:
            return
        maximum = self._remote_panel.volume_max
        level = round(volume * maximum)
        self._on_volume_change(level)
        self._remote_panel.update_volume(level, maximum, False)

    def _on_mpris_raise(self) -> None:
        """Handle MPRIS Raise command - bring window to front."""
        self.present()
    
    def _on_mpris_quit(self) -> None:
        """Handle MPRIS Quit command - close the application."""
        self.get_application().quit()

    # -------------------------------------------------------------------------
    # MPRIS Media Info Polling
    # -------------------------------------------------------------------------
    
    def _start_mpris_media_polling(self) -> None:
        """Start periodic polling for media session info."""
        if self._mpris_poll_timer_id != 0:
            return  # Already polling
        
        # Poll immediately, then every 3 seconds
        self._poll_media_info()
        self._mpris_poll_timer_id = GLib.timeout_add_seconds(3, self._poll_media_info)
    
    def _stop_mpris_media_polling(self) -> None:
        """Stop periodic polling for media session info."""
        if self._mpris_poll_timer_id != 0:
            GLib.source_remove(self._mpris_poll_timer_id)
            self._mpris_poll_timer_id = 0
    
    def _poll_media_info(self) -> bool:
        """Fetch media info and volume from the device; update the panel and MPRIS.
        
        Returns True to continue polling, False to stop.
        """
        adb = self._adb
        if not adb or not adb.connected:
            self._stop_mpris_media_polling()
            return False
        
        if self._media_poll_running:
            return True  # the previous request is still waiting for the TV
        self._media_poll_running = True
        started = time.monotonic()
        known_title = self._youtube_title

        def on_youtube_ids(title: str, ids: list[str]) -> bool:
            if adb is self._adb:
                self._youtube_title, self._youtube_ids = title, ids
            return False

        def on_done(media_info, volume, screen_on: bool | None, ok: bool) -> bool:
            self._media_poll_running = False
            if adb is not self._adb:
                return False  # replaced meanwhile, e.g. by a protocol switch
            if not ok:
                self._handle_connection_drop()
                return False
            if screen_on is not None:
                self._set_tv_off(not screen_on)
            if volume:
                self._on_volume_fetched(*volume)
            if started >= self._media_state_hold_until:
                self._on_media_info_fetched(media_info)
            return False

        def worker():
            try:
                media_info = adb.get_media_session_info()
            except Exception as e:
                logger.debug(f"Failed to fetch media info: {e}")
                GLib.idle_add(on_done, None, None, None, False)
                return
            try:
                volume = adb.get_volume_level()
            except Exception as e:
                logger.debug(f"Failed to fetch the volume: {e}")
                volume = None
            try:
                screen_on = adb.is_screen_on()
            except Exception as e:
                logger.debug(f"Failed to fetch the screen state: {e}")
                screen_on = None
            if youtube.is_youtube(media_info) and media_info.title != known_title:
                # Now, as the TV's log only goes back so far
                try:
                    GLib.idle_add(on_youtube_ids, media_info.title, youtube.recent_video_ids(adb))
                except Exception as e:
                    logger.debug(f"Failed to read the TV's log: {e}")
            GLib.idle_add(on_done, media_info, volume, screen_on, True)
        
        threading.Thread(target=worker, daemon=True).start()
        return True  # Continue polling
    
    def _on_media_info_fetched(self, media_info) -> None:
        """Called when media info is fetched from device."""
        if media_info:
            self._mpris.set_media_info(
                title=media_info.title,
                artist=media_info.artist,
                album=media_info.album,
                playback_status=media_info.playback_state,
                position_ms=media_info.position_ms,
            )
            # Update RemotePanel's Now Playing widget
            self._remote_panel.update_now_playing(
                title=media_info.title,
                artist=media_info.artist,
                playback_status=media_info.playback_state,
            )
            on_open = lambda channel: self._open_on_youtube(media_info, channel)  # noqa: E731
            self._remote_panel.set_now_playing_links(on_open if youtube.is_youtube(media_info) else None)
        else:
            # No active media session - set to stopped with device name
            self._mpris.set_media_info(
                title=None,
                artist=None,
                album=None,
                playback_status="Stopped",
                position_ms=0,
            )
            # Hide the Now Playing widget
            self._remote_panel.update_now_playing(
                title=None,
                artist=None,
                playback_status="Stopped",
            )

    def _open_on_youtube(self, media_info: MediaInfo, channel: bool) -> None:
        """Open the video playing on the TV, or its channel, in the browser."""
        adb, known_ids = self._adb, self._youtube_ids

        def open_url(url: str) -> bool:
            Gtk.UriLauncher.new(url).launch(self, None, on_launched)
            return False

        def on_launched(launcher: Gtk.UriLauncher, result: Gio.AsyncResult) -> None:
            try:
                launcher.launch_finish(result)
            except GLib.Error as e:
                logger.warning(f"Could not open the browser: {e}")
                self._toast(_("Could not open the browser"))

        def worker() -> None:
            ids: list[str] = []
            try:
                # The video may have been logged only after its title appeared
                ids = youtube.recent_video_ids(adb) if adb else []
            except Exception as e:
                logger.debug(f"Failed to read the TV's log: {e}")
            ids = list(dict.fromkeys(ids + known_ids))
            GLib.idle_add(open_url, youtube.find_url(media_info, ids, channel=channel))

        threading.Thread(target=worker, name="open-youtube", daemon=True).start()

    def _handle_connection_drop(self) -> None:
        """Called when a background check (like media polling) detects connection loss.
        
        This handles cases where the network drops or PC wakes from sleep,
        triggering an automatic reconnection attempt.
        """
        # Only act if we think we are still connected
        if not self._connected_ip:
            return

        current_ip = self._connected_ip
        logger.warning(f"Connection lost to {current_ip}. ")
        turned_off, waking = self._tv_off, self._waking
        
        # Disconnect cleanly to update UI and stop polling
        self._set_connected(False)

        if waking:
            self._wake()
            return
        if turned_off:
            return  # expected, and connecting again would turn the TV on

        if not self._settings.get_boolean("auto-reconnect"):
            self._toast(_("Lost connection to {ip}").format(ip=current_ip))
            return

        self._reconnect(current_ip, "adb")
