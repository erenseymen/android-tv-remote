"""
PIN pairing flow for the Android TV Remote protocol.

Asks the TV to show a code, prompts the user for it and completes pairing.
Used for both the main device and the TV that the Input button controls.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..core.i18n import _  # noqa: E402
from ..core.atv_remote import (  # noqa: E402
    AtvInvalidPinError,
    AtvPairingSession,
    AtvPairingUnsupportedError,
    AtvRemoteError,
)

logger = logging.getLogger(__name__)

_HEX = "0123456789ABCDEF"


def remote_client_name() -> str:
    """Name shown on the TV's list of paired remotes."""
    import socket
    host = socket.gethostname() or ""
    return f"TV Remote ({host})" if host else "TV Remote"


class PinPairingFlow:
    """Runs one pairing attempt (with retries on a wrong code).

    on_finished(success, error_message) is called once on the main thread:
    (True, None) when paired, (False, None) when cancelled, (False, msg) on failure.
    """

    def __init__(
        self,
        parent: Gtk.Widget,
        host: str,
        *,
        on_finished: Callable[[bool, str | None], None],
        on_status: Callable[[str | None], None] | None = None,
        device_name: str | None = None,
    ) -> None:
        self._parent = parent
        self._host = host
        self._on_finished = on_finished
        self._on_status = on_status or (lambda _text: None)
        self._device_name = device_name
        self._session: AtvPairingSession | None = None
        self._done = False

    @property
    def host(self) -> str:
        return self._host

    def start(self, *, retry_message: str | None = None) -> None:
        if self._done:
            return
        if self._session:
            self._session.close()
        session = AtvPairingSession(self._host, client_name=remote_client_name())
        self._session = session
        self._on_status(_("Pairing…"))

        def worker() -> None:
            try:
                session.start()
            except AtvPairingUnsupportedError as e:
                logger.warning(f"Pairing with {self._host} not supported: {e}")
                GLib.idle_add(
                    self._finish, session, False,
                    _("This TV doesn't support PIN pairing. Update \"Android TV Remote Service\" "
                      "from the Play Store on the TV, or use ADB."),
                )
                return
            except AtvRemoteError as e:
                logger.warning(f"Pairing with {self._host} failed to start: {e}")
                GLib.idle_add(self._finish, session, False, _("Could not start pairing with the TV"))
                return
            GLib.idle_add(self._show_dialog, session, retry_message)

        threading.Thread(target=worker, name="atv-pairing", daemon=True).start()

    def cancel(self) -> None:
        if self._session:
            self._finish(self._session, False, None)

    def _show_dialog(self, session: AtvPairingSession, retry_message: str | None) -> bool:
        if session is not self._session or self._done:
            return False

        if self._device_name:
            body = _("Enter the 6-character code shown on {device}.").format(device=self._device_name)
        else:
            body = _("Enter the 6-character code shown on the TV.")
        if retry_message:
            body = f"{retry_message}\n{body}"
        dialog = Adw.AlertDialog(heading=_("Pair with TV"), body=body)
        entry = Gtk.Entry(
            max_length=6,
            width_chars=8,
            halign=Gtk.Align.CENTER,
            placeholder_text="A1B2C3",
            input_purpose=Gtk.InputPurpose.FREE_FORM,
            input_hints=Gtk.InputHints.UPPERCASE_CHARS | Gtk.InputHints.NO_SPELLCHECK,
        )
        entry.add_css_class("title-2")
        entry.set_alignment(0.5)
        entry.set_activates_default(True)  # Enter triggers the default "pair" response

        def normalized_pin() -> str:
            return entry.get_text().strip().upper()

        def to_upper() -> bool:
            position = entry.get_position()
            entry.set_text(entry.get_text().upper())
            entry.set_position(position)
            return False

        def on_changed(_entry: Gtk.Entry) -> None:
            if entry.get_text() != entry.get_text().upper():
                # Deferred: the entry can't be changed while it handles the input
                GLib.idle_add(to_upper)
            pin = normalized_pin()
            dialog.set_response_enabled("pair", len(pin) == 6 and all(c in _HEX for c in pin))

        entry.connect("changed", on_changed)
        dialog.set_extra_child(entry)

        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("pair", _("Pair"))
        dialog.set_response_appearance("pair", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_response_enabled("pair", False)
        dialog.set_default_response("pair")
        dialog.set_close_response("cancel")

        def on_response(_dialog: Adw.AlertDialog, response: str) -> None:
            if response != "pair":
                self._finish(session, False, None)
                return
            pin = normalized_pin()
            self._on_status(_("Pairing…"))

            def worker() -> None:
                try:
                    session.finish(pin)
                except AtvInvalidPinError:
                    GLib.idle_add(self._on_wrong_pin, session)
                    return
                except AtvRemoteError as e:
                    logger.warning(f"Pairing failed: {e}")
                    GLib.idle_add(self._finish, session, False, _("Pairing failed"))
                    return
                GLib.idle_add(self._finish, session, True, None)

            threading.Thread(target=worker, name="atv-pairing-finish", daemon=True).start()

        dialog.connect("response", on_response)
        dialog.present(self._parent)
        entry.grab_focus()
        return False

    def _on_wrong_pin(self, session: AtvPairingSession) -> bool:
        if session is self._session and not self._done:
            session.close()
            self.start(retry_message=_("Wrong code. The TV is showing a new one."))
        return False

    def _finish(self, session: AtvPairingSession, success: bool, message: str | None) -> bool:
        session.close()
        if session is not self._session or self._done:
            return False
        self._done = True
        self._session = None
        self._on_status(None)
        self._on_finished(success, message)
        return False
