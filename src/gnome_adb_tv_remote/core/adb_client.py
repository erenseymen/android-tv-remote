"""
ADB TCP Client for connecting to Android devices over the network.

Provides a high-level interface for connecting to Android devices via 
ADB-over-TCP (port 5555), handling RSA key authentication, and executing
shell commands.
"""

from __future__ import annotations

import logging
import re
import shlex
import socket
import threading
from dataclasses import dataclass, replace

from .i18n import _
from .keystore import ensure_adb_keys_exist

logger = logging.getLogger(__name__)


# Largest ADB packet payload to send; see AdbTcpClient.connect()
_MAX_PUSH_PACKET = 64 * 1024


class AdbAuthRequiredError(RuntimeError):
    """Raised when the device requires the user to authorize the RSA key."""


class AdbConnectError(RuntimeError):
    """Raised when we couldn't connect/authenticate to the device."""


@dataclass(frozen=True)
class ShellResult:
    stdout: str


@dataclass(frozen=True)
class DeviceInfo:
    manufacturer: str
    model: str
    version: str




@dataclass(frozen=True)
class DeviceStatus:
    """Current status of the connected device."""
    screen_on: bool
    volume_level: int  # 0-100 percentage
    volume_max: int  # Maximum volume level
    battery_level: int | None  # 0-100 percentage, None if not available (TV)
    battery_charging: bool | None  # None if not available
    memory_used_mb: int
    memory_total_mb: int
    storage_used_gb: float
    storage_total_gb: float


@dataclass(frozen=True)
class MediaInfo:
    """Information about the currently playing media."""
    title: str | None  # Track/video title
    artist: str | None  # Artist/channel name
    album: str | None  # Album name (if available)
    package_name: str | None  # App playing the media
    playback_state: str  # "Playing", "Paused", or "Stopped"
    position_ms: int  # Current playback position in milliseconds
    duration_ms: int  # Total duration in milliseconds (0 if unknown)


# Session header inside "Sessions Stack", e.g.
#   "    starboard com.google.android.youtube.tv/starboard (userId=0)"
_SESSION_HEADER_RE = re.compile(r"^\s+\S.*?\s([A-Za-z][\w.]*)/\S+ \(userId=\d+\)\s*$")
# PlaybackState state: "state=3" (Android <= 12) or "state=PLAYING(3)" (newer)
_PLAYBACK_STATE_RE = re.compile(r"PlaybackState \{state=(?:[A-Z_]+\()?(\d+)")
_MEDIA_BUTTON_SESSION_RE = re.compile(r"Media button session is ([A-Za-z][\w.]*)/")

# PlaybackState codes
_STATE_PAUSED = 2
_STATE_PLAYING = 3
_STATE_FAST_FORWARDING = 4
_STATE_REWINDING = 5
_STATE_BUFFERING = 6
_PLAYING_LIKE_STATES = {
    _STATE_PLAYING, _STATE_FAST_FORWARDING, _STATE_REWINDING, _STATE_BUFFERING,
}


def _clean_field(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value or value.lower() == "null":
        return None
    return value


def _parse_description(description: str) -> tuple[str | None, str | None, str | None]:
    """Split a MediaDescription string into (title, subtitle, description).

    MediaDescription.toString() joins the three fields with ", ". Titles often
    contain commas themselves, so split from the right.
    """
    parts = description.rsplit(", ", 2)
    if len(parts) < 3:
        parts += [None] * (3 - len(parts))
    return _clean_field(parts[0]), _clean_field(parts[1]), _clean_field(parts[2])


def parse_media_session_dump(dump: str, now_ms: int | None = None) -> MediaInfo | None:
    """Parse ``dumpsys media_session`` output into a MediaInfo.

    The dump lists every session; each one is parsed on its own so that an
    inactive session further down the stack (e.g. Bluetooth in an error state)
    can't overwrite the values of the one actually playing.

    Args:
        dump: Output of ``dumpsys media_session``.
        now_ms: Device uptime (elapsedRealtime) in ms. When given, the position
            of a playing session is advanced by the time since its last update.

    Returns:
        MediaInfo for the best active session that is playing or paused,
        or None.
    """
    sessions: list[dict] = []
    current: dict | None = None
    media_button_pkg: str | None = None

    for raw_line in dump.split("\n"):
        line = raw_line.strip()

        mb_match = _MEDIA_BUTTON_SESSION_RE.search(line)
        if mb_match:
            media_button_pkg = mb_match.group(1)
            continue

        header = _SESSION_HEADER_RE.match(raw_line)
        if header and "Media button session" not in raw_line:
            current = {
                "package": header.group(1),
                "active": False,
                "state": None,
                "position": 0,
                "speed": 1.0,
                "updated": None,
                "description": None,
            }
            sessions.append(current)
            continue

        if current is None:
            continue
        # Sections after the session stack are not indented like session fields
        if raw_line and not raw_line.startswith("      "):
            current = None
            continue

        if line.startswith("package="):
            current["package"] = line.split("=", 1)[1].strip() or current["package"]
        elif line.startswith("active="):
            current["active"] = line.split("=", 1)[1].strip() == "true"
        elif line.startswith("state=PlaybackState"):
            state_match = _PLAYBACK_STATE_RE.search(line)
            if state_match:
                current["state"] = int(state_match.group(1))
            pos_match = re.search(r"[{ ]position=(-?\d+)", line)
            if pos_match:
                current["position"] = max(0, int(pos_match.group(1)))
            speed_match = re.search(r"speed=(-?[\d.]+)", line)
            if speed_match:
                try:
                    current["speed"] = float(speed_match.group(1))
                except ValueError:
                    pass
            upd_match = re.search(r"updated=(\d+)", line)
            if upd_match:
                current["updated"] = int(upd_match.group(1))
        elif line.startswith("metadata:") and "description=" in line:
            current["description"] = line.split("description=", 1)[1]

    candidates = [
        s for s in sessions
        if s["active"] and (s["state"] in _PLAYING_LIKE_STATES or s["state"] == _STATE_PAUSED)
    ]
    if not candidates:
        return None

    def rank(s: dict) -> tuple[int, int, int]:
        playing = 1 if s["state"] in _PLAYING_LIKE_STATES else 0
        is_media_button = 1 if s["package"] == media_button_pkg else 0
        has_metadata = 1 if s["description"] else 0
        return (playing, is_media_button, has_metadata)

    # max() keeps the first of equal ranks, i.e. the topmost in the stack
    best = max(candidates, key=rank)

    title = artist = album = None
    if best["description"]:
        title, artist, album = _parse_description(best["description"])

    position_ms = best["position"]
    if (
        now_ms is not None
        and best["updated"] is not None
        and best["state"] in _PLAYING_LIKE_STATES
        and now_ms > best["updated"]
    ):
        position_ms += int((now_ms - best["updated"]) * best["speed"])
        position_ms = max(0, position_ms)

    return MediaInfo(
        title=title,
        artist=artist,
        album=album,
        package_name=best["package"],
        playback_state="Playing" if best["state"] in _PLAYING_LIKE_STATES else "Paused",
        position_ms=position_ms,
        duration_ms=0,
    )


def parse_notification_text(dump: str, title: str) -> str | None:
    """Return the text of the notification with this title.

    Args:
        dump: Output of ``dumpsys notification --noredact``.
        title: Exact title of the wanted notification.
    """
    for record in dump.split("NotificationRecord(")[1:]:
        fields = dict(re.findall(r"^\s*android\.(title|text)=\w+ \((.*)\)\s*$", record, re.MULTILINE))
        if fields.get("title", "").strip() == title:
            return _clean_field(fields.get("text"))
    return None


def parse_wakefulness(dump: str) -> bool | None:
    """Whether the screen is on, from ``dumpsys power``. A screensaver (Dreaming) counts as on."""
    match = re.search(r"mWakefulness=(\w+)", dump)
    return match[1] in ("Awake", "Dreaming") if match else None


def _fail_on_closed_connection(device) -> None:
    """Raise an error as soon as the TV closes the connection.

    adb_shell takes the empty read of a closed socket for missing data and reads
    again without waiting, which keeps a CPU core busy until its read timeout.
    """
    transport = device._io_manager._transport
    bulk_read = transport.bulk_read

    def checked_read(numbytes, transport_timeout_s):
        data = bulk_read(numbytes, transport_timeout_s)
        if not data:
            raise ConnectionResetError(_("The TV closed the connection"))
        return data

    transport.bulk_read = checked_read


class AdbTcpClient:
    def __init__(self, host: str, *, port: int = 5555, timeout_s: float = 8.0) -> None:
        self._host = host
        self._port = port
        self._timeout_s = timeout_s
        self._device = None
        # adb_shell sometimes loses a reply when commands run at the same time
        self._shell_lock = threading.Lock()
        # Artist from the media notification, for the track in _artist_key
        self._artist_key: tuple[str, str] | None = None
        self._artist: str | None = None
        self._artist_tries = 0

    @property
    def host(self) -> str:
        return self._host

    @property
    def connected(self) -> bool:
        """Check if the client is currently connected to a device."""
        return self._device is not None

    def connect(self) -> None:
        """Connect and authenticate to ADB-over-TCP.

        This is blocking and should be run in a worker thread.
        """
        from adb_shell.adb_device import AdbDeviceTcp  # type: ignore
        from adb_shell.auth.sign_pythonrsa import PythonRSASigner  # type: ignore

        try:
            from adb_shell.exceptions import (  # type: ignore
                AdbConnectionError,
                AdbTimeoutError,
                DeviceAuthError,
            )
        except Exception:  # pragma: no cover
            AdbConnectionError = Exception  # type: ignore
            AdbTimeoutError = Exception  # type: ignore
            DeviceAuthError = Exception  # type: ignore

        keys = ensure_adb_keys_exist()
        # adb-shell's docs show reading these as text (not bytes)
        pub = keys.public_key.read_text(encoding="utf-8")
        priv = keys.private_key.read_text(encoding="utf-8")
        signer = PythonRSASigner(pub, priv)

        try:
            dev = AdbDeviceTcp(self._host, self._port, default_transport_timeout_s=float(self._timeout_s))
        except TypeError:
            dev = AdbDeviceTcp(self._host, self._port, default_timeout_s=float(self._timeout_s))
        _fail_on_closed_connection(dev)

        try:
            dev.connect(rsa_keys=[signer], auth_timeout_s=1.0)
        except DeviceAuthError as e:
            raise AdbAuthRequiredError(_("Authorize this computer on the TV, then retry.")) from e
        except (AdbTimeoutError, AdbConnectionError) as e:
            raise AdbConnectError(str(e) or _("ADB connection failed")) from e
        except Exception as e:
            msg = str(e)
            if "unauthorized" in msg.lower() or "auth" in msg.lower():
                raise AdbAuthRequiredError(_("Authorize this computer on the TV, then retry.")) from e
            raise AdbConnectError(msg or _("ADB connection failed")) from e

        # Devices announce a max payload of up to 1 MB, and adb_shell then sends
        # file pushes in WRTE packets that large. Some TVs never acknowledge
        # packets of 256 KB or more, so a push of scrcpy-server (~700 KB) hangs.
        if getattr(dev, "_maxdata", 0) > _MAX_PUSH_PACKET:
            dev._maxdata = _MAX_PUSH_PACKET

        # adb_shell writes packet headers and payloads separately. Without this,
        # the kernel holds the payload back until the TV acknowledges the header.
        sock = dev._io_manager._transport._connection
        if sock:  # None if the TV dropped the connection right away
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        self._device = dev

    def disconnect(self) -> None:
        dev = self._device
        self._device = None
        if not dev:
            return
        try:
            dev.close()
        except Exception:
            pass

    def get_device_info(self) -> DeviceInfo:
        """Retrieve basic device information via getprop.

        This is blocking and should be run in a worker thread.
        """
        # Combine commands to save RTT
        # We use a separator that unlikely to be in the output
        sep = "|||"
        cmd = f"getprop ro.product.manufacturer; echo '{sep}'; getprop ro.product.model; echo '{sep}'; getprop ro.build.version.release"
        
        output = self.shell(cmd).stdout
        parts = output.split(sep)
        
        manufacturer = parts[0].strip() if len(parts) > 0 else "Unknown"
        model = parts[1].strip() if len(parts) > 1 else "Android Device"
        version = parts[2].strip() if len(parts) > 2 else "Unknown"

        return DeviceInfo(
            manufacturer=manufacturer or "Unknown",
            model=model or "Android Device",
            version=version or "Unknown",
        )

    @property
    def device(self):
        return self._device

    def shell(self, command: str) -> ShellResult:
        dev = self._device
        if not dev:
            raise AdbConnectError("Not connected")
        with self._shell_lock:
            out = dev.shell(command)  # adb-shell returns a decoded string by default
        return ShellResult(stdout=str(out) if out is not None else "")

    def is_alive(self, check: str = "true", timeout_s: float = 1.5) -> bool:
        """Whether the device still answers here and this shell command succeeds. Blocking."""
        dev = self._device
        if not dev or not self._shell_lock.acquire(timeout=timeout_s):
            return False
        try:
            return "ok" in dev.shell(f"{check} && echo ok", transport_timeout_s=timeout_s, read_timeout_s=timeout_s)
        except Exception as e:
            logger.debug(f"{self._host} doesn't answer: {e}")
            return False
        finally:
            self._shell_lock.release()

    def take_screenshot(self) -> bytes:
        """Capture the TV's screen as PNG data. Blocking.

        Opens its own connection, so remote control isn't held up meanwhile.
        """
        client = AdbTcpClient(self._host, port=self._port, timeout_s=15.0)
        client.connect()
        try:
            data = client.device.exec_out("screencap -p", read_timeout_s=15.0, decode=False)
        finally:
            client.disconnect()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError(f"Unexpected screencap output: {data[:100]!r}")
        return data

    def start_activity(self, arguments: str) -> None:
        """Run ``am start`` with these shell-quoted arguments. Blocking.

        Raises:
            RuntimeError: Android refused, e.g. because no app handles the intent.
        """
        output = self.shell(f"am start {arguments} 2>&1").stdout
        # Printed even on failure: "Starting: Intent {...}"; errors are on later lines
        error = re.search(r"^(?:Error|.*Exception).*", output, re.MULTILINE)
        if error:
            raise RuntimeError(error.group(0))

    def open_link(self, url: str) -> None:
        """Open a web address with the TV's default app for it. Blocking."""
        self.start_activity(f"-a android.intent.action.VIEW -d {shlex.quote(url)}")

    def launch_app(self, component: str) -> None:
        """Open an app by its "package/activity". Blocking."""
        self.start_activity(
            "-a android.intent.action.MAIN -c android.intent.category.LEANBACK_LAUNCHER"
            f" -n {shlex.quote(component)}"
        )

    def get_current_app(self) -> str | None:
        """Get the currently focused app's package name.

        Returns:
            Package name of the current foreground app, or None if unavailable.
        """
        result = self.shell("dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity'")
        # Parse: mResumedActivity: ActivityRecord{... com.package.name/... ...}
        match = re.search(r'ActivityRecord\{[^ ]+ [^ ]+ ([^/]+)/', result.stdout)
        if match:
            return match.group(1)
        return None


    def get_power_state(self) -> bool:
        """Check if the device screen is on.

        Returns:
            True if screen is on, False otherwise.
        """
        result = self.shell("dumpsys power | grep 'Display Power'")
        # Look for "Display Power: state=ON" or similar
        return "state=ON" in result.stdout.upper()

    def is_screen_on(self) -> bool | None:
        """Whether the TV is on rather than in standby; None if it doesn't tell."""
        return parse_wakefulness(self.shell("dumpsys power | grep mWakefulness=").stdout)

    def get_volume_level(self) -> tuple[int, int, bool]:
        """Get the current volume level for media stream.

        Returns:
            Tuple of (current_volume, max_volume, is_muted).

        Raises:
            RuntimeError: The device didn't report its volume.
        """
        result = self.shell("dumpsys audio | sed -n '/- STREAM_MUSIC:/,/- STREAM_/p' | head -10")
        if "Max:" not in result.stdout:
            raise RuntimeError(f"Unexpected dumpsys audio output: {result.stdout[:100]!r}")
        
        # Parse output like:
        # - STREAM_MUSIC:
        #    Muted: false
        #    Min: 0
        #    Max: 15
        #    streamVolume:6
        #    Current: 2 (speaker): 8, 400 (hdmi): 6, ...
        #    Devices: hdmi
        current = 0
        max_vol = 15  # Default for most Android TVs
        is_muted = False
        active_device = None
        current_line = ""
        stream_volume = None
        
        for line in result.stdout.split('\n'):
            line = line.strip()
            if line.startswith("Muted:"):
                is_muted = line.split(":")[1].strip().lower() == "true"
            elif line.startswith("Max:"):
                try:
                    max_vol = int(line.split(":")[1].strip())
                except (ValueError, IndexError):
                    pass
            elif line.startswith("streamVolume:"):
                # Fallback value: streamVolume:6
                try:
                    stream_volume = int(line.split(":")[1].strip())
                except (ValueError, IndexError):
                    pass
            elif line.startswith("Current:"):
                current_line = line
            elif line.startswith("Devices:"):
                # Get active device: "Devices: hdmi" or "Devices: speaker"
                try:
                    active_device = line.split(":")[1].strip()
                except (ValueError, IndexError):
                    pass
        
        # Parse current volume based on active device
        if current_line and active_device:
            # Map device names to their IDs in the Current line
            # Common mappings: speaker=2, headset=4, headphone=8, bt_a2dp=80, hdmi=400
            device_patterns = [
                f"({active_device}):",  # e.g., "(hdmi):" or "(speaker):"
            ]
            for pattern in device_patterns:
                if pattern in current_line:
                    try:
                        parts = current_line.split(pattern)
                        if len(parts) > 1:
                            current = int(parts[1].split(",")[0].strip())
                            break
                    except (ValueError, IndexError):
                        pass
        
        # Use streamVolume as fallback if we couldn't parse the current volume
        if current == 0 and stream_volume is not None:
            current = stream_volume
        
        return (current, max_vol, is_muted)

    def get_media_session_info(self) -> MediaInfo | None:
        """Get information about the currently playing media.

        Parses ``dumpsys media_session`` to extract playback state and metadata.
        ``/proc/uptime`` is read in the same call so the reported position can
        be advanced to "now" (the dump gives the position at the last update).

        Returns:
            MediaInfo if media is playing or paused, None if no active session.
        """
        sep = "|||MEDIA_SEP|||"
        result = self.shell(f"dumpsys media_session; echo '{sep}'; cat /proc/uptime")
        dump, _, uptime = result.stdout.partition(sep)
        now_ms: int | None = None
        try:
            now_ms = int(float(uptime.split()[0]) * 1000)
        except (ValueError, IndexError):
            pass
        info = parse_media_session_dump(dump, now_ms=now_ms)
        if info and info.title and info.package_name and not info.artist:
            info = replace(info, artist=self._get_notification_artist(info.package_name, info.title))
        return info

    def _get_notification_artist(self, package: str, title: str) -> str | None:
        """Look up the artist in the app's media notification.

        Chromecast sessions (e.g. from Spotify) only give the title; the artist
        is in the notification. It is read once per track, with a few retries
        because the notification may be updated after the session.
        """
        if (package, title) != self._artist_key:
            self._artist_key, self._artist, self._artist_tries = (package, title), None, 0
        if self._artist is None and self._artist_tries < 5:
            self._artist_tries += 1
            dump = self.shell(
                f"dumpsys notification --package {shlex.quote(package)} --noredact"
                " | grep -E 'NotificationRecord\\(|android\\.(title|text)='"
            ).stdout
            self._artist = parse_notification_text(dump, title)
        return self._artist

    def has_tv_input_support(self) -> bool:
        """Check if the device has hardware TV input support (HDMI, tuner, etc.).
        
        This determines whether the device is a real TV with input switching capability
        versus a streaming box like Mi Box that doesn't have physical inputs.
        
        Returns:
            True if device has hardware TV inputs, False otherwise.
        """
        try:
            result = self.shell("dumpsys tv_input")
            output = result.stdout
            lines = output.split('\n')
            
            # Check for hardware input indicators in the output
            # Real TVs have entries like:
            # - org.droidtv.hdmiService
            # - org.droidtv.tunerservice
            # - mHardwareInputIdMap with INDENTED entries (not just the header)
            # - HW\d+ patterns
            
            # Check for hardware input map entries
            # The header looks like: "mHardwareInputIdMap: deviceId -> inputId"
            # Real entries are INDENTED below and look like: "    1 -> org.droidtv..."
            for i, line in enumerate(lines):
                if "mHardwareInputIdMap:" in line:
                    # Check if there are indented entries after the header
                    for j in range(i + 1, min(i + 10, len(lines))):
                        next_line = lines[j]
                        # Stop if we hit the next section (mHdmiInputIdMap or mInputMap)
                        if next_line.strip().startswith("mHdmi") or next_line.strip().startswith("mInputMap"):
                            break
                        # Check for indented entry with "->" (like "    1 -> org.droidtv...")
                        # These entries start with whitespace (indented) and contain " -> "
                        if next_line.startswith("    ") and " -> " in next_line:
                            return True
                    break
            
            # Check for mHdmiInputIdMap entries with actual device mappings
            for i, line in enumerate(lines):
                if "mHdmiInputIdMap:" in line:
                    for j in range(i + 1, min(i + 10, len(lines))):
                        next_line = lines[j]
                        # Stop if we hit the next section
                        if next_line.strip().startswith("mInputMap") or next_line.strip().startswith("mHardware"):
                            break
                        # Check for indented entry
                        if next_line.startswith("    ") and " -> " in next_line:
                            return True
                    break
            
            # Alternative check: Look for hardware service packages
            # These are specific to TVs with physical inputs
            hardware_services = [
                "org.droidtv.hdmiService",
                "org.droidtv.tunerservice", 
                "org.droidtv.scartService",
                "org.droidtv.componentService",
            ]
            
            for service in hardware_services:
                if service in output:
                    # Found a hardware input service - this is a real TV
                    return True
            
            
            # Check for HW device entries (pattern like /HW9, /HW10)
            # These indicate physical hardware inputs
            if re.search(r'/HW\d+', output):
                return True
            
            return False
            
        except Exception:
            # If we can't check, assume no support
            return False

    def get_device_status(self) -> DeviceStatus:
        """Get comprehensive device status in a single call.

        This combines multiple shell commands for efficiency.
        """
        # Combine commands to reduce RTT
        sep = "|||STATUS_SEP|||"
        cmd = f"""
dumpsys power | grep 'Display Power'; echo '{sep}'
dumpsys audio | sed -n '/- STREAM_MUSIC:/,/- STREAM_/p' | head -10; echo '{sep}'
dumpsys battery; echo '{sep}'
cat /proc/meminfo | head -3; echo '{sep}'
df -h /data | tail -1
"""
        result = self.shell(cmd)
        parts = result.stdout.split(sep)
        
        # Parse power state
        screen_on = "state=ON" in (parts[0] if len(parts) > 0 else "").upper()
        
        # Parse volume (same logic as get_volume_level)
        current_vol, max_vol = 0, 15
        if len(parts) > 1:
            audio_output = parts[1]
            active_device = None
            current_line = ""
            stream_volume = None
            
            for line in audio_output.split('\n'):
                line = line.strip()
                if line.startswith("Max:"):
                    try:
                        max_vol = int(line.split(":")[1].strip())
                    except (ValueError, IndexError):
                        pass
                elif line.startswith("streamVolume:"):
                    try:
                        stream_volume = int(line.split(":")[1].strip())
                    except (ValueError, IndexError):
                        pass
                elif line.startswith("Current:"):
                    current_line = line
                elif line.startswith("Devices:"):
                    try:
                        active_device = line.split(":")[1].strip()
                    except (ValueError, IndexError):
                        pass
            
            # Parse current volume based on active device
            if current_line and active_device:
                pattern = f"({active_device}):"
                if pattern in current_line:
                    try:
                        vol_parts = current_line.split(pattern)
                        if len(vol_parts) > 1:
                            current_vol = int(vol_parts[1].split(",")[0].strip())
                    except (ValueError, IndexError):
                        pass
            
            # Use streamVolume as fallback
            if current_vol == 0 and stream_volume is not None:
                current_vol = stream_volume
        
        # Parse battery (may not be available on TVs)
        battery_level = None
        battery_charging = None
        if len(parts) > 2:
            battery_output = parts[2]
            for line in battery_output.split('\n'):
                line = line.strip()
                if line.startswith("level:"):
                    try:
                        battery_level = int(line.split(":")[1].strip())
                    except (ValueError, IndexError):
                        pass
                elif line.startswith("status:"):
                    # 2 = charging, 5 = full
                    try:
                        status = int(line.split(":")[1].strip())
                        battery_charging = status in (2, 5)
                    except (ValueError, IndexError):
                        pass
        
        # Parse memory
        mem_total_mb, mem_used_mb = 0, 0
        if len(parts) > 3:
            mem_output = parts[3]
            mem_free = 0
            for line in mem_output.split('\n'):
                if "MemTotal:" in line:
                    try:
                        # MemTotal: 1234567 kB
                        mem_total_mb = int(line.split()[1]) // 1024
                    except (ValueError, IndexError):
                        pass
                elif "MemAvailable:" in line or "MemFree:" in line:
                    try:
                        mem_free = int(line.split()[1]) // 1024
                    except (ValueError, IndexError):
                        pass
            mem_used_mb = mem_total_mb - mem_free
        
        # Parse storage
        storage_used_gb, storage_total_gb = 0.0, 0.0
        if len(parts) > 4:
            storage_output = parts[4].strip()
            # Format: /dev/... 32G 12G 20G 38% /data
            storage_parts = storage_output.split()
            if len(storage_parts) >= 4:
                try:
                    total_str = storage_parts[1]
                    used_str = storage_parts[2]
                    # Parse values like "32G", "12G", "500M"
                    storage_total_gb = self._parse_size_to_gb(total_str)
                    storage_used_gb = self._parse_size_to_gb(used_str)
                except (ValueError, IndexError):
                    pass
        
        return DeviceStatus(
            screen_on=screen_on,
            volume_level=current_vol,
            volume_max=max_vol,
            battery_level=battery_level,
            battery_charging=battery_charging,
            memory_used_mb=mem_used_mb,
            memory_total_mb=mem_total_mb,
            storage_used_gb=storage_used_gb,
            storage_total_gb=storage_total_gb,
        )

    def _parse_size_to_gb(self, size_str: str) -> float:
        """Parse size string like '32G', '500M', '1.5T' to GB."""
        size_str = size_str.strip().upper()
        if not size_str:
            return 0.0
        
        multipliers = {'K': 1/1024/1024, 'M': 1/1024, 'G': 1, 'T': 1024}
        unit = size_str[-1]
        if unit in multipliers:
            try:
                return float(size_str[:-1]) * multipliers[unit]
            except ValueError:
                return 0.0
        try:
            return float(size_str)
        except ValueError:
            return 0.0



    def is_paired_silent(self) -> bool:
        """Check if the device is paired without triggering the auth prompt.

        This mimics the handshake process but aborts before sending the Public Key
        if authentication fails, preventing the TV from showing the permission dialog.
        """
        from adb_shell.adb_device import AdbDeviceTcp, AdbMessage, constants  # type: ignore
        from adb_shell.auth.sign_pythonrsa import PythonRSASigner  # type: ignore

        # Attempt to import internal _AdbTransactionInfo (adb-shell < 0.2.0 compatibility?)
        # Current flatpak has 0.4.4 so it should be there or handled.
        try:
            from adb_shell.adb_device import _AdbTransactionInfo  # type: ignore
        except ImportError:
            class _AdbTransactionInfo:  # type: ignore
                def __init__(self, *args):
                    self.transport_timeout_s = 5.0
                    self.read_timeout_s = 5.0

        keys = ensure_adb_keys_exist()
        pub = keys.public_key.read_text(encoding="utf-8")
        priv = keys.private_key.read_text(encoding="utf-8")
        signer = PythonRSASigner(pub, priv)
        rsa_keys = [signer]

        # Use short timeout for check
        timeout = 2.0

        try:
            try:
                device = AdbDeviceTcp(self._host, self._port, default_transport_timeout_s=timeout)
            except TypeError:
                device = AdbDeviceTcp(self._host, self._port, default_timeout_s=timeout)
            _fail_on_closed_connection(device)

            # Access internals
            manager = device._io_manager
            transport = manager._transport
            banner = device._banner
            if not banner:
                banner = socket.gethostname().encode()

            # Create transaction info
            adb_info = None
            try:
                adb_info = _AdbTransactionInfo(None, None, timeout, timeout, None)
            except TypeError:
                # Some versions might have different signature for _AdbTransactionInfo
                pass
            
            # If constructor failed, use a mock object with required attributes
            if adb_info is None:
                class MockInfo:
                    def __init__(self, t):
                        self.transport_timeout_s = t
                        self.read_timeout_s = t
                adb_info = MockInfo(timeout)


            # 1. Connect transport
            transport.connect(adb_info.transport_timeout_s)

            # 2. Send CNXN
            msg = AdbMessage(constants.CNXN, constants.VERSION, constants.MAX_ADB_DATA, b'host::%s\0' % banner)
            manager._send(msg, adb_info)

            # 3. Read response
            cmd, arg0, maxdata, banner2 = manager._read_expected_packet_from_device([constants.AUTH, constants.CNXN], adb_info)

            if cmd == constants.CNXN:
                return True

            if cmd != constants.AUTH:
                return False

            # 4. Device needs auth. Try signing.
            for rsa_key in rsa_keys:
                if arg0 != constants.AUTH_TOKEN:
                    return False
                
                signed_token = rsa_key.Sign(banner2)
                msg = AdbMessage(constants.AUTH, constants.AUTH_SIGNATURE, 0, signed_token)
                manager._send(msg, adb_info)

                try:
                    cmd, arg0, maxdata, banner2 = manager._read_expected_packet_from_device([constants.CNXN, constants.AUTH], adb_info)
                except Exception:
                    return False

                if cmd == constants.CNXN:
                    return True
                
                # If AUTH again, signature rejected. Stop here.
                if cmd == constants.AUTH:
                    return False
            
            return False

        except Exception:
            # Connection failed, timeout, or other error -> assume not paired / not available
            return False
        finally:
            try:
                if 'transport' in locals():
                    transport.close()
            except Exception:
                pass



