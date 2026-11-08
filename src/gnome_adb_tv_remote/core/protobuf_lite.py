"""
Minimal protocol buffers wire-format encoder/decoder.

The Android TV Remote protocol only uses varints, strings, bytes and nested
messages, so a full protobuf runtime (and generated code) isn't needed.
"""

from __future__ import annotations

from collections import defaultdict

_WT_VARINT = 0
_WT_I64 = 1
_WT_LEN = 2
_WT_I32 = 5


def encode_varint(value: int) -> bytes:
    if value < 0:
        value &= (1 << 64) - 1  # two's complement, as protobuf does for int32/int64
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def decode_varint(data: bytes, pos: int = 0) -> tuple[int, int]:
    """Return (value, next_pos). Raises IndexError if data is truncated."""
    result = 0
    shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            raise ValueError("Varint too long")


def field(number: int, value: int | bool | str | bytes) -> bytes:
    """Encode one field. ints/bools become varints; str/bytes become length-delimited."""
    if isinstance(value, (bool, int)):
        return encode_varint(number << 3 | _WT_VARINT) + encode_varint(int(value))
    if isinstance(value, str):
        value = value.encode("utf-8")
    return encode_varint(number << 3 | _WT_LEN) + encode_varint(len(value)) + value


def message(*fields: bytes) -> bytes:
    return b"".join(fields)


class Message:
    """Decoded message: field number -> list of raw values (int or bytes)."""

    def __init__(self, data: bytes) -> None:
        self._fields: dict[int, list[int | bytes]] = defaultdict(list)
        pos = 0
        while pos < len(data):
            key, pos = decode_varint(data, pos)
            number, wire_type = key >> 3, key & 7
            if wire_type == _WT_VARINT:
                value, pos = decode_varint(data, pos)
            elif wire_type == _WT_LEN:
                length, pos = decode_varint(data, pos)
                value = data[pos:pos + length]
                pos += length
            elif wire_type == _WT_I64:
                value = int.from_bytes(data[pos:pos + 8], "little")
                pos += 8
            elif wire_type == _WT_I32:
                value = int.from_bytes(data[pos:pos + 4], "little")
                pos += 4
            else:
                raise ValueError(f"Unsupported wire type {wire_type}")
            self._fields[number].append(value)

    def has(self, number: int) -> bool:
        return number in self._fields

    def int(self, number: int, default: int = 0) -> int:
        values = self._fields.get(number)
        return values[-1] if values and isinstance(values[-1], int) else default

    def str(self, number: int, default: str = "") -> str:
        values = self._fields.get(number)
        if values and isinstance(values[-1], bytes):
            return values[-1].decode("utf-8", errors="replace")
        return default

    def msg(self, number: int) -> "Message":
        values = self._fields.get(number)
        return Message(values[-1] if values and isinstance(values[-1], bytes) else b"")

    def msgs(self, number: int) -> list["Message"]:
        return [Message(v) for v in self._fields.get(number, []) if isinstance(v, bytes)]

    def numbers(self) -> list[int]:
        return list(self._fields)


def frame(payload: bytes) -> bytes:
    """Prefix a message with its varint length (as used on the wire)."""
    return encode_varint(len(payload)) + payload


def split_frames(buffer: bytearray) -> list[bytes]:
    """Remove and return all complete length-prefixed messages from buffer."""
    out = []
    while buffer:
        try:
            length, pos = decode_varint(buffer, 0)
        except IndexError:
            break
        if len(buffer) < pos + length:
            break
        out.append(bytes(buffer[pos:pos + length]))
        del buffer[:pos + length]
    return out
