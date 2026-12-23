"""
Device Discovery and Connection Dialog.

This module provides the DeviceDialog class, a modal dialog for discovering
Android TV devices on the local network and initiating connections. It includes
network scanning functionality and persists discovered devices across sessions.
"""

from __future__ import annotations

import json
import ipaddress

import threading
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402


from ..core.i18n import _, ngettext  # noqa: E402
from ..core.network_info import get_ipv4_interface_networks  # noqa: E402
from ..core.scanner import HostFound, ScanProgress, SubnetScanner  # noqa: E402
from ..core.adb_client import AdbTcpClient  # noqa: E402
from ..core.atv_remote import REMOTE_PORT, is_port_open, probe_device_model  # noqa: E402

ADB_PORT = 5555

PROTOCOL_PORTS = {"adb": ADB_PORT, "remote": REMOTE_PORT}
PROTOCOL_NAMES = {"adb": _("USB debugging (ADB)"), "remote": _("PIN pairing")}

if TYPE_CHECKING:
    from .main_window import MainWindow


class DeviceDialog(Adw.Window):
    """Modal dialog for discovering and connecting to Android TV devices.
    
    Provides:
    - Manual IP address entry for direct connection
    - Network scanning to discover devices with ADB enabled or with the
      Android TV Remote service (PIN pairing, no developer options needed)
    - Persistence of discovered devices across app sessions
    - Device info display (model, Android version)
    """

    def __init__(self, parent: MainWindow) -> None:
        super().__init__(
            transient_for=parent,
            modal=True,
            title=_("Connect to Device"),
            default_width=400,
            default_height=500,
        )
        self._parent = parent
        self._scan_in_progress = False
        self._scan_cancel: threading.Event | None = None
        self._scan_thread: threading.Thread | None = None
        self._found_ips: set[str] = set()
        self._discovered_devices: list[dict[str, str | list[int] | None]] = []
        self._device_rows: dict[str, Adw.ActionRow] = {}
        self._row_buttons: dict[str, Adw.SplitButton] = {}
        # Open ports per device IP: 5555 (ADB) and/or 6466 (Android TV Remote)
        self._device_ports: dict[str, set[int]] = {}
        
        # Pairing state tracking
        self._pairing_in_progress = False
        self._pairing_ip: str | None = None
        self._pairing_timer_id: int | None = None
        self._pairing_button: Gtk.Button | Adw.SplitButton | None = None
        self._pairing_button_label = _("Connect")
        self._ip_entry_button: Adw.SplitButton | None = None

        self._create_actions()
        self._build_ui()
        self._load_discovered_devices()
        self.refresh_current_connection()
        self.connect("close-request", self._on_close_request)
        
        # Add keyboard controller for Escape key
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)

    def _on_close_request(self, *_args) -> bool:
        # Reset pairing state if in progress
        if self._pairing_in_progress:
            self._reset_pairing_state()
        self.hide()
        return True

    def _on_key_pressed(self, _controller: Gtk.EventControllerKey, keyval: int, _keycode: int, _state: Gdk.ModifierType) -> bool:
        """Handle keyboard shortcuts in the dialog."""
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def update_last_ip(self) -> None:
        """Refresh the IP entry with the last connected IP from settings."""
        last_ip = self._parent._settings.get_string("last-connected-ip")
        if last_ip:
            self._ip_entry.set_text(last_ip)
        self.refresh_current_connection()

    def _create_actions(self) -> None:
        group = Gio.SimpleActionGroup()
        # Target: (ip, protocol); an empty ip means the IP typed in the entry.
        connect_with = Gio.SimpleAction.new("connect-with", GLib.VariantType.new("(ss)"))
        connect_with.connect("activate", self._on_connect_with_action)
        group.add_action(connect_with)
        forget = Gio.SimpleAction.new("forget", GLib.VariantType.new("s"))
        forget.connect("activate", lambda _action, ip: self._forget_device(ip.get_string()))
        group.add_action(forget)
        self.insert_action_group("dev", group)

    def _connect_button(self, ip: str) -> Adw.SplitButton:
        """A Connect button (automatic protocol) with a menu to pick the protocol."""
        menu = Gio.Menu()
        for protocol in ("adb", "remote"):
            item = Gio.MenuItem.new(_("Connect with {protocol}").format(protocol=PROTOCOL_NAMES[protocol]), None)
            item.set_action_and_target_value("dev.connect-with", GLib.Variant("(ss)", (ip, protocol)))
            menu.append_item(item)
        if ip:
            section = Gio.Menu()
            item = Gio.MenuItem.new(_("Forget Device"), None)
            item.set_action_and_target_value("dev.forget", GLib.Variant("s", ip))
            section.append_item(item)
            menu.append_section(None, section)
        btn = Adw.SplitButton(label=_("Connect"), menu_model=menu)
        btn.set_dropdown_tooltip(_("Choose how to connect"))
        btn.add_css_class("suggested-action")
        return btn

    def refresh_current_connection(self) -> None:
        """Show the connected device and offer to switch it to the other protocol."""
        ip = self._parent._connected_ip
        protocol = self._parent.connection_protocol
        if not ip or not protocol:
            self._current_group.set_visible(False)
            return
        other = "remote" if protocol == "adb" else "adb"
        self._current_row.set_title(GLib.markup_escape_text(ip))
        self._current_row.set_subtitle(GLib.markup_escape_text(_("Connected with {protocol}").format(protocol=PROTOCOL_NAMES[protocol])))
        self._switch_protocol = other
        if self._switch_btn is not self._pairing_button:
            self._switch_btn.set_label(_("Switch to {protocol}").format(protocol=PROTOCOL_NAMES[other]))
            self._switch_btn.set_sensitive(True)
        self._current_group.set_visible(True)

    def _on_switch_clicked(self, btn: Gtk.Button) -> None:
        ip = self._parent._connected_ip
        if ip:
            self._connect_with(ip, self._switch_protocol, btn)

    def _on_connect_with_action(self, _action: Gio.SimpleAction, parameter: GLib.Variant) -> None:
        ip, protocol = parameter.unpack()
        if ip:
            btn = self._row_buttons.get(ip)
        else:
            ip = self._entry_ip()
            btn = self._ip_entry_button
        if ip and btn:
            self._connect_with(ip, protocol, btn)

    def _connect_with(self, ip: str, protocol: str, btn: Gtk.Button | Adw.SplitButton) -> None:
        """Connect with the given protocol, after checking the TV offers it."""
        if self._pairing_in_progress:
            self._parent._toast(_("Already pairing with another device"))
            return
        btn.set_sensitive(False)

        def probe() -> None:
            available = is_port_open(ip, PROTOCOL_PORTS[protocol])
            GLib.idle_add(on_probed, available)

        def on_probed(available: bool) -> bool:
            btn.set_sensitive(True)
            if not available:
                if protocol == "adb":
                    self._parent._toast(_("ADB isn't reachable on {ip}: enable USB debugging and network ADB (port 5555)").format(ip=ip))
                else:
                    self._parent._toast(_("{ip} doesn't offer PIN pairing (Android TV Remote service, port 6466)").format(ip=ip))
            elif protocol == "remote":
                self._connect_remote(ip)
            else:
                self._start_pairing_check(ip, btn)
            return False

        threading.Thread(target=probe, daemon=True).start()

    def _load_discovered_devices(self) -> None:
        """Load previously discovered devices from settings."""
        json_data = self._parent._settings.get_string("discovered-devices")
        if not json_data:
            return
        try:
            devices = json.loads(json_data)
            for device in devices:
                ip = device.get("ip")
                model = device.get("model")
                version = device.get("version")
                device_name = device.get("device_name")
                ports = device.get("ports") or [ADB_PORT]
                if ip:
                    for port in ports:
                        self._on_scan_found_ui(ip, save=False, model=model, version=version, device_name=device_name, port=port)
        except Exception:
            pass

    def _forget_device(self, ip: str) -> None:
        """Remove a device from the list and from the saved settings."""
        if self._pairing_ip == ip:
            self._reset_pairing_state()
        row = self._device_rows.pop(ip, None)
        if row:
            self._device_list.remove(row)
        self._row_buttons.pop(ip, None)
        self._device_ports.pop(ip, None)
        self._found_ips.discard(ip)
        self._discovered_devices = [d for d in self._discovered_devices if d.get("ip") != ip]
        self._save_discovered_devices()
        self._parent._forget_device(ip)
        if self._ip_entry.get_text() == ip:
            self._ip_entry.set_text("")

    def _save_discovered_devices(self) -> None:
        """Save currently found devices to settings."""
        # Keep what this dialog doesn't know: how a device was connected, and
        # devices connected before that are off during a scan.
        stored = {d.get("ip"): d for d in self._parent._load_stored_devices()}
        devices = [
            {**stored.pop(d["ip"], {}), **{k: v for k, v in d.items() if v is not None}}
            for d in self._discovered_devices
        ]
        devices += [d for d in stored.values() if d.get("protocol")]
        json_data = json.dumps(devices)
        self._parent._settings.set_string("discovered-devices", json_data)

    def _build_ui(self) -> None:
        toolbar_view = Adw.ToolbarView()
        self.set_content(toolbar_view)

        header = Adw.HeaderBar()
        toolbar_view.add_top_bar(header)

        self._scan_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self._scan_btn.set_tooltip_text(_("Scan for devices"))
        self._scan_btn.connect("clicked", self._on_scan_clicked)
        header.pack_start(self._scan_btn)

        self._scan_spinner = Gtk.Spinner(spinning=False)
        header.pack_start(self._scan_spinner)

        # Content
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(12)
        content.set_margin_bottom(12)
        content.set_margin_start(12)
        content.set_margin_end(12)
        toolbar_view.set_content(content)

        # Current connection, with a button to switch protocol
        self._current_group = Adw.PreferencesGroup(title=_("Current Connection"))
        self._current_row = Adw.ActionRow()
        self._switch_protocol = "remote"
        self._switch_btn = Gtk.Button(label=_("Switch"))
        self._switch_btn.set_valign(Gtk.Align.CENTER)
        self._switch_btn.connect("clicked", self._on_switch_clicked)
        self._current_row.add_suffix(self._switch_btn)
        self._current_group.add(self._current_row)
        self._current_group.set_visible(False)
        content.append(self._current_group)

        # IP Entry Row
        ip_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._ip_entry = Gtk.Entry(placeholder_text=_("Device IP (e.g. 192.168.1.50)"))
        self._ip_entry.set_input_purpose(Gtk.InputPurpose.URL)
        self._ip_entry.set_hexpand(True)
        self._ip_entry.connect("activate", self._on_connect_clicked)
        
        # Pre-fill with last connected IP if available
        last_ip = self._parent._settings.get_string("last-connected-ip")
        if last_ip:
            self._ip_entry.set_text(last_ip)

        ip_row.append(self._ip_entry)

        self._ip_entry_button = self._connect_button("")
        self._ip_entry_button.connect("clicked", self._on_connect_clicked)
        ip_row.append(self._ip_entry_button)
        content.append(ip_row)



        # Scan Progress
        self._scan_progress = Gtk.ProgressBar(show_text=True)
        self._scan_progress.set_visible(False)
        content.append(self._scan_progress)

        # Device List
        self._device_list = Gtk.ListBox()
        self._device_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._device_list.add_css_class("boxed-list")

        device_scroll = Gtk.ScrolledWindow()
        device_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        device_scroll.set_vexpand(True)
        device_scroll.set_child(self._device_list)
        content.append(device_scroll)

    def _entry_ip(self) -> str | None:
        """The IP typed in the entry, or None (with a toast) if it isn't valid."""
        ip = self._ip_entry.get_text().strip()
        if not ip:
            self._parent._toast(_("Enter an IP address"))
            return None
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            self._parent._toast(_("Invalid IP address"))
            return None
        return ip

    def _preferred_protocols(self, ip: str) -> list[str]:
        """Protocols to try in order: the one last used with this IP comes first."""
        settings = self._parent._settings
        if settings.get_string("last-connected-ip") == ip and settings.get_string("last-connection-protocol") == "remote":
            return ["remote", "adb"]
        return ["adb", "remote"]

    def _on_connect_clicked(self, *_args) -> None:
        ip = self._entry_ip()
        if not ip:
            return
        self._connect_auto(ip, self._ip_entry_button)

    def _connect_auto(self, ip: str, btn: Gtk.Button | Adw.SplitButton) -> None:
        """Pick the protocol: the preferred one whose port is open, else the ADB flow."""
        if self._pairing_in_progress:
            self._parent._toast(_("Already pairing with another device"))
            return
        btn.set_sensitive(False)
        order = self._preferred_protocols(ip)

        def probe() -> None:
            protocol = "adb"
            for candidate in order:
                if is_port_open(ip, PROTOCOL_PORTS[candidate]):
                    protocol = candidate
                    break
            GLib.idle_add(on_probed, protocol)

        def on_probed(protocol: str) -> bool:
            btn.set_sensitive(True)
            if protocol == "remote":
                self._connect_remote(ip)
            else:
                self._start_pairing_check(ip, btn)
            return False

        threading.Thread(target=probe, daemon=True).start()

    def _connect_remote(self, ip: str) -> None:
        """Connect with the Android TV Remote protocol (pairs with a PIN if needed)."""
        self.close()
        self._parent._connect_ip(ip, silent=False, protocol="remote")

    def _on_scan_clicked(self, *_args) -> None:
        if self._scan_in_progress:
            if self._scan_cancel:
                self._scan_cancel.set()
                self._parent._toast(_("Stopping scan…"))
            return

        self._set_scanning(True)
        while child := self._device_list.get_first_child():
            self._device_list.remove(child)
        self._found_ips.clear()
        self._discovered_devices.clear()
        self._device_rows.clear()
        self._row_buttons.clear()
        self._device_ports.clear()
        self._save_discovered_devices()

        nets = [n.network for n in get_ipv4_interface_networks(limit_to_slash24_if_broader=True)]
        if not nets:
            self._set_scanning(False)
            self._parent._toast(_("No private IPv4 networks found to scan"))
            return

        self._scan_cancel = threading.Event()
        scanner = SubnetScanner(ports=(ADB_PORT, REMOTE_PORT), timeout_s=0.35, concurrency=256)

        def on_progress(p: ScanProgress) -> None:
            GLib.idle_add(self._on_scan_progress_ui, p.scanned, p.total)

        def on_found(found: HostFound) -> None:
            # First add the device to UI with basic info
            GLib.idle_add(self._on_scan_found_ui, str(found.ip), True, None, None, None, found.port)
            if found.port == ADB_PORT:
                # Then check pairing status and fetch device info in background
                self._check_and_fetch_device_info(str(found.ip))
            else:
                self._probe_model(str(found.ip))

        def run() -> None:
            try:
                scanner.scan(nets, cancel_event=self._scan_cancel, on_progress=on_progress, on_found=on_found)
            finally:
                cancelled = bool(self._scan_cancel and self._scan_cancel.is_set())
                GLib.idle_add(self._on_scan_finished_ui, cancelled)

        self._scan_thread = threading.Thread(target=run, name="subnet-scan", daemon=True)
        self._scan_thread.start()

    def _set_scanning(self, scanning: bool) -> None:
        self._scan_in_progress = scanning
        self._scan_spinner.set_spinning(scanning)
        self._scan_progress.set_visible(scanning)
        if scanning:
            self._scan_progress.set_fraction(0.0)
            self._scan_progress.set_text(_("Scanning…"))
            self._scan_btn.set_icon_name("process-stop-symbolic")
        else:
            self._scan_btn.set_icon_name("view-refresh-symbolic")

    def _on_scan_progress_ui(self, scanned: int, total: int) -> None:
        if not self._scan_in_progress:
            return
        frac = 0.0 if total <= 0 else min(1.0, scanned / total)
        self._scan_progress.set_fraction(frac)
        self._scan_progress.set_text(_("Scanning {scanned}/{total}").format(scanned=scanned, total=total))

    def _on_scan_found_ui(self, ip: str, save: bool = True, model: str | None = None, version: str | None = None, device_name: str | None = None, port: int = ADB_PORT) -> None:
        ports = self._device_ports.setdefault(ip, set())
        ports.add(port)
        if ip in self._found_ips:
            # Already listed (found on the other port): just record the port.
            for device in self._discovered_devices:
                if device.get("ip") == ip:
                    device["ports"] = sorted(ports)
                    break
            if save:
                self._save_discovered_devices()
            row = self._device_rows.get(ip)
            if row and port == ADB_PORT and not device_name and not model:
                row.set_subtitle(GLib.markup_escape_text("ADB"))
            return
        self._found_ips.add(ip)

        device_data: dict[str, str | list[int] | None] = {"ip": ip, "ports": sorted(ports)}
        if model:
            device_data["model"] = model
        if version:
            device_data["version"] = version
        if device_name:
            device_data["device_name"] = device_name
        self._discovered_devices.append(device_data)
        if save:
            self._save_discovered_devices()

        # Create row with device info
        title = device_name or model or ip
        subtitle = self._describe(ip, version) if title != ip else ("ADB" if port == ADB_PORT else _("PIN pairing"))

        row = Adw.ActionRow(
            title=GLib.markup_escape_text(title),
            subtitle=GLib.markup_escape_text(subtitle)
        )

        btn = self._connect_button(ip)
        btn.set_valign(Gtk.Align.CENTER)
        btn.connect("clicked", lambda *_, b=btn: self._connect_auto(ip, b))
        row.add_suffix(btn)
        row.set_activatable_widget(btn)

        self._device_list.append(row)
        self._device_rows[ip] = row
        self._row_buttons[ip] = btn

    @staticmethod
    def _describe(ip: str, version: str | None) -> str:
        return f"{ip} • Android {version}" if version else ip

    def _check_and_fetch_device_info(self, ip: str) -> None:
        """Check if device is paired and fetch device info in background thread."""
        def check_and_fetch() -> None:
            try:
                client = AdbTcpClient(ip, port=5555, timeout_s=2.0)
                is_paired = client.is_paired_silent()
                
                if is_paired:
                    # Device is paired, try to connect and get device info
                    try:
                        client.connect()
                        info = client.get_device_info()
                        client.disconnect()
                        # Update UI with device info
                        GLib.idle_add(
                            self._update_device_row, 
                            ip, 
                            info.model,
                            info.version,
                            f"{info.manufacturer} {info.model}"  # Device name
                        )
                    except Exception:
                        pass
            except Exception:
                pass

        thread = threading.Thread(target=check_and_fetch, daemon=True)
        thread.start()

    def _probe_model(self, ip: str) -> None:
        """Show the model of a TV that offers PIN pairing. Works without pairing."""
        def on_probed(model: str | None) -> bool:
            device = next((d for d in self._discovered_devices if d.get("ip") == ip), None)
            if model and device and not device.get("device_name"):  # ADB tells more
                self._update_device_row(ip, model, None, None)
            return False

        def probe() -> None:
            GLib.idle_add(on_probed, probe_device_model(ip))

        threading.Thread(target=probe, daemon=True).start()

    def _update_device_row(self, ip: str, model: str | None, version: str | None, device_name: str | None) -> None:
        """Update a device row with fetched device information."""
        if ip not in self._device_rows:
            return
        
        row = self._device_rows[ip]
        
        if not device_name and not model:
            return  # No new info to display
        row.set_title(GLib.markup_escape_text(device_name or model or ip))
        row.set_subtitle(GLib.markup_escape_text(self._describe(ip, version)))
        
        # Update saved data
        for device in self._discovered_devices:
            if device.get("ip") == ip:
                device["model"] = model
                device["version"] = version
                device["device_name"] = device_name
                break
        self._save_discovered_devices()

    def _fetch_device_info_after_pairing(self, ip: str) -> None:
        """Fetch device info after successful pairing and update the row."""
        def fetch_info() -> None:
            try:
                client = AdbTcpClient(ip, port=5555, timeout_s=3.0)
                client.connect()
                info = client.get_device_info()
                client.disconnect()
                
                device_name = f"{info.manufacturer} {info.model}"
                
                # Update UI
                GLib.idle_add(
                    self._update_device_row,
                    ip,
                    info.model,
                    info.version,
                    device_name
                )
            except Exception:
                pass

        thread = threading.Thread(target=fetch_info, daemon=True)
        thread.start()


    def _start_pairing_check(self, ip: str, btn: Gtk.Button | Adw.SplitButton) -> None:
        """Start the pairing check flow for the given IP."""
        if self._pairing_in_progress:
            self._parent._toast(_("Already pairing with another device"))
            return

        self._pairing_in_progress = True
        self._pairing_ip = ip
        self._pairing_button = btn
        self._pairing_button_label = btn.get_label() or _("Connect")

        # Change button to "Pairing" state
        btn.set_label(_("Pairing"))
        btn.set_sensitive(False)
        btn.remove_css_class("suggested-action")
        btn.add_css_class("accent")

        # First, trigger a connection attempt to show the pairing dialog on the TV
        def trigger_connection() -> None:
            try:
                client = AdbTcpClient(ip, port=5555, timeout_s=2.0)
                client.connect()
                client.disconnect()
            except Exception:
                # Connection will fail if not paired, that's expected
                pass
            # Start the pairing status checks after attempting connection
            GLib.idle_add(self._start_pairing_timer)

        thread = threading.Thread(target=trigger_connection, daemon=True)
        thread.start()

    def _start_pairing_timer(self) -> None:
        """Start the periodic pairing status timer."""
        if not self._pairing_in_progress:
            return
        # Start checking pairing status every 1.5 seconds
        self._pairing_timer_id = GLib.timeout_add(1500, self._check_pairing_status)
        # Also do an immediate check
        self._check_pairing_status()

    def _check_pairing_status(self) -> bool:
        """Check if the device is paired. Called periodically."""
        if not self._pairing_in_progress or not self._pairing_ip:
            return False  # Stop the timer

        ip = self._pairing_ip

        def check_paired() -> None:
            try:
                client = AdbTcpClient(ip, port=5555, timeout_s=2.0)
                is_paired = client.is_paired_silent()
            except Exception:
                is_paired = False

            GLib.idle_add(self._on_pairing_check_result, is_paired)

        thread = threading.Thread(target=check_paired, daemon=True)
        thread.start()

        return True  # Continue the timer

    def _on_pairing_check_result(self, is_paired: bool) -> None:
        """Handle the result of a pairing check."""
        if not self._pairing_in_progress:
            return

        if is_paired:
            self._on_pairing_complete()

    def _on_pairing_complete(self) -> None:
        """Called when the device is successfully paired."""
        if not self._pairing_button or not self._pairing_ip:
            return

        # Stop the timer
        if self._pairing_timer_id:
            GLib.source_remove(self._pairing_timer_id)
            self._pairing_timer_id = None

        # Update button to "Paired" state
        self._pairing_button.set_label(_("Paired"))
        self._pairing_button.remove_css_class("accent")
        self._pairing_button.add_css_class("success")

        # Fetch device info now that we're paired
        ip = self._pairing_ip
        self._fetch_device_info_after_pairing(ip)

        # Connect silently in the background
        
        # Use _connect_ip with silent=True
        self._parent._connect_ip(ip, silent=True, protocol="adb")
        
        # Monitor connection status - check every 1 second for up to 10 seconds
        self._connection_check_count = 0
        
        def check_connection() -> bool:
            self._connection_check_count += 1
            if self._parent._adb and self._parent._adb.connected:
                self._reset_pairing_state()
                self.close()
                return False
            if self._connection_check_count >= 10:  # 10 seconds timeout
                self._reset_pairing_state()
                return False
            return True
        
        GLib.timeout_add(1000, check_connection)

    def _reset_pairing_state(self) -> None:
        """Reset the pairing state to allow new pairing attempts."""
        if self._pairing_timer_id:
            GLib.source_remove(self._pairing_timer_id)
            self._pairing_timer_id = None

        if self._pairing_button:
            self._pairing_button.set_label(self._pairing_button_label)
            self._pairing_button.set_sensitive(True)
            self._pairing_button.remove_css_class("accent")
            self._pairing_button.remove_css_class("success")
            self._pairing_button.add_css_class("suggested-action")

        self._pairing_in_progress = False
        self._pairing_ip = None
        self._pairing_button = None
        self.refresh_current_connection()

    def _on_scan_finished_ui(self, cancelled: bool) -> None:
        self._set_scanning(False)
        self._scan_cancel = None
        self._scan_thread = None
        if cancelled:
            self._parent._toast(_("Scan stopped"))
        else:
            count = len(self._found_ips)
            self._parent._toast(ngettext(
                "Scan finished ({count} device found)", "Scan finished ({count} devices found)", count
            ).format(count=count))



