"""
Wake-on-LAN: turns on a TV that supports it, by its MAC address.
"""

from __future__ import annotations

import ipaddress
import socket

from .network_info import get_ipv4_interface_networks


def parse_arp_table(table: str, ip: str) -> str | None:
    """Find the MAC address of a host in the contents of /proc/net/arp."""
    for line in table.splitlines()[1:]:
        # IP address, HW type, flags (0x0: incomplete), HW address, mask, device
        columns = line.split()
        if len(columns) >= 4 and columns[0] == ip and columns[2] != "0x0":
            return columns[3].lower()
    return None


def find_mac(ip: str) -> str | None:
    """The MAC address of a host this computer has just talked to, if on the same network."""
    try:
        with open("/proc/net/arp", encoding="ascii") as f:
            return parse_arp_table(f.read(), ip)
    except (OSError, ValueError):
        return None


def magic_packet(mac: str) -> bytes:
    address = bytes.fromhex(mac.replace(":", ""))
    if len(address) != 6:
        raise ValueError(f"Not a MAC address: {mac}")
    return b"\xff" * 6 + address * 16


def wake(mac: str, ip: str) -> None:
    """Send the wake-up packet to all hosts of the TV's network. Raises OSError if it can't."""
    packet = magic_packet(mac)
    broadcasts = {"255.255.255.255"}
    for interface in get_ipv4_interface_networks(limit_to_slash24_if_broader=False):
        if ipaddress.ip_address(ip) in interface.network:
            broadcasts.add(str(interface.network.broadcast_address))
    errors = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for address in broadcasts:
            try:
                sock.sendto(packet, (address, 9))
            except OSError as e:
                errors.append(e)
    if len(errors) == len(broadcasts):
        raise errors[0]
