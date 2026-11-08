"""
TLS client identity for the Android TV Remote protocol (v2).

Google's Android TV Remote service (ports 6466/6467) authenticates clients by
their TLS client certificate. This module creates a self-signed RSA certificate
once and stores it in the app's config directory.

Like keystore.py, it avoids the `cryptography` package: certificates are built
with a minimal DER encoder and signed with the pure-Python `rsa` package.
"""

from __future__ import annotations

import base64
import datetime
import os
import threading
import secrets
from dataclasses import dataclass
from pathlib import Path

import rsa

from .keystore import _config_dir

# OIDs
_OID_RSA_ENCRYPTION = "1.2.840.113549.1.1.1"
_OID_SHA256_WITH_RSA = "1.2.840.113549.1.1.11"
_OID_COMMON_NAME = "2.5.4.3"


@dataclass(frozen=True)
class TlsIdentityPaths:
    cert: Path
    key: Path


# ─────────────────────────────────────────────────────────────────────────────
# Minimal DER encoding
# ─────────────────────────────────────────────────────────────────────────────

def _der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    body = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _der_len(len(content)) + content


def _seq(*items: bytes) -> bytes:
    return _tlv(0x30, b"".join(items))


def _set(*items: bytes) -> bytes:
    return _tlv(0x31, b"".join(items))


def _int(value: int) -> bytes:
    length = max(1, (value.bit_length() + 8) // 8)  # room for the sign bit
    return _tlv(0x02, value.to_bytes(length, "big", signed=True))


def _oid(dotted: str) -> bytes:
    parts = [int(p) for p in dotted.split(".")]
    body = bytearray([parts[0] * 40 + parts[1]])
    for part in parts[2:]:
        chunk = [part & 0x7F]
        part >>= 7
        while part:
            chunk.append(0x80 | (part & 0x7F))
            part >>= 7
        body.extend(reversed(chunk))
    return _tlv(0x06, bytes(body))


def _null() -> bytes:
    return b"\x05\x00"


def _bit_string(data: bytes) -> bytes:
    return _tlv(0x03, b"\x00" + data)


def _utf8(text: str) -> bytes:
    return _tlv(0x0C, text.encode("utf-8"))


def _time(dt: datetime.datetime) -> bytes:
    # UTCTime for years < 2050, GeneralizedTime otherwise (RFC 5280).
    if dt.year < 2050:
        return _tlv(0x17, dt.strftime("%y%m%d%H%M%SZ").encode())
    return _tlv(0x18, dt.strftime("%Y%m%d%H%M%SZ").encode())


def _name(common_name: str) -> bytes:
    return _seq(_set(_seq(_oid(_OID_COMMON_NAME), _utf8(common_name))))


def _build_self_signed_cert(pub: rsa.PublicKey, priv: rsa.PrivateKey, common_name: str) -> bytes:
    """Build a DER-encoded, self-signed X.509 v3 certificate."""
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    not_before = now - datetime.timedelta(days=1)
    not_after = now + datetime.timedelta(days=365 * 30)

    sig_alg = _seq(_oid(_OID_SHA256_WITH_RSA), _null())
    spki = _seq(
        _seq(_oid(_OID_RSA_ENCRYPTION), _null()),
        _bit_string(_seq(_int(pub.n), _int(pub.e))),
    )
    tbs = _seq(
        _tlv(0xA0, _int(2)),  # [0] EXPLICIT version v3
        _int(secrets.randbits(63) | 1),
        sig_alg,
        _name(common_name),
        _seq(_time(not_before), _time(not_after)),
        _name(common_name),
        spki,
    )
    signature = rsa.sign(tbs, priv, "SHA-256")
    return _seq(tbs, sig_alg, _bit_string(signature))


def _pem(label: str, der: bytes) -> bytes:
    b64 = base64.encodebytes(der).replace(b"\n", b"")
    lines = [b64[i:i + 64] for i in range(0, len(b64), 64)]
    return (
        f"-----BEGIN {label}-----\n".encode()
        + b"\n".join(lines)
        + f"\n-----END {label}-----\n".encode()
    )


# ─────────────────────────────────────────────────────────────────────────────
# Minimal DER decoding (only what is needed to read an RSA public key)
# ─────────────────────────────────────────────────────────────────────────────

def _read_tlv(data: bytes, pos: int) -> tuple[int, bytes, int]:
    """Return (tag, content, next_pos) for the TLV at pos."""
    tag = data[pos]
    length = data[pos + 1]
    pos += 2
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    return tag, data[pos:pos + length], pos + length


def _children(content: bytes) -> list[tuple[int, bytes]]:
    items = []
    pos = 0
    while pos < len(content):
        tag, value, pos = _read_tlv(content, pos)
        items.append((tag, value))
    return items


def rsa_public_numbers_from_cert(cert_der: bytes) -> tuple[int, int]:
    """Extract (modulus, exponent) from a DER-encoded X.509 certificate."""
    _, cert, _ = _read_tlv(cert_der, 0)
    _, tbs, _ = _read_tlv(cert, 0)
    fields = _children(tbs)
    if fields and fields[0][0] == 0xA0:  # optional explicit version
        fields = fields[1:]
    # serial, signature, issuer, validity, subject, subjectPublicKeyInfo
    spki_tag, spki = fields[5]
    if spki_tag != 0x30:
        raise ValueError("Unexpected certificate structure")
    _alg, (bit_tag, bits) = _children(spki)[:2]
    if bit_tag != 0x03:
        raise ValueError("Missing public key")
    _, rsa_key, _ = _read_tlv(bits[1:], 0)  # skip "unused bits" byte
    (_, n_bytes), (_, e_bytes) = _children(rsa_key)[:2]
    return int.from_bytes(n_bytes, "big"), int.from_bytes(e_bytes, "big")


def subject_attributes_from_cert(cert_der: bytes) -> dict[str, str]:
    """Return the certificate subject as {dotted OID: value}."""
    _, cert, _ = _read_tlv(cert_der, 0)
    _, tbs, _ = _read_tlv(cert, 0)
    fields = _children(tbs)
    if fields and fields[0][0] == 0xA0:
        fields = fields[1:]
    _, subject = fields[4]
    out: dict[str, str] = {}
    for _set_tag, rdn in _children(subject):
        for _seq_tag, attr in _children(rdn):
            (_, oid_bytes), (_, value) = _children(attr)[:2]
            out[_decode_oid(oid_bytes)] = value.decode("utf-8", errors="replace")
    return out


def _decode_oid(data: bytes) -> str:
    parts = [data[0] // 40, data[0] % 40]
    value = 0
    for byte in data[1:]:
        value = value << 7 | (byte & 0x7F)
        if not byte & 0x80:
            parts.append(value)
            value = 0
    return ".".join(str(p) for p in parts)


def rsa_public_numbers_from_pem(cert_pem: bytes) -> tuple[int, int]:
    body = b"".join(
        line for line in cert_pem.splitlines() if line and not line.startswith(b"-----")
    )
    return rsa_public_numbers_from_cert(base64.b64decode(body))


# ─────────────────────────────────────────────────────────────────────────────
# Storage
# ─────────────────────────────────────────────────────────────────────────────

def get_tls_identity_paths(app_dir_name: str = "android-tv-remote") -> TlsIdentityPaths:
    base = _config_dir(app_dir_name) / "remote"
    return TlsIdentityPaths(cert=base / "client-cert.pem", key=base / "client-key.pem")


def ensure_tls_identity(app_dir_name: str = "android-tv-remote") -> TlsIdentityPaths:
    """Create the client certificate and key if they don't exist yet.

    Key generation takes a few seconds in pure Python; call from a worker thread.
    """
    paths = get_tls_identity_paths(app_dir_name)
    with _identity_lock:  # several workers may ask at once; generate only one key
        if not (paths.cert.exists() and paths.key.exists()):
            _create_identity(paths)
    return paths


_identity_lock = threading.Lock()


def _create_identity(paths: TlsIdentityPaths) -> None:
    paths.cert.parent.mkdir(parents=True, exist_ok=True)
    pub, priv = rsa.newkeys(2048)
    cert_der = _build_self_signed_cert(pub, priv, "TV Remote")

    tmp_key = paths.key.with_suffix(".tmp")
    with open(tmp_key, "wb") as f:
        f.write(priv.save_pkcs1(format="PEM"))
    try:
        os.chmod(tmp_key, 0o600)
    except OSError:
        pass
    os.replace(tmp_key, paths.key)
    paths.cert.write_bytes(_pem("CERTIFICATE", cert_der))
