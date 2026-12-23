"""
Lists the apps installed on the TV. Needs an ADB connection.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .adb_client import AdbTcpClient
from .scrcpy_controller import ScrcpyServerController

logger = logging.getLogger(__name__)

# Not named like the input server's file, which a new input connection kills
_LISTER_PATH = "/data/local/tmp/tv-remote-app-list"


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


def list_apps(adb: AdbTcpClient) -> list[TvApp]:
    """The apps on the TV's home screen, sorted by name. Blocking.

    Opens its own connection, so remote control isn't held up meanwhile.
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
            names = _app_names(client)
        except Exception as e:
            logger.warning(f"Could not get the names of the apps: {e}")
            names = {}
    finally:
        client.disconnect()
    apps = [TvApp(names.get(c.partition("/")[0]) or c.partition("/")[0], c) for c in components]
    return sorted(apps, key=lambda app: app.name.casefold())


def _app_names(client: AdbTcpClient) -> dict[str, str]:
    """Get the app names from scrcpy-server; Android's shell commands don't tell them."""
    server = ScrcpyServerController.find_local_server()
    if not server:
        return {}
    client.device.push(str(server), _LISTER_PATH)
    # Loading the apps takes a few seconds, more on slow TVs
    return parse_app_names(client.device.shell(
        f"CLASSPATH={_LISTER_PATH} app_process / com.genymobile.scrcpy.Server"
        f" {ScrcpyServerController.SCRCPY_VERSION} list_apps=true cleanup=false; rm -f {_LISTER_PATH}",
        read_timeout_s=40.0,
    ))
