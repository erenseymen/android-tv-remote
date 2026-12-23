"""
Input Device Selection Dialog.

Lets the user pick the TV that the Input button controls, for setups where
the connected device (e.g. a streaming box) has no TV inputs of its own.
Devices are listed by name, with their TV Input support when known, and can
be paired over ADB or with a PIN (Android TV Remote protocol).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from ..core.adb_client import AdbAuthRequiredError, AdbConnectError, AdbTcpClient  # noqa: E402
from ..core.atv_remote import (  # noqa: E402
    REMOTE_PORT,
    AtvNotPairedError,
    AtvRemoteClient,
    AtvRemoteError,
    is_port_open,
    probe_device_model,
)
from ..core.network_info import get_ipv4_interface_networks  # noqa: E402
from ..core.scanner import HostFound, SubnetScanner  # noqa: E402
from .input_support import load_input_support, save_input_support  # noqa: E402
from .pin_pairing import PinPairingFlow, remote_client_name  # noqa: E402

if TYPE_CHECKING:
    from gi.repository import Gio

logger = logging.getLogger(__name__)

ADB_PORT = 5555
_ADB_AUTH_WAIT_S = 60.0

# on_device_selected(ip, protocol, manufacturer, model); protocol is "adb" or "remote"
DeviceSelectedCallback = Callable[[str, str, str, str], None]


@dataclass
class _Device:
    ip: str
    ports: set[int] = field(default_factory=set)
    manufacturer: str = ""
    model: str = ""
    saved_name: str = ""
    row: Adw.ActionRow | None = None
    button: Gtk.Button | None = None

    @property
    def name(self) -> str:
        if self.manufacturer and self.model:
            return f"{self.manufacturer} {self.model}"
        return self.model or self.saved_name or _("Android TV device")


class InputDeviceDialog(Adw.Dialog):
    """Pick the TV that receives the Input button."""

    def __init__(
        self,
        settings: Gio.Settings,
        *,
        connected_ip: str | None = None,
        connected_has_inputs: bool | None = None,
        on_device_selected: DeviceSelectedCallback | None = None,
        on_use_connected: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(title=_("Input Device"))

        self._settings = settings
        self._connected_ip = connected_ip
        self._connected_has_inputs = connected_has_inputs
        self._on_device_selected = on_device_selected
        self._on_use_connected = on_use_connected
        self._target_ip = settings.get_string("tv-ip").strip() or None

        self._devices: dict[str, _Device] = {}
        self._row_ips: dict[Gtk.ListBoxRow, str] = {}
        self._busy_ip: str | None = None
        self._adb_prompted = False
        self._pairing_flow: PinPairingFlow | None = None
        self._closed = threading.Event()
        self._scan_cancel: threading.Event | None = None

        self.set_content_width(440)
        self.set_content_height(460)

        self._build_ui()
        self._load_saved_devices()
        self.connect("closed", self._on_closed)
        self._start_scan()

    # -- UI -----------------------------------------------------------------

    def _build_ui(self) -> None:
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_margin_top(12)
        content.set_margin_bottom(16)
        content.set_margin_start(16)
        content.set_margin_end(16)

        if self._connected_has_inputs is False:
            text = _("This device has no TV inputs. Choose your TV, and the Input "
                     "button will switch the TV's inputs from here.")
        else:
            text = _("Choose the TV that the Input button controls.")
        header_label = Gtk.Label(label=text, wrap=True, xalign=0)
        content.append(header_label)

        scrolled = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._device_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START)
        self._device_list.add_css_class("boxed-list")
        self._device_list.set_sort_func(self._sort_rows)
        scrolled.set_child(self._device_list)
        content.append(scrolled)

        status_box = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        self._spinner = Adw.Spinner()
        self._status_label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self._status_label.add_css_class("dim-label")
        status_box.append(self._spinner)
        status_box.append(self._status_label)
        content.append(status_box)

        if self._target_ip and self._on_use_connected:
            use_connected = Gtk.Button(label=_("Use Connected Device"), halign=Gtk.Align.CENTER)
            use_connected.add_css_class("pill")
            use_connected.set_tooltip_text(_("Send the Input button to the connected device again"))
            use_connected.connect("clicked", self._on_use_connected_clicked)
            content.append(use_connected)

        header = Adw.HeaderBar()
        self._refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Search again"))
        self._refresh_btn.connect("clicked", lambda *_: self._start_scan())
        header.pack_start(self._refresh_btn)

        self._toast_overlay = Adw.ToastOverlay(child=content)
        toolbar_view = Adw.ToolbarView()
        toolbar_view.add_top_bar(header)
        toolbar_view.set_content(self._toast_overlay)
        self.set_child(toolbar_view)

    def _set_status(self, text: str | None, *, busy: bool = False) -> None:
        self._status_label.set_text(text or "")
        self._status_label.set_visible(bool(text))
        self._spinner.set_visible(busy)

    def _sort_rows(self, a: Gtk.ListBoxRow, b: Gtk.ListBoxRow) -> int:
        ka, kb = self._row_sort_key(a), self._row_sort_key(b)
        return (ka > kb) - (ka < kb)

    def _row_sort_key(self, row: Gtk.ListBoxRow) -> tuple:
        dev = self._devices.get(self._row_ips.get(row, ""))
        if not dev:
            return (9, "")
        support = self._support(dev)
        rank = 0 if support is True else 1 if support is None else 2
        return (0 if dev.ip == self._target_ip else 1, rank, dev.name.lower())

    def _support(self, dev: _Device) -> bool | None:
        return load_input_support(self._settings, dev.ip, dev.model or None)

    def _ensure_row(self, dev: _Device) -> None:
        if dev.row:
            return
        row = Adw.ActionRow()
        self._row_ips[row] = dev.ip
        button = Gtk.Button(label=_("Select"), valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda *_: self._select(dev.ip))
        row.add_suffix(button)
        row.set_activatable_widget(button)
        dev.row, dev.button = row, button
        self._device_list.append(row)
        self._update_row(dev)

    def _update_row(self, dev: _Device, status: str | None = None) -> None:
        if not dev.row or not dev.button:
            return
        dev.row.set_title(GLib.markup_escape_text(dev.name))
        if status is None:
            support = self._support(dev)
            parts = []
            if dev.ip == self._target_ip:
                parts.append(_("Current"))
            if support is True:
                parts.append(_("Has TV inputs"))
            elif support is False:
                parts.append(_("No TV inputs"))
            parts.append(dev.ip)
            status = " · ".join(parts)
        dev.row.set_subtitle(GLib.markup_escape_text(status))
        if dev.ip == self._target_ip:
            dev.button.remove_css_class("suggested-action")
        else:
            dev.button.add_css_class("suggested-action")
        dev.button.set_sensitive(self._busy_ip is None)
        self._device_list.invalidate_sort()

    def _update_all_rows(self) -> None:
        for dev in self._devices.values():
            self._update_row(dev)

    def _toast(self, text: str) -> None:
        self._toast_overlay.add_toast(Adw.Toast(title=text, timeout=6))

    # -- Device list --------------------------------------------------------

    def _device(self, ip: str) -> _Device | None:
        if not ip or ip == self._connected_ip:
            return None
        dev = self._devices.get(ip)
        if not dev:
            dev = _Device(ip=ip)
            self._devices[ip] = dev
            self._ensure_row(dev)
        return dev

    def _load_saved_devices(self) -> None:
        try:
            saved = json.loads(self._settings.get_string("discovered-devices") or "[]")
        except Exception:
            saved = []
        for entry in saved:
            dev = self._device(entry.get("ip") or "")
            if not dev:
                continue
            dev.model = entry.get("model") or dev.model
            dev.saved_name = entry.get("device_name") or ""
            dev.ports.update(entry.get("ports") or [])
            self._update_row(dev)
        if self._target_ip:
            dev = self._device(self._target_ip)
            if dev:
                dev.manufacturer = dev.manufacturer or self._settings.get_string("tv-device-name")
                dev.model = dev.model or self._settings.get_string("tv-device-model")
                self._update_row(dev)

    def _start_scan(self) -> None:
        if self._scan_cancel:
            return
        nets = [n.network for n in get_ipv4_interface_networks(limit_to_slash24_if_broader=True)]
        if not nets:
            self._set_status(_("No local network found."))
            return
        cancel = threading.Event()
        self._scan_cancel = cancel
        self._refresh_btn.set_sensitive(False)
        self._set_status(_("Searching for devices…"), busy=True)
        scanner = SubnetScanner(ports=(ADB_PORT, REMOTE_PORT), timeout_s=0.35, concurrency=256)
        seen: set[str] = set()

        def on_found(found: HostFound) -> None:
            ip = str(found.ip)
            GLib.idle_add(self._on_scan_found, ip, found.port)
            if ip not in seen:
                seen.add(ip)
                # Give the other port a moment to be found too, then identify the device.
                threading.Timer(1.0, self._identify, args=(ip,)).start()

        def run() -> None:
            try:
                scanner.scan(nets, cancel_event=cancel, on_found=on_found)
            finally:
                GLib.idle_add(self._on_scan_finished)

        threading.Thread(target=run, name="input-dialog-scan", daemon=True).start()

    def _on_scan_found(self, ip: str, port: int) -> bool:
        dev = self._device(ip)
        if dev:
            dev.ports.add(port)
        return False

    def _on_scan_finished(self) -> bool:
        self._scan_cancel = None
        self._refresh_btn.set_sensitive(True)
        if self._busy_ip:
            return False
        if self._devices:
            self._set_status(None)
        else:
            self._set_status(_("No other devices found.\nMake sure the TV is on and on the same network."))
        return False

    def _identify(self, ip: str) -> None:
        """Worker: find the device's name (and Input support over ADB) without pairing."""
        if self._closed.is_set() or ip == self._connected_ip:
            return
        dev = self._devices.get(ip)
        ports = set(dev.ports) if dev else set()
        manufacturer, model = "", ""
        if REMOTE_PORT in ports:
            model = probe_device_model(ip) or ""
        if ADB_PORT in ports:
            try:
                client = AdbTcpClient(ip, port=ADB_PORT, timeout_s=2.0)
                if client.is_paired_silent():
                    client.connect()
                    info = client.get_device_info()
                    manufacturer, model = info.manufacturer or "", info.model or model
                    has_inputs = client.has_tv_input_support()
                    client.disconnect()
                    GLib.idle_add(save_input_support, self._settings, ip, model or None, has_inputs)
            except Exception as e:
                logger.debug(f"Could not identify {ip} over ADB: {e}")
        if model:
            GLib.idle_add(self._on_identified, ip, manufacturer, model)

    def _on_identified(self, ip: str, manufacturer: str, model: str) -> bool:
        dev = self._devices.get(ip)
        if dev:
            dev.manufacturer = manufacturer or dev.manufacturer
            dev.model = model
            if self._busy_ip != ip:
                self._update_row(dev)
            self._device_list.invalidate_sort()
        return False

    # -- Selection ----------------------------------------------------------

    def _select(self, ip: str) -> None:
        if self._busy_ip:
            return
        dev = self._devices.get(ip)
        if not dev:
            return
        self._busy_ip = ip
        logger.info(f"Input device picker: selecting {ip}")
        self._update_all_rows()
        self._update_row(dev, _("Connecting…"))
        threading.Thread(target=self._select_worker, args=(ip,), name="input-device-select", daemon=True).start()

    def _select_worker(self, ip: str) -> None:
        adb_open = is_port_open(ip, ADB_PORT)
        remote_open = is_port_open(ip, REMOTE_PORT)
        if adb_open:
            result = self._try_adb(ip)
            if result:
                GLib.idle_add(self._on_selected, ip, "adb", *result)
                return
            if self._closed.is_set():
                return
            if self._adb_prompted:
                GLib.idle_add(self._on_select_failed, ip, _("The connection wasn't allowed on the TV."))
                return
        if remote_open:
            self._try_remote(ip)
            return
        if not adb_open:
            GLib.idle_add(self._on_select_failed, ip, _("The device isn't reachable. Is it turned on?"))
        else:
            GLib.idle_add(self._on_select_failed, ip, _("The connection wasn't allowed on the TV."))

    def _try_adb(self, ip: str) -> tuple[str, str] | None:
        """Worker: connect over ADB, waiting for the user to allow it on the TV."""
        deadline = time.monotonic() + _ADB_AUTH_WAIT_S
        asked = False
        self._adb_prompted = False
        while not self._closed.is_set():
            client = AdbTcpClient(ip, port=ADB_PORT, timeout_s=3.0)
            try:
                # Connecting shows the "Allow USB debugging?" prompt on the TV, so do it
                # once; afterwards poll silently until the user has allowed it.
                if asked and not client.is_paired_silent():
                    raise AdbAuthRequiredError("not allowed yet")
                client.connect()
            except (AdbAuthRequiredError, AdbConnectError) as e:
                # While the TV shows the "Allow USB debugging?" prompt, the
                # handshake either fails auth or simply times out.
                if isinstance(e, AdbConnectError) and "timed out" not in str(e):
                    logger.info(f"ADB connection to {ip} failed: {e}")
                    return None
                if not asked:
                    asked = self._adb_prompted = True
                    GLib.idle_add(self._set_row_status, ip, _("Allow the connection on the TV…"))
                if time.monotonic() > deadline:
                    return None
                time.sleep(1.5)
                continue
            except Exception as e:
                logger.info(f"ADB connection to {ip} failed: {e}")
                return None
            try:
                info = client.get_device_info()
                has_inputs = client.has_tv_input_support()
                GLib.idle_add(save_input_support, self._settings, ip, info.model or None, has_inputs)
                return info.manufacturer or "", info.model or ""
            except Exception as e:
                logger.info(f"Could not read device info from {ip}: {e}")
                return "", ""
            finally:
                client.disconnect()
        return None

    def _try_remote(self, ip: str) -> None:
        """Worker: connect over the remote protocol, pairing with a PIN if needed."""
        client = AtvRemoteClient(ip, client_name=remote_client_name())
        try:
            client.connect()
        except AtvNotPairedError:
            GLib.idle_add(self._start_pairing, ip)
            return
        except AtvRemoteError as e:
            logger.info(f"Remote connection to {ip} failed: {e}")
            GLib.idle_add(self._on_select_failed, ip, _("Could not connect to the TV."))
            return
        info = client.device_info
        client.disconnect()
        GLib.idle_add(
            self._on_selected, ip, "remote",
            (info.manufacturer if info else "") or "", (info.model if info else "") or "",
        )

    def _start_pairing(self, ip: str) -> bool:
        if self._closed.is_set():
            return False
        dev = self._devices.get(ip)

        def on_finished(success: bool, message: str | None) -> None:
            self._pairing_flow = None
            if success:
                self._set_row_status(ip, _("Connecting…"))
                threading.Thread(target=self._try_remote, args=(ip,), daemon=True).start()
            else:
                self._on_select_failed(ip, message)

        self._pairing_flow = PinPairingFlow(
            self, ip,
            on_finished=on_finished,
            on_status=lambda text: self._set_row_status(ip, text) if text else None,
            device_name=dev.name if dev else None,
        )
        self._pairing_flow.start()
        return False

    def _set_row_status(self, ip: str, text: str) -> bool:
        dev = self._devices.get(ip)
        if dev and self._busy_ip == ip:
            self._update_row(dev, text)
        return False

    def _on_selected(self, ip: str, protocol: str, manufacturer: str, model: str) -> bool:
        if self._closed.is_set():
            return False
        dev = self._devices.get(ip)
        if dev and not model:
            manufacturer, model = dev.manufacturer, dev.model
        self._busy_ip = None
        logger.info(f"Input device picker: {ip} selected over {protocol} ({manufacturer} {model})")
        if self._on_device_selected:
            self._on_device_selected(ip, protocol, manufacturer, model)
        self.close()
        return False

    def _on_select_failed(self, ip: str, message: str | None) -> bool:
        logger.info(f"Input device picker: selecting {ip} failed: {message}")
        self._busy_ip = None
        self._update_all_rows()
        if message:
            self._toast(message)
        return False

    def _on_use_connected_clicked(self, *_args) -> None:
        if self._on_use_connected:
            self._on_use_connected()
        self.close()

    def _on_closed(self, *_args) -> None:
        self._closed.set()
        if self._scan_cancel:
            self._scan_cancel.set()
        if self._pairing_flow:
            self._pairing_flow.cancel()
