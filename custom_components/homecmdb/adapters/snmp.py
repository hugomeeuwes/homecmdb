"""A small read-only SNMP client (v2c and v3) without extra dependencies.

Only what HomeCMDB needs: GET and a GETBULK walk over UDP. SNMP v3 uses the
User-based Security Model (RFC 3414) with HMAC authentication (MD5, SHA-1
and SHA-2, RFC 7860) and AES-128 privacy (RFC 3826). The engine ID, boots
and time of the agent are discovered first, as the RFCs describe.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import random
import time
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Self

from .base import AdapterAuthError, AdapterError

TIMEOUT = 3.0
RETRIES = 2
MAX_REPETITIONS = 25
MAX_ROWS = 20000

# --- BER encoding -----------------------------------------------------------

_INTEGER, _OCTETS, _NULL, _OID, _SEQ = 0x02, 0x04, 0x05, 0x06, 0x30
GET, RESPONSE, GETBULK, REPORT = 0xA0, 0xA2, 0xA5, 0xA8
END_TAGS = {0x80, 0x81, 0x82}  # noSuchObject, noSuchInstance, endOfMibView
_UNSIGNED = {0x41, 0x42, 0x43, 0x46}  # Counter32, Gauge32, TimeTicks, Counter64


def _length(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def tlv(tag: int, value: bytes) -> bytes:
    """One BER type-length-value."""
    return bytes([tag]) + _length(len(value)) + value


def ber_int(value: int) -> bytes:
    """A BER INTEGER."""
    raw = value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big", signed=True)
    return tlv(_INTEGER, raw)


def ber_octets(value: bytes) -> bytes:
    """A BER OCTET STRING."""
    return tlv(_OCTETS, value)


def ber_oid(oid: str) -> bytes:
    """A BER OBJECT IDENTIFIER from dotted text."""
    parts = [int(p) for p in oid.split(".")]
    body = bytearray([40 * parts[0] + parts[1]])
    for part in parts[2:]:
        chunk = [part & 0x7F]
        part >>= 7
        while part:
            chunk.insert(0, 0x80 | (part & 0x7F))
            part >>= 7
        body += bytes(chunk)
    return tlv(_OID, bytes(body))


def ber_seq(*items: bytes) -> bytes:
    """A BER SEQUENCE of already encoded items."""
    return tlv(_SEQ, b"".join(items))


def encode_pdu(pdu: int, request_id: int, oids: list[str], bulk: int = 0) -> bytes:
    """A GET (``bulk`` = 0) or GETBULK (``bulk`` = max repetitions) PDU."""
    binds = b"".join(ber_seq(ber_oid(o), tlv(_NULL, b"")) for o in oids)
    return tlv(pdu, ber_int(request_id) + ber_int(0) + ber_int(bulk) + tlv(_SEQ, binds))


def read_tlv(data: bytes, pos: int) -> tuple[int, bytes, int]:
    """(tag, value, next position) of the TLV at ``pos``."""
    tag = data[pos]
    length = data[pos + 1]
    pos += 2
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(data[pos : pos + count], "big")
        pos += count
    end = pos + length
    if end > len(data):
        raise ValueError("truncated")
    return tag, data[pos:end], end


def items(data: bytes) -> Iterator[tuple[int, bytes]]:
    """The TLVs inside a constructed value."""
    pos = 0
    while pos < len(data):
        tag, value, pos = read_tlv(data, pos)
        yield tag, value


def _decode_oid(raw: bytes) -> str:
    parts = [raw[0] // 40, raw[0] % 40] if raw else []
    value = 0
    for byte in raw[1:]:
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            parts.append(value)
            value = 0
    return ".".join(str(p) for p in parts)


def _decode_value(tag: int, raw: bytes) -> Any:
    if tag == _INTEGER:
        return int.from_bytes(raw, "big", signed=True)
    if tag in _UNSIGNED:
        return int.from_bytes(raw, "big")
    if tag == _OID:
        return _decode_oid(raw)
    if tag in END_TAGS or tag == _NULL:
        return None
    return raw  # octet string, IP address, opaque


def _int(raw: bytes) -> int:
    return int.from_bytes(raw, "big", signed=True)


@dataclass(slots=True)
class Reply:
    """A decoded response or report."""

    request_id: int
    error: int
    binds: list[tuple[str, int, Any]]
    report: bool = False
    # v3: what the agent said about itself.
    engine_id: bytes = b""
    boots: int = 0
    engine_time: int = 0


def decode_pdu(raw_pdu: bytes) -> tuple[int, int, int, list[tuple[str, int, Any]]]:
    """(tag, request id, error status, binds) of one encoded PDU."""
    tag, body, _ = read_tlv(raw_pdu, 0)
    if tag not in (RESPONSE, REPORT):
        raise ValueError("not a response")
    fields = list(items(body))
    binds = []
    for _, bind in items(fields[3][1]):
        (_, oid_raw), (vtag, raw) = list(items(bind))[:2]
        binds.append((_decode_oid(oid_raw), vtag, _decode_value(vtag, raw)))
    return tag, _int(fields[0][1]), _int(fields[1][1]), binds


# --- SNMP v2c ---------------------------------------------------------------


class V2cCodec:
    """Community-based messages."""

    version = "2c"

    def __init__(self, community: str) -> None:
        """Remember the (read-only) community."""
        self.community = community

    def encode(self, request_id: int, pdu: int, oids: list[str], bulk: int) -> bytes:
        """The message for one request."""
        return ber_seq(
            ber_int(1),
            ber_octets(self.community.encode()),
            encode_pdu(pdu, request_id, oids, bulk),
        )

    def decode(self, data: bytes) -> Reply:
        """The reply in one datagram."""
        _, message, _ = read_tlv(data, 0)
        parts = list(items(message))
        if len(parts) < 3 or _int(parts[0][1]) != 1:
            raise ValueError("not an SNMP v2c message")
        tag, request_id, error, binds = decode_pdu(tlv(*parts[2]))
        return Reply(request_id, error, binds, report=tag == REPORT)


# --- SNMP v3 (USM) ----------------------------------------------------------

#: Authentication protocols: hash and length of the authentication code.
AUTH_PROTOCOLS: dict[str, tuple[str, int]] = {
    "md5": ("md5", 12),
    "sha": ("sha1", 12),
    "sha224": ("sha224", 16),
    "sha256": ("sha256", 24),
    "sha384": ("sha384", 32),
    "sha512": ("sha512", 48),
}
PRIV_PROTOCOLS = ("aes",)

USM_STATS = "1.3.6.1.6.3.15.1.1"
USM_REASONS = {
    "1": "the switch does not allow this security level",
    "2": "not in time window",
    "3": "unknown user name",
    "4": "unknown engine ID",
    "5": "wrong authentication key (or protocol)",
    "6": "wrong privacy key (or protocol)",
}

_FLAG_AUTH, _FLAG_PRIV, _FLAG_REPORTABLE = 0x01, 0x02, 0x04


@lru_cache(maxsize=32)
def localized_key(algorithm: str, password: str, engine_id: bytes) -> bytes:
    """RFC 3414 A.2 password-to-key, localized to the agent's engine ID."""
    raw = password.encode()
    if not raw:
        raise ValueError("empty key")
    digest = hashlib.new(algorithm)
    repeated = (raw * (1048576 // len(raw) + 1))[:1048576]
    digest.update(repeated)
    ku = digest.digest()
    return hashlib.new(algorithm, ku + engine_id + ku).digest()


def _aes_cfb(key: bytes, iv: bytes, data: bytes, encrypt: bool) -> bytes:
    from cryptography.hazmat.decrepit.ciphers.modes import CFB
    from cryptography.hazmat.primitives.ciphers import (
        Cipher,
        algorithms,
    )

    cipher = Cipher(algorithms.AES(key[:16]), CFB(iv))
    worker = cipher.encryptor() if encrypt else cipher.decryptor()
    return worker.update(data) + worker.finalize()


class V3Codec:
    """User-based security model messages."""

    version = "3"

    def __init__(
        self,
        user: str,
        auth_protocol: str | None = None,
        auth_key: str | None = None,
        priv_protocol: str | None = None,
        priv_key: str | None = None,
    ) -> None:
        """Remember the user; keys are localized once the engine is known."""
        if auth_protocol and auth_protocol not in AUTH_PROTOCOLS:
            raise AdapterError(f"Unknown authentication protocol {auth_protocol}")
        if priv_protocol and priv_protocol not in PRIV_PROTOCOLS:
            raise AdapterError(f"Unknown privacy protocol {priv_protocol}")
        if priv_protocol and not auth_protocol:
            raise AdapterError("Privacy (encryption) needs authentication too")
        self.user = user
        self.auth_protocol = auth_protocol or None
        self.auth_key = auth_key or ""
        self.priv_protocol = priv_protocol or None
        self.priv_key = priv_key or ""
        self.engine_id = b""
        self.boots = 0
        self._time = 0
        self._time_at = 0.0

    @property
    def discovered(self) -> bool:
        """Whether the agent's engine ID is known."""
        return bool(self.engine_id)

    def learn(self, reply: Reply) -> None:
        """Take the engine ID, boots and time from a report."""
        if reply.engine_id:
            self.engine_id = reply.engine_id
        self.boots = reply.boots
        self._time = reply.engine_time
        self._time_at = time.monotonic()

    @property
    def engine_time(self) -> int:
        """The agent's engine time, now."""
        if not self._time_at:
            return 0
        return self._time + int(time.monotonic() - self._time_at)

    def _keys(self) -> tuple[bytes | None, bytes | None]:
        if not self.auth_protocol or not self.engine_id:
            return None, None
        algorithm = AUTH_PROTOCOLS[self.auth_protocol][0]
        auth = localized_key(algorithm, self.auth_key, self.engine_id)
        priv = (
            localized_key(algorithm, self.priv_key, self.engine_id)
            if self.priv_protocol
            else None
        )
        return auth, priv

    def encode(self, request_id: int, pdu: int, oids: list[str], bulk: int) -> bytes:
        """The message for one request (a discovery probe before discovery)."""
        discovery = not self.discovered
        auth_key, priv_key = (None, None) if discovery else self._keys()
        flags = _FLAG_REPORTABLE
        if auth_key:
            flags |= _FLAG_AUTH
        if priv_key:
            flags |= _FLAG_PRIV
        scoped = ber_seq(
            ber_octets(self.engine_id),
            ber_octets(b""),
            encode_pdu(pdu, request_id, [] if discovery else oids, bulk),
        )
        salt = b""
        if priv_key:
            salt = os.urandom(8)
            iv = self.boots.to_bytes(4, "big") + self.engine_time.to_bytes(4, "big")
            data = ber_octets(_aes_cfb(priv_key, iv + salt, scoped, encrypt=True))
        else:
            data = scoped
        mac_len = AUTH_PROTOCOLS[self.auth_protocol][1] if auth_key else 0

        def build(mac: bytes) -> bytes:
            security = ber_seq(
                ber_octets(self.engine_id),
                ber_int(self.boots),
                ber_int(self.engine_time),
                ber_octets(b"" if discovery else self.user.encode()),
                ber_octets(mac),
                ber_octets(salt),
            )
            return ber_seq(
                ber_int(3),
                ber_seq(
                    ber_int(request_id),
                    ber_int(65507),
                    ber_octets(bytes([flags])),
                    ber_int(3),
                ),
                ber_octets(security),
                data,
            )

        message = build(bytes(mac_len))
        if auth_key and self.auth_protocol:
            algorithm = AUTH_PROTOCOLS[self.auth_protocol][0]
            mac = hmac.new(auth_key, message, algorithm).digest()[:mac_len]
            message = build(mac)
        return message

    def decode(self, data: bytes) -> Reply:
        """The reply in one datagram (checked and decrypted)."""
        _, message, _ = read_tlv(data, 0)
        parts = list(items(message))
        if len(parts) < 4 or _int(parts[0][1]) != 3:
            raise ValueError("not an SNMP v3 message")
        header = list(items(parts[1][1]))
        msg_id = _int(header[0][1])
        flags = header[2][1][0] if header[2][1] else 0
        security = [v for _, v in items(read_tlv(parts[2][1], 0)[1])]
        engine_id, boots, engine_time = (
            security[0],
            _int(security[1]),
            _int(security[2]),
        )
        mac, salt = security[4], security[5]
        auth_key, priv_key = (
            self._keys() if engine_id == self.engine_id else (None, None)
        )
        if flags & _FLAG_AUTH and auth_key and self.auth_protocol:
            algorithm = AUTH_PROTOCOLS[self.auth_protocol][0]
            blank = data.replace(mac, bytes(len(mac)), 1)
            expected = hmac.new(auth_key, blank, algorithm).digest()[: len(mac)]
            if not hmac.compare_digest(expected, mac):
                raise ValueError("authentication failed")
        tag, scoped_raw = parts[3]
        if flags & _FLAG_PRIV:
            if not priv_key or tag != _OCTETS:
                raise ValueError("encrypted reply without privacy key")
            iv = boots.to_bytes(4, "big") + engine_time.to_bytes(4, "big") + salt
            scoped_raw = read_tlv(_aes_cfb(priv_key, iv, scoped_raw, encrypt=False), 0)[
                1
            ]
        scoped = list(items(scoped_raw))
        pdu = tlv(scoped[2][0], scoped[2][1])
        tag, _, error, binds = decode_pdu(pdu)
        return Reply(
            msg_id,
            error,
            binds,
            report=tag == REPORT,
            engine_id=engine_id,
            boots=boots,
            engine_time=engine_time,
        )


# --- Transport ----------------------------------------------------------------


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, codec: V2cCodec | V3Codec) -> None:
        self.codec = codec
        self.waiting: dict[int, asyncio.Future[Reply]] = {}

    def datagram_received(self, data: bytes, addr: Any) -> None:
        try:
            reply = self.codec.decode(data)
        except (ValueError, IndexError):
            return
        future = self.waiting.pop(reply.request_id, None)
        if future is not None and not future.done():
            future.set_result(reply)

    def error_received(self, exc: Exception) -> None:
        for future in self.waiting.values():
            if not future.done():
                future.set_exception(exc)
        self.waiting.clear()


def _report_reason(reply: Reply) -> tuple[str, str]:
    """(USM counter number, text) of a v3 report."""
    for oid, _, _ in reply.binds:
        if oid.startswith(USM_STATS + "."):
            number = oid[len(USM_STATS) + 1 :].split(".")[0]
            return number, USM_REASONS.get(number, "refused")
    return "", "refused"


class SnmpClient:
    """Async SNMP client (GET and bulk walk), v2c or v3."""

    def __init__(self, host: str, codec: V2cCodec | V3Codec, port: int = 161) -> None:
        """Remember where and how to ask."""
        self.host, self.codec, self.port = host, codec, port
        self._transport: asyncio.DatagramTransport | None = None
        self._protocol: _Protocol | None = None
        self.answered = False  # any answer at all (wrong community = silence)

    async def __aenter__(self) -> Self:
        """Open the UDP socket (and find the v3 engine)."""
        loop = asyncio.get_running_loop()
        try:
            self._transport, self._protocol = await loop.create_datagram_endpoint(
                lambda: _Protocol(self.codec), remote_addr=(self.host, self.port)
            )
        except OSError as err:
            raise AdapterError(f"Cannot reach {self.host}: {err}") from err
        if isinstance(self.codec, V3Codec) and not self.codec.discovered:
            try:
                reply = await self._send(GET, [], 0)
            except BaseException:
                await self.__aexit__()
                raise
            self.codec.learn(reply)
            if not self.codec.discovered:
                await self.__aexit__()
                raise AdapterError(f"{self.host} did not tell its SNMP engine ID")
        return self

    async def __aexit__(self, *exc: object) -> None:
        """Close the socket."""
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    async def _send(self, pdu: int, oids: list[str], bulk: int) -> Reply:
        assert self._transport is not None and self._protocol is not None
        for _attempt in range(RETRIES + 1):
            request_id = random.randint(1, 2**31 - 1)
            future: asyncio.Future[Reply] = asyncio.get_running_loop().create_future()
            self._protocol.waiting[request_id] = future
            self._transport.sendto(self.codec.encode(request_id, pdu, oids, bulk))
            try:
                reply = await asyncio.wait_for(future, TIMEOUT)
            except TimeoutError:
                self._protocol.waiting.pop(request_id, None)
                continue
            except OSError as err:
                raise AdapterError(f"SNMP error from {self.host}: {err}") from err
            self.answered = True
            return reply
        if not self.answered:
            hint = "community" if isinstance(self.codec, V2cCodec) else "user and keys"
            raise AdapterAuthError(
                f"No SNMP answer from {self.host}: check the address, the {hint} "
                f"and that SNMP v{self.codec.version} is on"
            )
        raise AdapterError(f"SNMP request to {self.host} timed out")

    async def _request(self, pdu: int, oids: list[str], bulk: int = 0) -> list:
        reply = await self._send(pdu, oids, bulk)
        if reply.report and isinstance(self.codec, V3Codec):
            number, reason = _report_reason(reply)
            if number == "2":  # clock moved on: learn and ask again once
                self.codec.learn(reply)
                reply = await self._send(pdu, oids, bulk)
            if reply.report:
                raise AdapterAuthError(f"SNMP v3 refused by {self.host}: {reason}")
        if reply.error:
            raise AdapterError(f"SNMP error status {reply.error} from {self.host}")
        return reply.binds

    async def get(self, oids: list[str]) -> dict[str, Any]:
        """Values of these exact OIDs (missing ones are left out)."""
        return {
            oid: value
            for oid, tag, value in await self._request(GET, oids)
            if tag not in END_TAGS
        }

    async def walk(self, base: str) -> dict[str, Any]:
        """All values under ``base``, keyed by the index after it."""
        prefix = base + "."
        found: dict[str, Any] = {}
        current = base
        while len(found) < MAX_ROWS:
            binds = await self._request(GETBULK, [current], MAX_REPETITIONS)
            if not binds:
                break
            done = False
            for oid, tag, value in binds:
                if tag in END_TAGS or not oid.startswith(prefix) or oid == current:
                    done = True
                    break
                found[oid[len(prefix) :]] = value
                current = oid
            if done:
                break
        return found
