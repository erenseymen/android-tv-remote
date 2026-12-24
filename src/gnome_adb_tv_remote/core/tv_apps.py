"""
Lists the apps installed on the TV. Needs an ADB connection.
"""

from __future__ import annotations

import logging
import re
import threading
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from .adb_client import AdbTcpClient
from .scrcpy_controller import ScrcpyServerController

logger = logging.getLogger(__name__)

# Not named like the input server's file, which a new input connection kills
_LISTER_PATH = "/data/local/tmp/tv-remote-app-list"
# The listings of one TV share that file, so only one may run at a time
_lister_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)


@dataclass(frozen=True)
class TvApp:
    name: str
    component: str  # "package/activity"

    @property
    def package(self) -> str:
        return self.component.partition("/")[0]


def parse_components(output: str) -> list[str]:
    """Parse ``cmd package query-activities --components``: one activity per package."""
    components: dict[str, str] = {}
    for line in output.splitlines():
        match = re.fullmatch(r"([\w.]+)/[\w.$]+", line.strip())
        if match:
            components.setdefault(match.group(1), match.group(0))
    return list(components.values())


def parse_app_names(output: str) -> dict[str, str]:
    """Parse scrcpy-server's app list into {package: name}.

    Lines look like " * YouTube      com.google.android.youtube.tv"; after a long
    name the package is on a line of its own.
    """
    names: dict[str, str] = {}
    lines = output.splitlines()
    for line, following in zip(lines, lines[1:] + [""]):
        match = re.match(r" [*-] (.+)", line)
        if not match:
            continue
        if re.fullmatch(r"\s{10,}[\w.]+\s*", following):
            names[following.strip()] = match.group(1).strip()
        else:
            name, _, package = match.group(1).strip().rpartition(" ")
            if name:
                names[package] = name.strip()
    return names


def make_app_list(components: list[str], names: dict[str, str], known: Iterable[TvApp] = ()) -> list[TvApp]:
    """The apps sorted by name.

    An app missing in names keeps its name from the known apps, or else gets its package's name.
    """
    names = {app.package: app.name for app in known} | names
    apps = [TvApp(names.get(c.partition("/")[0]) or c.partition("/")[0], c) for c in components]
    return sorted(apps, key=lambda app: (app.name.casefold(), app.component))


def list_apps(adb: AdbTcpClient, known: Iterable[TvApp] = ()) -> list[TvApp]:
    """The apps on the TV's home screen, sorted by name. Blocking.

    Opens its own connection, so remote control isn't held up meanwhile. The known
    apps from an earlier call provide the names if the TV doesn't tell them this time.
    """
    client = AdbTcpClient(adb.host, timeout_s=15.0)
    client.connect()
    try:
        components = parse_components(client.shell(
            "cmd package query-activities --brief --components"
            " -a android.intent.action.MAIN -c android.intent.category.LEANBACK_LAUNCHER"
        ).stdout)
        if not components:
            raise RuntimeError("The TV listed no apps")
        try:
            with _lister_locks[adb.host]:
                names = _app_names(client)
        except Exception as e:
            logger.warning(f"Could not get the names of the apps: {e}")
            names = {}
    finally:
        client.disconnect()
    return make_app_list(components, names, known)


def _app_names(client: AdbTcpClient) -> dict[str, str]:
    """Get the app names from scrcpy-server; Android's shell commands don't tell them."""
    server = ScrcpyServerController.find_local_server()
    if not server:
        return {}
    client.device.push(str(server), _LISTER_PATH)

    def run() -> str:
        # Loading the apps takes a few seconds, more on slow TVs
        return client.device.shell(
            f"CLASSPATH={_LISTER_PATH} app_process / com.genymobile.scrcpy.Server"
            f" {ScrcpyServerController.SCRCPY_VERSION} list_apps=true cleanup=false",
            read_timeout_s=40.0,
        )

    try:
        output = run()
        if ScrcpyServerController.learn_version(output):
            output = run()
    finally:
        client.device.shell(f"rm -f {_LISTER_PATH}")
    return parse_app_names(output)
