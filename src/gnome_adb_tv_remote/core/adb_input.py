"""
Fallback input for TVs on which scrcpy-server doesn't run.

Sends keys and text with Android's "input" shell command, which takes up to a
second per call.
"""

from __future__ import annotations

import logging
import queue
import shlex
import threading
from typing import Callable, Optional

from .adb_client import AdbTcpClient
from .scrcpy_controller import AKEYCODE_MAP

logger = logging.getLogger(__name__)


def text_command(text: str) -> str | None:
    """The shell command that types this text, or None if it can't type any of it."""
    # The command fails as a whole if a single character isn't on a US keyboard
    typeable = "".join(c for c in text if c.isascii() and c.isprintable())
    if not typeable:
        return None
    return f"input text {shlex.quote(typeable.replace(' ', '%s'))}"


class AdbShellInput:
    """Offers the same input methods as ScrcpyServerController, except the mouse.

    Takes over the given ADB connection. It must not be used for anything else:
    keys would have to wait for the other commands.
    """

    has_mouse = False

    def __init__(self, adb: AdbTcpClient) -> None:
        self._adb = adb
        self._connected = True
        self._on_disconnect: Optional[Callable[[], None]] = None
        # Keycodes, and shell commands for anything else; None stops the thread
        self._queue: queue.Queue[int | str | None] = queue.Queue()
        threading.Thread(target=self._send_loop, name="adb-input", daemon=True).start()

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def busy(self) -> bool:
        """True while input is still waiting to be handled by the TV."""
        return self._queue.unfinished_tasks > 0

    def set_disconnect_handler(self, handler: Optional[Callable[[], None]]) -> None:
        """Called (from the sender thread) when the connection drops unexpectedly."""
        self._on_disconnect = handler

    def is_alive(self) -> bool:
        """Whether the TV still answers. Blocking."""
        return self._connected and self._adb.is_alive()

    def disconnect(self) -> None:
        self._connected = False
        self._queue.put(None)
        self._adb.disconnect()

    def send_keycode(self, keycode_name: str) -> None:
        keycode = AKEYCODE_MAP.get(keycode_name)
        if keycode is None:
            logger.warning(f"Unknown keycode: {keycode_name}")
            return
        self._put(keycode)

    def send_long_press(self, keycode_name: str, duration_ms: int = 600) -> None:
        """Hold a key; the command has a fixed duration."""
        keycode = AKEYCODE_MAP.get(keycode_name)
        if keycode is not None:
            self._put(f"input keyevent --longpress {keycode}")

    def send_text(self, text: str) -> None:
        command = text_command(text)
        if command:
            self._put(command)

    def expand_notification_panel(self) -> None:
        self._put("cmd statusbar expand-notifications")

    def _put(self, item: int | str) -> None:
        if self._connected:
            self._queue.put(item)

    def _send_loop(self) -> None:
        pending: int | str | None = None
        while True:
            item = pending if pending is not None else self._queue.get()
            pending = None
            if item is None:
                return
            taken = 1
            if isinstance(item, int):
                # Send all waiting keys with one command, as each command is slow
                keys = [item]
                while not self._queue.empty():
                    following = self._queue.get()
                    if not isinstance(following, int):
                        if following is None:
                            return
                        pending = following
                        break
                    keys.append(following)
                taken = len(keys)
                item = "input keyevent " + " ".join(map(str, keys))
            try:
                self._adb.shell(item)
            except Exception as e:
                if not self._connected:
                    return  # disconnected on purpose meanwhile
                logger.error(f"Failed to send input: {e}")
                self._connected = False
                if self._on_disconnect:
                    self._on_disconnect()
                return
            finally:
                for _ in range(taken):
                    self._queue.task_done()
