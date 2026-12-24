"""
Android TV Remote protocol (v2) client.

This is the protocol used by Google's own TV remote apps. It needs no
developer options on the TV: the client pairs once by entering a PIN shown on
the TV screen, after which its TLS client certificate is trusted.

- Pairing service: TLS on port 6467 (AtvPairingSession)
- Remote service: TLS on port 6466 (AtvRemoteClient)

Messages are protocol buffers, each prefixed with its varint length. The
message layouts follow the community-documented protocol (see the
`androidtvremote2` project); they are encoded by hand in protobuf_lite.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import socket
import ssl
import threading
import time
from typing import Callable, Optional

from .adb_client import DeviceInfo
from .protobuf_lite import Message, field, frame, message, split_frames
from .scrcpy_controller import AKEYCODE_MAP
from .tls_identity import (
    TlsIdentityPaths,
    ensure_tls_identity,
    rsa_public_numbers_from_cert,
    rsa_public_numbers_from_pem,
    subject_attributes_from_cert,
)

logger = logging.getLogger(__name__)

REMOTE_PORT = 6466
PAIRING_PORT = 6467

# Keycodes accepted by the remote service are Android KeyEvent codes.
KEYCODES = dict(AKEYCODE_MAP)

# RemoteDirection
_DIRECTION_START_LONG = 1
_DIRECTION_END_LONG = 2
_DIRECTION_SHORT = 3

# Feature bitmask announced in RemoteConfigure (ping, key, IME, power, volume, app links).
_FEATURES = 622

# Seconds without any message (the TV pings every ~5 s) before the link is considered dead.
_IDLE_TIMEOUT_S = 20.0


class AtvRemoteError(Exception):
    """Base error for the Android TV Remote protocol."""


class AtvUnreachableError(AtvRemoteError):
    """The TV did not accept a TCP connection on the remote port."""


class AtvNotPairedError(AtvRemoteError):
    """The TV rejected our certificate; pairing is required."""


class AtvPairingError(AtvRemoteError):
    """Pairing failed."""


class AtvPairingUnsupportedError(AtvPairingError):
    """The TV's remote service is too old for PIN pairing (it hangs up on the request)."""


class AtvInvalidPinError(AtvPairingError):
    """The entered PIN was wrong."""


def _ssl_context(identity: TlsIdentityPaths) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # TVs use self-signed certificates; trust is established by pairing instead.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.load_cert_chain(str(identity.cert), str(identity.key))
    return ctx


def is_port_open(host: str, port: int, timeout_s: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


_OID_CN = "2.5.4.3"
_OID_DN_QUALIFIER = "2.5.4.46"


def probe_device_model(host: str, timeout_s: float = 2.0) -> str | None:
    """Read the TV's model name without pairing.

    The pairing port's certificate names the device, e.g.
    "dnQualifier=jaws/jaws/MiTV-AFKR0" or "CN=atvremote/QM16XE_U/QM16XE_U/QM163E/<serial>".
    Only a TLS handshake is made; nothing is shown on the TV. Blocking.
    """
    try:
        ctx = _ssl_context(ensure_tls_identity())
        with socket.create_connection((host, PAIRING_PORT), timeout=timeout_s) as raw:
            with ctx.wrap_socket(raw) as tls:
                der = tls.getpeercert(binary_form=True)
        subject = subject_attributes_from_cert(der) if der else {}
    except (OSError, ssl.SSLError, ValueError, IndexError):
        return None
    qualifier = subject.get(_OID_DN_QUALIFIER, "").split("/")
    if len(qualifier) >= 3 and qualifier[2]:
        return qualifier[2]
    cn = subject.get(_OID_CN, "").split("/")
    if len(cn) >= 4 and cn[0] == "atvremote" and cn[3]:
        return cn[3]
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Pairing
# ─────────────────────────────────────────────────────────────────────────────

# OuterMessage fields
_P_PROTOCOL_VERSION = 1
_P_STATUS = 2
_P_PAIRING_REQUEST = 10
_P_PAIRING_REQUEST_ACK = 11
_P_OPTIONS = 20
_P_CONFIGURATION = 30
_P_CONFIGURATION_ACK = 31
_P_SECRET = 40
_P_SECRET_ACK = 41

_STATUS_OK = 200
_STATUS_BAD_SECRET = 402

_ENCODING_HEXADECIMAL = 3
_ROLE_INPUT = 1
_PIN_LENGTH = 6


def _int_bytes(value: int) -> bytes:
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


class AtvPairingSession:
    """One pairing attempt. Blocking; run start() and finish() off the UI thread.

    start() makes the TV display a 6-character PIN; finish(pin) completes pairing.
    """

    def __init__(self, host: str, *, client_name: str = "TV Remote", timeout_s: float = 10.0) -> None:
        self._host = host
        self._client_name = client_name
        self._timeout_s = timeout_s
        self._sock: Optional[ssl.SSLSocket] = None
        self._buffer = bytearray()
        self._identity: Optional[TlsIdentityPaths] = None

    @property
    def host(self) -> str:
        return self._host

    def start(self) -> None:
        self._identity = ensure_tls_identity()
        ctx = _ssl_context(self._identity)
        try:
            raw = socket.create_connection((self._host, PAIRING_PORT), timeout=self._timeout_s)
        except OSError as e:
            raise AtvUnreachableError(f"Pairing port {PAIRING_PORT} is not reachable: {e}") from e
        try:
            self._sock = ctx.wrap_socket(raw)
        except (ssl.SSLError, OSError) as e:
            raw.close()
            raise AtvPairingError(f"TLS handshake failed: {e}") from e

        self._send(field(_P_PAIRING_REQUEST, message(
            field(1, "atvremote"),          # service_name
            field(2, self._client_name),    # client_name
        )))
        try:
            self._expect(_P_PAIRING_REQUEST_ACK)
        except AtvPairingError as e:
            if isinstance(e, AtvInvalidPinError) or "closed" not in str(e) and "lost" not in str(e):
                raise
            # Android TV Remote Service 2.x accepts TLS but drops the v2 pairing request.
            raise AtvPairingUnsupportedError(
                "The TV hung up on the pairing request; its Android TV Remote Service is probably outdated"
            ) from e

        encoding = message(field(1, _ENCODING_HEXADECIMAL), field(2, _PIN_LENGTH))
        self._send(field(_P_OPTIONS, message(
            field(1, encoding),             # input_encodings
            field(3, _ROLE_INPUT),          # preferred_role
        )))
        self._expect(_P_OPTIONS)

        self._send(field(_P_CONFIGURATION, message(
            field(1, encoding),
            field(2, _ROLE_INPUT),          # client_role
        )))
        self._expect(_P_CONFIGURATION_ACK)
        # The TV now shows the PIN.

    def finish(self, pin: str) -> None:
        if not self._sock or not self._identity:
            raise AtvPairingError("Pairing was not started")
        pin = pin.strip().upper()
        if len(pin) != _PIN_LENGTH or any(c not in "0123456789ABCDEF" for c in pin):
            raise AtvInvalidPinError("The code must be 6 characters (0-9, A-F)")

        client_n, client_e = rsa_public_numbers_from_pem(self._identity.cert.read_bytes())
        server_der = self._sock.getpeercert(binary_form=True)
        if not server_der:
            raise AtvPairingError("TV did not present a certificate")
        server_n, server_e = rsa_public_numbers_from_cert(server_der)

        digest = hashlib.sha256()
        for value in (client_n, client_e, server_n, server_e):
            digest.update(_int_bytes(value))
        digest.update(bytes.fromhex(pin[2:]))
        secret = digest.digest()

        # The first byte of the PIN is a checksum of the hash.
        if secret[0] != int(pin[:2], 16):
            raise AtvInvalidPinError("Wrong code")

        self._send(field(_P_SECRET, message(field(1, secret))))
        self._expect(_P_SECRET_ACK)
        self.close()

    def close(self) -> None:
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _send(self, body: bytes) -> None:
        assert self._sock is not None
        payload = message(field(_P_PROTOCOL_VERSION, 2), field(_P_STATUS, _STATUS_OK), body)
        self._sock.sendall(frame(payload))

    def _expect(self, number: int) -> Message:
        msg = self._receive()
        status = msg.int(_P_STATUS)
        if status == _STATUS_BAD_SECRET:
            raise AtvInvalidPinError("Wrong code")
        if status != _STATUS_OK:
            raise AtvPairingError(f"TV returned status {status}")
        if not msg.has(number):
            raise AtvPairingError(f"Unexpected pairing message (fields {msg.numbers()})")
        return msg

    def _receive(self) -> Message:
        assert self._sock is not None
        while True:
            frames = split_frames(self._buffer)
            if frames:
                # Keep any extra frames for the next call.
                for extra in reversed(frames[1:]):
                    self._buffer[:0] = frame(extra)
                return Message(frames[0])
            try:
                chunk = self._sock.recv(4096)
            except (OSError, ssl.SSLError) as e:
                raise AtvPairingError(f"Connection lost during pairing: {e}") from e
            if not chunk:
                raise AtvPairingError("TV closed the pairing connection")
            self._buffer.extend(chunk)


# ─────────────────────────────────────────────────────────────────────────────
# Remote control
# ─────────────────────────────────────────────────────────────────────────────

# RemoteMessage fields
_R_CONFIGURE = 1
_R_SET_ACTIVE = 2
_R_ERROR = 3
_R_PING_REQUEST = 8
_R_PING_RESPONSE = 9
_R_KEY_INJECT = 10
_R_IME_KEY_INJECT = 20
_R_IME_BATCH_EDIT = 21
_R_START = 40
_R_SET_VOLUME_LEVEL = 50
_R_APP_LINK_LAUNCH = 90


class AtvRemoteClient:
    """Connection to the TV's remote service.

    Exposes the same input methods as ScrcpyServerController so the UI can use
    either transport. Network I/O runs on a private asyncio loop in a daemon
    thread; the public methods are thread-safe. Callbacks run on that thread.
    """

    def __init__(self, host: str, *, client_name: str = "TV Remote") -> None:
        self._host = host
        self._client_name = client_name
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._thread: Optional[threading.Thread] = None
        self._task: Optional[asyncio.Task] = None
        self._ready = threading.Event()
        self._connect_error: Optional[Exception] = None
        self._connected = False
        self._closing = False

        self._on_disconnect: Optional[Callable[[], None]] = None
        self._on_state: Optional[Callable[[], None]] = None

        self._device_info: Optional[DeviceInfo] = None
        self._volume: Optional[tuple[int, int, bool]] = None
        self._is_on: Optional[bool] = None
        self._current_app: Optional[str] = None
        self._ime_counter = 0
        self._ime_field_counter = 0
        self._last_activity = 0.0

    # -- properties ----------------------------------------------------------

    @property
    def host(self) -> str:
        return self._host

    @property
    def connected(self) -> bool:
        return self._connected

    def is_alive(self) -> bool:
        """The TV pings regularly, so a lost connection is noticed by itself."""
        return self._connected

    @property
    def busy(self) -> bool:
        """True while sent data is still waiting to go out to the TV."""
        writer = self._writer
        return bool(writer and writer.transport.get_write_buffer_size())

    @property
    def device_info(self) -> Optional[DeviceInfo]:
        return self._device_info

    @property
    def volume(self) -> Optional[tuple[int, int, bool]]:
        """(level, max, muted), once the TV has reported it."""
        return self._volume

    @property
    def is_on(self) -> Optional[bool]:
        return self._is_on

    @property
    def current_app(self) -> Optional[str]:
        return self._current_app

    def set_disconnect_handler(self, handler: Optional[Callable[[], None]]) -> None:
        """Called (from the I/O thread) when the connection drops unexpectedly."""
        self._on_disconnect = handler

    def set_state_handler(self, handler: Optional[Callable[[], None]]) -> None:
        """Called (from the I/O thread) when volume, power or the current app change."""
        self._on_state = handler

    # -- lifecycle -----------------------------------------------------------

    def connect(self, timeout_s: float = 8.0) -> None:
        """Connect and wait for the TV's configuration message. Blocking.

        Raises AtvUnreachableError, AtvNotPairedError or AtvRemoteError.
        """
        if self._connected:
            return
        identity = ensure_tls_identity()
        ctx = _ssl_context(identity)
        self._ready.clear()
        self._connect_error = None
        self._closing = False
        self._thread = threading.Thread(
            target=self._run, args=(ctx, timeout_s), name="atv-remote", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(timeout_s + 2.0):
            self.disconnect()
            raise AtvRemoteError("Timed out connecting to the TV")
        if self._connect_error:
            raise self._connect_error

    def disconnect(self) -> None:
        self._closing = True
        self._connected = False
        loop, task = self._loop, self._task
        if loop and task and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        self._thread = None

    def _run(self, ctx: ssl.SSLContext, timeout_s: float) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            self._task = loop.create_task(self._main(ctx, timeout_s))
            loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # pragma: no cover - defensive
            logger.debug(f"Remote loop ended: {e}")
        finally:
            was_connected = self._connected
            self._connected = False
            self._writer = None
            if not self._ready.is_set():
                self._connect_error = self._connect_error or AtvRemoteError("Connection closed")
                self._ready.set()
            loop.close()
            if was_connected and not self._closing and self._on_disconnect:
                self._on_disconnect()

    async def _main(self, ctx: ssl.SSLContext, timeout_s: float) -> None:
        # TCP first, so an unreachable TV can be told apart from a rejected certificate.
        try:
            raw = socket.create_connection((self._host, REMOTE_PORT), timeout=timeout_s)
        except OSError as e:
            self._fail(AtvUnreachableError(f"{self._host}:{REMOTE_PORT} is not reachable: {e}"))
            return
        raw.setblocking(False)
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(sock=raw, ssl=ctx, server_hostname=""), timeout_s
            )
        except (ssl.SSLError, ConnectionError, asyncio.IncompleteReadError) as e:
            raw.close()
            self._fail(AtvNotPairedError(f"TV rejected the connection: {e}"))
            return
        except (OSError, asyncio.TimeoutError) as e:
            raw.close()
            self._fail(AtvRemoteError(f"TLS connection failed: {e}"))
            return

        self._writer = writer
        buffer = bytearray()
        self._last_activity = time.monotonic()
        try:
            while True:
                if self._ready.is_set():
                    # The TV holds back its pings while we keep sending keys, so
                    # count our own traffic as activity too.
                    wait = self._last_activity + _IDLE_TIMEOUT_S - time.monotonic()
                    if wait <= 0:
                        logger.info("Remote connection idle for too long; closing")
                        return
                else:
                    wait = timeout_s
                try:
                    chunk = await asyncio.wait_for(reader.read(65536), wait)
                except (ssl.SSLError, ConnectionError) as e:
                    if not self._ready.is_set():
                        # With TLS 1.3 an untrusted client certificate surfaces on first read.
                        self._fail(AtvNotPairedError(f"TV rejected the connection: {e}"))
                    else:
                        logger.info(f"Remote connection lost: {e}")
                    return
                except asyncio.TimeoutError:
                    if not self._ready.is_set():
                        self._fail(AtvRemoteError("TV did not respond"))
                        return
                    continue  # re-check the deadline; we may have sent something meanwhile
                if not chunk:
                    if not self._ready.is_set():
                        self._fail(AtvNotPairedError("TV closed the connection"))
                    else:
                        logger.info("TV closed the remote connection")
                    return
                self._last_activity = time.monotonic()
                buffer.extend(chunk)
                for payload in split_frames(buffer):
                    self._handle(Message(payload))
        finally:
            try:
                writer.close()
            except Exception:
                pass

    def _fail(self, error: Exception) -> None:
        self._connect_error = error
        self._ready.set()

    # -- incoming messages -----------------------------------------------------

    def _handle(self, msg: Message) -> None:
        state_changed = False

        if msg.has(_R_CONFIGURE):
            info = msg.msg(_R_CONFIGURE).msg(2)
            self._device_info = DeviceInfo(
                manufacturer=info.str(2), model=info.str(1), version=""
            )
            self._write(field(_R_CONFIGURE, message(
                field(1, _FEATURES),
                field(2, message(
                    field(1, self._client_name),     # model
                    field(2, "android-tv-remote"),   # vendor
                    field(3, 1),
                    field(4, "1"),
                    field(5, "atvremote"),           # package_name
                    field(6, "1.0.0"),               # app_version
                )),
            )))

        if msg.has(_R_SET_ACTIVE):
            self._write(field(_R_SET_ACTIVE, message(field(1, _FEATURES))))
            # The TV rejects commands sent before this exchange, so only now
            # report the connection as usable.
            if not self._ready.is_set():
                self._connected = True
                self._ready.set()

        if msg.has(_R_PING_REQUEST):
            val = msg.msg(_R_PING_REQUEST).int(1)
            self._write(field(_R_PING_RESPONSE, message(field(1, val))))

        if msg.has(_R_ERROR):
            err = msg.msg(_R_ERROR)
            logger.warning(f"TV reported a remote error for message fields {err.msg(2).numbers()}")

        if msg.has(_R_IME_KEY_INJECT):
            app = msg.msg(_R_IME_KEY_INJECT).msg(1).str(12)
            if app and app != self._current_app:
                self._current_app = app
                state_changed = True

        if msg.has(_R_IME_BATCH_EDIT):
            edit = msg.msg(_R_IME_BATCH_EDIT)
            self._ime_counter = edit.int(1)
            self._ime_field_counter = edit.int(2)

        if msg.has(_R_START):
            self._is_on = bool(msg.msg(_R_START).int(1))
            state_changed = True

        if msg.has(_R_SET_VOLUME_LEVEL):
            vol = msg.msg(_R_SET_VOLUME_LEVEL)
            self._volume = (vol.int(7), vol.int(6), bool(vol.int(8)))
            state_changed = True

        if state_changed and self._on_state:
            try:
                self._on_state()
            except Exception as e:
                logger.debug(f"State handler failed: {e}")

    # -- outgoing messages -----------------------------------------------------

    def _write(self, body: bytes) -> None:
        """Write a message. Must run on the I/O loop."""
        if self._writer:
            self._writer.write(frame(body))
            self._last_activity = time.monotonic()

    def _send(self, body: bytes) -> None:
        """Thread-safe send."""
        loop = self._loop
        if not self._connected or not loop or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._write, body)
        except RuntimeError:
            pass  # loop shut down meanwhile

    def _send_key(self, keycode_name: str, direction: int) -> None:
        keycode = KEYCODES.get(keycode_name)
        if keycode is None:
            logger.warning(f"Unknown keycode: {keycode_name}")
            return
        self._send(field(_R_KEY_INJECT, message(field(1, keycode), field(2, direction))))

    def send_keycode(self, keycode_name: str) -> None:
        self._send_key(keycode_name, _DIRECTION_SHORT)

    def send_key_down(self, keycode_name: str) -> None:
        self._send_key(keycode_name, _DIRECTION_START_LONG)

    def send_key_up(self, keycode_name: str) -> None:
        self._send_key(keycode_name, _DIRECTION_END_LONG)

    def send_long_press(self, keycode_name: str, duration_ms: int = 600) -> None:
        """Blocking: holds the key for duration_ms."""
        self.send_key_down(keycode_name)
        time.sleep(duration_ms / 1000.0)
        self.send_key_up(keycode_name)

    def send_text(self, text: str) -> None:
        """Type text into the focused text field on the TV."""
        if not text:
            return
        cursor = len(text) - 1
        self._send(field(_R_IME_BATCH_EDIT, message(
            field(1, self._ime_counter),
            field(2, self._ime_field_counter),
            field(3, message(                      # edit_info
                field(1, 1),                       # insert
                field(2, message(                  # text_field_status
                    field(1, cursor),              # start
                    field(2, cursor),              # end
                    field(3, text),                # value
                )),
            )),
        )))

    def open_link(self, url: str) -> None:
        """Open a web address with the TV's default app for it.

        The TV doesn't report whether that worked.
        """
        self._send(field(_R_APP_LINK_LAUNCH, message(field(1, url))))

    def expand_notification_panel(self) -> None:
        """Open the notification/quick settings panel.

        The TV ignores KEYCODE_NOTIFICATION, but a long Home press opens the
        panel. Non-blocking: the key-up is scheduled on the I/O loop.
        """
        loop = self._loop
        if not self._connected or not loop or loop.is_closed():
            return
        down = field(_R_KEY_INJECT, message(field(1, KEYCODES["KEYCODE_HOME"]), field(2, _DIRECTION_START_LONG)))
        up = field(_R_KEY_INJECT, message(field(1, KEYCODES["KEYCODE_HOME"]), field(2, _DIRECTION_END_LONG)))

        def press() -> None:
            self._write(down)
            loop.call_later(0.6, self._write, up)

        try:
            loop.call_soon_threadsafe(press)
        except RuntimeError:
            pass  # loop shut down meanwhile
