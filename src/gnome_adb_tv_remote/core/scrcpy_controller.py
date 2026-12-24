"""
ScrcpyController - Low-latency input injection using scrcpy-server.

This module pushes scrcpy-server to the Android device and communicates with it
directly via a socket connection, achieving ~35-70ms latency.
"""

from __future__ import annotations

import logging
import queue
import re
import secrets
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


# scrcpy control message types
SC_CONTROL_MSG_TYPE_INJECT_KEYCODE = 0
SC_CONTROL_MSG_TYPE_INJECT_TEXT = 1
SC_CONTROL_MSG_TYPE_INJECT_TOUCH_EVENT = 2
SC_CONTROL_MSG_TYPE_INJECT_SCROLL_EVENT = 3
SC_CONTROL_MSG_TYPE_BACK_OR_SCREEN_ON = 4
SC_CONTROL_MSG_TYPE_EXPAND_NOTIFICATION_PANEL = 5
SC_CONTROL_MSG_TYPE_EXPAND_SETTINGS_PANEL = 6
SC_CONTROL_MSG_TYPE_COLLAPSE_PANELS = 7
SC_CONTROL_MSG_TYPE_GET_CLIPBOARD = 8
SC_CONTROL_MSG_TYPE_SET_CLIPBOARD = 9
SC_CONTROL_MSG_TYPE_SET_SCREEN_POWER_MODE = 10
SC_CONTROL_MSG_TYPE_ROTATE_DEVICE = 11
SC_CONTROL_MSG_TYPE_UHID_CREATE = 12
SC_CONTROL_MSG_TYPE_UHID_INPUT = 13
SC_CONTROL_MSG_TYPE_UHID_DESTROY = 14

# Virtual USB mouse (UHID). A real pointer appears on the TV, unlike with
# injected touch events. Descriptor and id as in scrcpy's hid_mouse.c.
_HID_ID_MOUSE = 2
_HID_MOUSE_DESCRIPTOR = bytes([
    0x05, 0x01, 0x09, 0x02,              # Generic Desktop, Mouse
    0xA1, 0x01, 0x09, 0x01, 0xA1, 0x00,  # Application / Pointer / Physical
    0x05, 0x09, 0x19, 0x01, 0x29, 0x05,  # 5 buttons, 1 bit each
    0x15, 0x00, 0x25, 0x01, 0x95, 0x05, 0x75, 0x01, 0x81, 0x02,
    0x95, 0x01, 0x75, 0x03, 0x81, 0x01,  # 3 bits padding
    0x05, 0x01, 0x09, 0x30, 0x09, 0x31, 0x09, 0x38,  # X, Y, wheel: signed bytes
    0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x03, 0x81, 0x06,
    0x05, 0x0C, 0x0A, 0x38, 0x02,        # horizontal wheel: signed byte
    0x15, 0x81, 0x25, 0x7F, 0x75, 0x08, 0x95, 0x01, 0x81, 0x06,
    0xC0, 0xC0,
])

# Virtual D-pad (UHID). Some text fields only let go of the focus when the arrow
# key comes from a real D-pad: they ignore injected keys, whose device is virtual.
_HID_ID_DPAD = 3
_HID_DPAD_DESCRIPTOR = bytes([
    0x05, 0x0C, 0x09, 0x01, 0xA1, 0x01,  # Consumer, Consumer Control
    0x09, 0x42, 0x09, 0x43, 0x09, 0x44, 0x09, 0x45, 0x09, 0x41,  # menu up, down, left, right, pick
    0x15, 0x00, 0x25, 0x01, 0x95, 0x05, 0x75, 0x01, 0x81, 0x02,  # 1 bit each
    0x95, 0x01, 0x75, 0x03, 0x81, 0x01,  # 3 bits padding
    0xC0,
])
# The TV needs a moment to set the D-pad up; arrow keys are injected until then
_HID_DPAD_SETUP_S = 1.5
# Bit of each Android keycode in the D-pad's one-byte report
_HID_DPAD_BITS = {19: 0x01, 20: 0x02, 21: 0x04, 22: 0x08, 23: 0x10}

# Time the TV gets to paste a text before the next one replaces the clipboard
_PASTE_INTERVAL_S = 0.25

# Key event actions
AKEY_EVENT_ACTION_DOWN = 0
AKEY_EVENT_ACTION_UP = 1

# Android keycodes (subset for TV remote + keyboard input)
AKEYCODE_MAP = {
    # Navigation
    "KEYCODE_DPAD_UP": 19,
    "KEYCODE_DPAD_DOWN": 20,
    "KEYCODE_DPAD_LEFT": 21,
    "KEYCODE_DPAD_RIGHT": 22,
    "KEYCODE_DPAD_CENTER": 23,
    # System
    "KEYCODE_BACK": 4,
    "KEYCODE_HOME": 3,
    "KEYCODE_MENU": 82,
    # Volume
    "KEYCODE_VOLUME_UP": 24,
    "KEYCODE_VOLUME_DOWN": 25,
    "KEYCODE_VOLUME_MUTE": 164,
    # Power
    "KEYCODE_POWER": 26,
    "KEYCODE_SLEEP": 223,
    "KEYCODE_WAKEUP": 224,
    # Media
    "KEYCODE_MEDIA_PLAY_PAUSE": 85,
    "KEYCODE_MEDIA_STOP": 86,
    "KEYCODE_MEDIA_NEXT": 87,
    "KEYCODE_MEDIA_PREVIOUS": 88,
    "KEYCODE_MEDIA_REWIND": 89,
    "KEYCODE_MEDIA_FAST_FORWARD": 90,
    "KEYCODE_MEDIA_PLAY": 126,
    "KEYCODE_MEDIA_PAUSE": 127,
    "KEYCODE_MEDIA_RECORD": 130,
    # Apps & TV
    "KEYCODE_ALL_APPS": 284,
    "KEYCODE_TV": 170,
    "KEYCODE_TV_INPUT": 178,
    "KEYCODE_SETTINGS": 176,
    "KEYCODE_INFO": 165,
    "KEYCODE_GUIDE": 172,
    # Channels
    "KEYCODE_CHANNEL_UP": 166,
    "KEYCODE_CHANNEL_DOWN": 167,
    # Assistant
    "KEYCODE_ASSIST": 219,
    # Accessibility
    "KEYCODE_CAPTIONS": 175,
    # Keyboard input
    "KEYCODE_ENTER": 66,
    "KEYCODE_DEL": 67,  # Backspace
    "KEYCODE_FORWARD_DEL": 112,  # Delete
    "KEYCODE_TAB": 61,
    "KEYCODE_SPACE": 62,
    "KEYCODE_ESCAPE": 111,
    # Numpad (0-9 for channel input)
    "KEYCODE_0": 7,
    "KEYCODE_1": 8,
    "KEYCODE_2": 9,
    "KEYCODE_3": 10,
    "KEYCODE_4": 11,
    "KEYCODE_5": 12,
    "KEYCODE_6": 13,
    "KEYCODE_7": 14,
    "KEYCODE_8": 15,
    "KEYCODE_9": 16,
    # Colored keys (Teletext/HbbTV)
    "KEYCODE_PROG_RED": 183,
    "KEYCODE_PROG_GREEN": 184,
    "KEYCODE_PROG_YELLOW": 185,
    "KEYCODE_PROG_BLUE": 186,
}


def pack_text(text: str) -> bytes:
    """The control message that types this text.

    The server types text by pressing the keys of a virtual US keyboard, and
    leaves out characters that have none (ş, ı, Cyrillic, emoji...). Such text
    is pasted instead, which replaces the TV's clipboard and needs Android 7+.
    """
    data = text.encode("utf-8")
    if text.isascii():
        return struct.pack(">BI", SC_CONTROL_MSG_TYPE_INJECT_TEXT, len(data)) + data
    # Sequence number (0: no acknowledgement wanted), then whether to paste
    return struct.pack(">BQBI", SC_CONTROL_MSG_TYPE_SET_CLIPBOARD, 0, 1, len(data)) + data


def parse_server_version(output: str) -> str | None:
    """The server's own version, if it refused to start because it isn't ours."""
    match = re.search(r"The server version \(([^()\s]+)\) does not match the client", output)
    return match.group(1) if match else None


class ScrcpyError(Exception):
    """Base exception for scrcpy-related errors."""


class ScrcpyConnectionError(ScrcpyError):
    """Failed to connect to scrcpy-server."""


class ScrcpyServerController:
    """
    Direct communication with scrcpy-server on the device.

    This approach communicates directly with scrcpy-server without running
    the full scrcpy desktop client. This means NO WINDOW is opened, and we
    get the lowest latency possible.

    Architecture:
    1. Push scrcpy-server to device
    2. Start server via app_process (nohup)
    3. Setup dedicated native AdbDeviceTcp client
    4. Send control messages directly over localabstract stream
    """

    # Version of the server in the Flatpak. Other packages use the system's server,
    # which only starts when told its own version; see learn_version().
    SCRCPY_VERSION = "5.2"
    DEVICE_SERVER_PATH = "/data/local/tmp/scrcpy-server"

    def __init__(
        self,
        adb_client: 'Any',
    ) -> None:
        self._adb = adb_client
        self._host = adb_client.host
        self._port = 5555  # Default ADB port
        
        # ADB clients/devices for isolated streams
        self._server_client: 'Optional[Any]' = None
        self._server_thread: 'Optional[threading.Thread]' = None
        self._server_output: str | None = None  # set once the server has exited
        
        self._scrcpy_client: 'Optional[Any]' = None
        self._scrcpy_device: 'Optional[Any]' = None
        self._adb_info: 'Optional[Any]' = None
        
        self._connected = False
        self._server_started = False
        self._lock = threading.Lock()
        # Control messages are sent from their own thread: each one waits for
        # the TV's acknowledgement, which must not block the UI.
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        # Names this session's socket, so a leftover server is never reused
        self._scid = secrets.randbits(31)
        self._on_disconnect: Optional[Callable[[], None]] = None
        self._has_uhid = False
        self._dpad_ready_at = 0.0
        self._dpad_state = 0  # keys held on the virtual D-pad

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def has_mouse(self) -> bool:
        """Whether open_mouse() works: the TV lets ADB create virtual USB devices."""
        return self._has_uhid

    @property
    def busy(self) -> bool:
        """True while messages are still waiting to be acknowledged by the TV."""
        return self._queue.unfinished_tasks > 0

    def set_disconnect_handler(self, handler: Optional[Callable[[], None]]) -> None:
        """Set a callback to be invoked when connection is lost."""
        self._on_disconnect = handler

    @classmethod
    def learn_version(cls, output: str) -> bool:
        """Use the server's version from now on if the output says that ours is wrong."""
        version = parse_server_version(output)
        if not version or version == cls.SCRCPY_VERSION:
            return False
        logger.info(f"scrcpy-server is version {version}, not {cls.SCRCPY_VERSION}")
        cls.SCRCPY_VERSION = version
        return True

    def connect(self, timeout: float = 10.0) -> None:
        """
        Connect to scrcpy-server on the device.
        """
        with self._lock:
            if self._connected:
                return

            try:
                # 1. Ensure server is on device using main adb_shell connection
                self._ensure_server_on_device()

                # 2. Start the server, then 3. connect to its control socket
                try:
                    self._start_server()
                    self._setup_connection()
                except ScrcpyError:
                    if not self.learn_version(self._server_output or ""):
                        raise
                    self._cleanup()
                    self._start_server()
                    self._setup_connection()

                self._connected = True
                self._queue = queue.Queue()
                threading.Thread(
                    target=self._send_loop, args=(self._queue,), name="scrcpy-send", daemon=True
                ).start()
                self._open_dpad()
                logger.info("Connected to scrcpy-server (low-latency adb_shell input enabled)")

            except Exception as e:
                self._cleanup()
                raise ScrcpyConnectionError(f"Failed to connect: {e}") from e

    def is_alive(self) -> bool:
        """Whether the TV answers and still runs our server. Blocking.

        Another scrcpy may have stopped the server, which is otherwise only
        noticed when sending something.
        """
        # The brackets keep pgrep from finding the shell that runs this command
        return self._connected and self._adb.is_alive(f"pgrep -f '[s]cid={self._scid:08x}' >/dev/null")

    def disconnect(self) -> None:
        """Disconnect from scrcpy-server."""
        with self._lock:
            self._cleanup()

    def _cleanup(self) -> None:
        self._connected = False
        self._queue.put(None)  # stop the sender thread

        if self._scrcpy_device and self._adb_info:
            try:
                self._scrcpy_device._clse(self._adb_info)
            except Exception:
                pass
            self._adb_info = None

        if self._scrcpy_client:
            try:
                self._scrcpy_client.disconnect()
            except Exception:
                pass
            self._scrcpy_client = None
            self._scrcpy_device = None

        if self._server_client:
            try:
                self._server_client.disconnect()
            except Exception:
                pass
            self._server_client = None

        # Give thread a moment to finish cleanly
        if self._server_thread and self._server_thread.is_alive():
            self._server_thread.join(timeout=1.0)
            self._server_thread = None

        # The server on the TV exits by itself once its control socket closes, and
        # _start_server() kills leftovers. No shell command here: the connection
        # may be dead, and a new session may already be starting.
        self._server_started = False

    @staticmethod
    def find_local_server() -> Optional[Path]:
        """Find the local scrcpy-server file."""
        candidates = [
            Path("/app/share/scrcpy/scrcpy-server"),  # Flatpak
            Path("/usr/share/scrcpy/scrcpy-server"),  # System
            Path("/usr/local/share/scrcpy/scrcpy-server"),  # Local install
        ]

        for path in candidates:
            if path.exists():
                return path

        return None

    def _ensure_server_on_device(self) -> None:
        """Push scrcpy-server to device if needed."""
        local_server = self.find_local_server()
        if not local_server:
            raise ScrcpyError("scrcpy-server not found locally")

        logger.info(f"Pushing scrcpy-server to {self.DEVICE_SERVER_PATH}")
        # Use adb_shell for fast, authorized push
        self._adb.device.push(str(local_server), self.DEVICE_SERVER_PATH)

    def _start_server(self) -> None:
        """Start scrcpy-server on the device synchronously in a background thread."""
        from .adb_client import AdbTcpClient
        
        # Kill any existing scrcpy-server instances to avoid socket conflicts
        logger.info("Cleaning up any existing scrcpy-server instances on device...")
        try:
            self._adb.shell("pkill -f scrcpy-server")
            self._adb.shell("pkill -f com.genymobile.scrcpy.Server")
            self._adb.shell("killall scrcpy-server")
        except Exception:
            pass
        time.sleep(0.1)

        # We establish a dedicated ADB connection just to keep the server running,
        # perfectly mimicking the behavior of subprocess.Popen holding a cli adb shell.
        logger.info("Establishing dedicated ADB connection to host scrcpy-server process...")
        self._server_client = AdbTcpClient(self._host, port=self._port, timeout_s=5.0)
        self._server_client.connect()

        # The command runs synchronously in the shell. Closing the ADB stream terminates it.
        server_cmd = (
            f"CLASSPATH={self.DEVICE_SERVER_PATH} app_process / com.genymobile.scrcpy.Server "
            f"{self.SCRCPY_VERSION} scid={self._scid:08x} tunnel_forward=true video=false audio=false control=true "
            f"clipboard_autosync=false cleanup=true power_off_on_close=false log_level=warn"
        )

        self._server_output = None

        def _server_worker(client: Any, cmd: str) -> None:
            try:
                # This will block as long as the server is running natively!
                output = client.shell(cmd).stdout.strip()
                if client is self._server_client:
                    self._server_output = output
                if client is self._server_client and not self._connected:
                    logger.warning(f"scrcpy-server exited while starting: {output or 'no output'}")
                else:
                    logger.info(f"scrcpy-server exited: {output or 'no output'}")
            except Exception as e:
                logger.debug(f"Scrcpy server thread exited: {e}")

        logger.info("Starting scrcpy-server process in daemon thread...")
        self._server_thread = threading.Thread(
            target=_server_worker, 
            args=(self._server_client, server_cmd), 
            daemon=True
        )
        self._server_thread.start()
        
        # Give the server a moment to start and create its socket, unless it exits
        self._server_thread.join(timeout=1.0)
        self._server_started = True

    def _setup_connection(self) -> None:
        """Setup independent ADB connection and connect to control socket."""
        from .adb_client import AdbTcpClient

        logger.info("Establishing dedicated ADB connection for scrcpy stream...")
        self._scrcpy_client = AdbTcpClient(self._host, port=self._port, timeout_s=5.0)
        
        try:
            self._scrcpy_client.connect()
        except Exception as e:
            raise ScrcpyError(f"Failed to create secondary scrcpy ADB connection: {e}")
            
        self._scrcpy_device = self._scrcpy_client._device

        # Try connecting to the abstract socket. Retry polling for 3 seconds.
        for attempt in range(30):
            if self._server_output is not None:
                raise ScrcpyError(f"scrcpy-server exited: {self._server_output or 'no output'}")
            try:
                # Open native ADB multiplexed stream to abstract socket
                self._adb_info = self._scrcpy_device._open(
                    f"localabstract:scrcpy_{self._scid:08x}".encode(),
                    transport_timeout_s=2.0, 
                    read_timeout_s=2.0, 
                    timeout_s=2.0
                )
                break
            except Exception as e:
                # Let's catch any exceptions from adb_shell
                if attempt < 29:
                    time.sleep(0.1)
                else:
                    raise ScrcpyError(f"Could not open the scrcpy control socket: {e}")

        # Read initial device info
        self._read_device_info()

    def _read_device_info(self) -> None:
        """Read initial device info from server."""
        from adb_shell import constants
        
        if self._scrcpy_device and self._adb_info:
            try:
                # The server automatically sends a 64 bytes device name across the control socket
                old_timeout = self._adb_info.read_timeout_s
                self._adb_info.read_timeout_s = 1.0  # Temporarily lower timeout
                
                cmd, data = self._scrcpy_device._read_until([constants.WRTE, constants.CLSE], self._adb_info)
                
                if cmd == constants.WRTE and data:
                    device_name = data.strip(b'\x00').decode('utf-8', errors='replace')
                    logger.info(f"Connected to device: {device_name}")
                
                # Restore timeout
                self._adb_info.read_timeout_s = old_timeout
            except Exception as e:
                logger.debug(f"No device info received: {e}")

    def _scrcpy_send(self, payload: bytes) -> None:
        """Queue a control message for the sender thread."""
        if self._connected:
            self._queue.put(payload)

    def _send_loop(self, messages: queue.Queue[bytes | None]) -> None:
        """Send queued messages one at a time until disconnected."""
        last_paste = 0.0
        while (payload := messages.get()) is not None:
            if payload[0] == SC_CONTROL_MSG_TYPE_SET_CLIPBOARD:
                # The app on the TV must read the clipboard before it changes again
                time.sleep(max(0.0, last_paste + _PASTE_INTERVAL_S - time.monotonic()))
                last_paste = time.monotonic()
            try:
                self._write(payload)
            except Exception as e:
                if not self._connected:
                    return  # disconnected on purpose meanwhile
                logger.error(f"Failed to send scrcpy packet: {e}")
                self._connected = False
                if self._on_disconnect:
                    self._on_disconnect()
                return
            finally:
                messages.task_done()

    def _write(self, payload: bytes) -> None:
        """Write to the control socket (ADB WRTE) and wait for the acknowledgement."""
        from adb_shell.adb_device import AdbMessage
        from adb_shell import constants

        device, info = self._scrcpy_device, self._adb_info
        if not device or not info:
            raise ScrcpyConnectionError("Not connected")
        msg = AdbMessage(constants.WRTE, info.local_id, info.remote_id, payload)
        device._io_manager.send(msg, info)
        cmd, _data = device._read_until([constants.OKAY, constants.CLSE], info)
        if cmd == constants.CLSE:
            raise ScrcpyConnectionError("Received CLSE from scrcpy stream while writing.")

    def send_keycode(self, keycode_name: str) -> None:
        """
        Send a key event (down + up) to the device.

        Args:
            keycode_name: Android keycode name (e.g., "KEYCODE_DPAD_UP")
        """
        keycode = AKEYCODE_MAP.get(keycode_name)
        if keycode is None:
            logger.warning(f"Unknown keycode: {keycode_name}")
            return

        # Send key down then key up
        self._send_key_event(keycode, AKEY_EVENT_ACTION_DOWN)
        self._send_key_event(keycode, AKEY_EVENT_ACTION_UP)

    def send_key_down(self, keycode_name: str) -> None:
        """
        Send only a key down event to the device.
        
        Used for long-press functionality - call send_key_up after desired delay.

        Args:
            keycode_name: Android keycode name (e.g., "KEYCODE_DPAD_CENTER")
        """
        keycode = AKEYCODE_MAP.get(keycode_name)
        if keycode is None:
            logger.warning(f"Unknown keycode: {keycode_name}")
            return
        self._send_key_event(keycode, AKEY_EVENT_ACTION_DOWN)

    def send_key_up(self, keycode_name: str) -> None:
        """
        Send only a key up event to the device.
        
        Used to complete a long-press started with send_key_down.

        Args:
            keycode_name: Android keycode name (e.g., "KEYCODE_DPAD_CENTER")
        """
        keycode = AKEYCODE_MAP.get(keycode_name)
        if keycode is None:
            logger.warning(f"Unknown keycode: {keycode_name}")
            return
        self._send_key_event(keycode, AKEY_EVENT_ACTION_UP)

    def send_long_press(self, keycode_name: str, duration_ms: int = 600) -> None:
        """
        Send a long-press event to the device.
        
        This sends key down, waits for the specified duration, then sends key up.
        Android typically recognizes a long-press after ~500ms.
        
        Note: This is a blocking call. For non-blocking long-press, use
        send_key_down followed by a delayed send_key_up in your application.

        Args:
            keycode_name: Android keycode name (e.g., "KEYCODE_DPAD_CENTER")
            duration_ms: How long to hold the key, in milliseconds (default 600ms)
        """
        keycode = AKEYCODE_MAP.get(keycode_name)
        if keycode is None:
            logger.warning(f"Unknown keycode: {keycode_name}")
            return
        
        self._send_key_event(keycode, AKEY_EVENT_ACTION_DOWN)
        time.sleep(duration_ms / 1000.0)
        self._send_key_event(keycode, AKEY_EVENT_ACTION_UP)

    def _send_key_event(self, keycode: int, action: int) -> None:
        """Send a key event, through the virtual D-pad if it has the key."""
        bit = _HID_DPAD_BITS.get(keycode, 0) if self._has_uhid else 0
        if action == AKEY_EVENT_ACTION_DOWN:
            use_dpad = bit and time.monotonic() >= self._dpad_ready_at
        else:
            use_dpad = self._dpad_state & bit  # release where it was pressed
        if use_dpad:
            if action == AKEY_EVENT_ACTION_DOWN:
                self._dpad_state |= bit
            else:
                self._dpad_state &= ~bit
            self._uhid_input(_HID_ID_DPAD, bytes([self._dpad_state]))
            return

        # Control message format for key event:
        # - type (1 byte): SC_CONTROL_MSG_TYPE_INJECT_KEYCODE = 0
        # - action (1 byte): AKEY_EVENT_ACTION_DOWN=0 or UP=1
        # - keycode (4 bytes, big-endian)
        # - repeat (4 bytes, big-endian)
        # - metastate (4 bytes, big-endian)
        msg = struct.pack(
            ">BBIII",
            SC_CONTROL_MSG_TYPE_INJECT_KEYCODE,
            action,
            keycode,
            0,  # repeat
            0,  # metastate
        )
        self._scrcpy_send(msg)

    def send_text(self, text: str) -> None:
        """
        Type text into the focused text field on the device.

        Args:
            text: Text string to send
        """
        if text:
            self._scrcpy_send(pack_text(text))

    def _uhid_create(self, hid_id: int, descriptor: bytes) -> None:
        """Plug a virtual USB device into the TV."""
        name = b"TV Remote"
        self._scrcpy_send(
            struct.pack(">BHHHB", SC_CONTROL_MSG_TYPE_UHID_CREATE, hid_id, 0, 0, len(name))
            + name
            + struct.pack(">H", len(descriptor))
            + descriptor
        )

    def _uhid_input(self, hid_id: int, report: bytes) -> None:
        self._scrcpy_send(struct.pack(">BHH", SC_CONTROL_MSG_TYPE_UHID_INPUT, hid_id, len(report)) + report)

    def _open_dpad(self) -> None:
        """Plug in the virtual D-pad, which stays until disconnecting.

        Without access to /dev/uhid the arrow keys are injected like the others.
        """
        self._dpad_state = 0
        try:
            self._has_uhid = "yes" in self._adb.shell("[ -w /dev/uhid ] && echo yes").stdout
        except Exception as e:
            logger.debug(f"Could not check for UHID support: {e}")
            self._has_uhid = False
        if self._has_uhid:
            self._uhid_create(_HID_ID_DPAD, _HID_DPAD_DESCRIPTOR)
            self._dpad_ready_at = time.monotonic() + _HID_DPAD_SETUP_S

    def open_mouse(self) -> None:
        """Plug a virtual mouse into the TV; its pointer shows on the first motion."""
        self._uhid_create(_HID_ID_MOUSE, _HID_MOUSE_DESCRIPTOR)

    def send_mouse(self, dx: int = 0, dy: int = 0, *, pressed: bool = False, hscroll: int = 0, vscroll: int = 0) -> None:
        """Move the pointer, scroll and/or set the state of the left button.

        All values must be within -127..127.
        """
        self._uhid_input(_HID_ID_MOUSE, struct.pack(">Bbbbb", int(pressed), dx, dy, vscroll, hscroll))

    def close_mouse(self) -> None:
        """Unplug the virtual mouse."""
        self._scrcpy_send(struct.pack(">BH", SC_CONTROL_MSG_TYPE_UHID_DESTROY, _HID_ID_MOUSE))

    def expand_notification_panel(self) -> None:
        """
        Expand the notification panel on the device.
        
        This opens the notification/quick settings panel on Android TV.
        """
        # Control message format for expand notification panel:
        # - type (1 byte): SC_CONTROL_MSG_TYPE_EXPAND_NOTIFICATION_PANEL = 5
        msg = struct.pack(">B", SC_CONTROL_MSG_TYPE_EXPAND_NOTIFICATION_PANEL)
        self._scrcpy_send(msg)
