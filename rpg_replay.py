"""The end-of-game summary of a 迷乱奇境 replay, without a replay parser.

Valve writes the run's whole result into one net message near the end of the replay (message type 557,
checked 2026-12 on a won and a lost run): difficulty (ascension_level), the rooms played with their stars and gold,
each player's damage, boss damage per boss, damage taken, healing, kills, abilities, items with their enchantments
(affix_list) and souvenirs, and the titles (accolade_list). It is protobuf holding a binary KeyValues ("VBKV") blob.
Only the framing is decoded here: demo commands, then the bit-packed net messages inside each packet.
"""

from __future__ import annotations

import bz2
import struct
from pathlib import Path
from typing import Any, Iterator

import cramjam

# What a damaged or unexpected replay raises while being read.
REPLAY_ERRORS = (ValueError, IndexError, KeyError, struct.error, cramjam.DecompressionError)
SUMMARY_MESSAGE = 557
SUMMARY_KEY = "dark_carnival_event_metadata"
# Demo commands that carry net messages; a FullPacket nests a CDemoPacket in field 2.
PACKET, SIGNON_PACKET, FULL_PACKET = 7, 8, 13
COMPRESSED = 64


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        byte = buf[i]
        i += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, i
        shift += 7


def _fields(buf: bytes) -> Iterator[tuple[int, int, Any]]:
    """Protobuf (field number, wire type, value); length-delimited values stay bytes."""
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        number, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(buf, i)
        elif wire == 2:
            size, i = _varint(buf, i)
            value, i = buf[i:i + size], i + size
        elif wire == 1:
            value, i = buf[i:i + 8], i + 8
        elif wire == 5:
            value, i = buf[i:i + 4], i + 4
        else:
            raise ValueError(f"protobuf wire type {wire}")
        yield number, wire, value


def _field(buf: bytes, number: int) -> bytes:
    return next((value for field, wire, value in _fields(buf) if field == number and wire == 2), b"")


class _Bits:
    def __init__(self, data: bytes) -> None:
        self.data, self.pos, self.size = data, 0, len(data) * 8

    def read(self, count: int) -> int:
        start = self.pos >> 3
        chunk = int.from_bytes(self.data[start:(self.pos + count + 7 >> 3) + 1], "little")
        value = (chunk >> (self.pos & 7)) & ((1 << count) - 1)
        self.pos += count
        return value

    def ubitvar(self) -> int:
        value = self.read(6)
        width = {0x10: 4, 0x20: 8, 0x30: 28}.get(value & 0x30)
        return (value & 15) | (self.read(width) << 4) if width else value

    def varuint(self) -> int:
        shift = value = 0
        while True:
            byte = self.read(8)
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7

    def take(self, count: int) -> bytes:
        if self.pos + count * 8 > self.size:
            raise ValueError("net message runs past its packet")
        start, shift = self.pos >> 3, self.pos & 7
        self.pos += count * 8
        if not shift:
            return self.data[start:start + count]
        chunk = int.from_bytes(self.data[start:start + count + 1], "little") >> shift
        return (chunk & ((1 << (count * 8)) - 1)).to_bytes(count, "little")


def _messages(packet: bytes, wanted: int) -> Iterator[bytes]:
    bits = _Bits(packet)
    while bits.size - bits.pos > 8:
        kind = bits.ubitvar()
        size = bits.varuint()
        if kind == wanted:
            yield bits.take(size)
        else:
            bits.pos += size * 8


def read_demo(path: Path) -> bytes:
    raw = path.read_bytes()
    raw = bytes(cramjam.zstd.decompress(raw)) if raw[:4] == b"\x28\xb5\x2f\xfd" else bz2.decompress(raw)
    if raw[:8] != b"PBDEMS2\0":
        raise ValueError("not a Source 2 demo")
    return raw


def find_messages(demo: bytes, wanted: int) -> Iterator[bytes]:
    i = 16
    while i < len(demo):
        command, i = _varint(demo, i)
        _, i = _varint(demo, i)
        size, i = _varint(demo, i)
        body, i = demo[i:i + size], i + size
        compressed, command = command & COMPRESSED, command & ~COMPRESSED
        if command not in (PACKET, SIGNON_PACKET, FULL_PACKET):
            continue
        if compressed:
            body = bytes(cramjam.snappy.decompress_raw(body))
        if command == FULL_PACKET:
            body = _field(body, 2)
        yield from _messages(_field(body, 3), wanted)


def keyvalues(buf: bytes, i: int = 0) -> tuple[dict[str, Any], int]:
    """Binary KeyValues: type byte, name, value; nested tables end with 0x08 or 0x0b."""
    out: dict[str, Any] = {}
    while i < len(buf):
        kind = buf[i]
        i += 1
        if kind in (8, 11):
            return out, i
        end = buf.index(b"\0", i)
        name = buf[i:end].decode("utf-8", "replace")
        i = end + 1
        if kind == 0:
            value, i = keyvalues(buf, i)
        elif kind == 1:
            end = buf.index(b"\0", i)
            value, i = buf[i:end].decode("utf-8", "replace"), end + 1
        elif kind == 2:
            value, i = struct.unpack_from("<i", buf, i)[0], i + 4
        elif kind == 3:
            value, i = round(struct.unpack_from("<f", buf, i)[0], 4), i + 4
        elif kind == 7:
            value, i = struct.unpack_from("<Q", buf, i)[0], i + 8
        else:
            raise ValueError(f"KeyValues type {kind}")
        out[name] = value
    return out, i


def _lists(value: Any) -> Any:
    """KeyValues numbers its lists as tables keyed "1", "2", ...; turn those into JSON arrays."""
    if not isinstance(value, dict):
        return value
    if value and all(key.isdigit() for key in value) and sorted(map(int, value)) == list(range(1, len(value) + 1)):
        return [_lists(value[str(index)]) for index in range(1, len(value) + 1)]
    return {key: _lists(item) for key, item in value.items()}


def _vbkv(buf: bytes) -> Iterator[bytes]:
    for _, wire, value in _fields(buf):
        if wire != 2:
            continue
        if value.startswith(b"VBKV"):
            yield value
            continue
        try:
            yield from _vbkv(value)
        except (ValueError, IndexError):
            pass


def extract_summary(path: Path) -> dict[str, Any] | None:
    """The run's summary with lists as arrays (player_list stays keyed by player ID "0"-"3"), or None if the
    replay has none."""
    for message in find_messages(read_demo(path), SUMMARY_MESSAGE):
        for blob in _vbkv(message):
            raw = keyvalues(blob, 8)[0].get(SUMMARY_KEY)
            if isinstance(raw, dict):
                # Player IDs start at 0, so this table is not a 1-based list.
                players = raw.pop("player_list", {})
                return {**_lists(raw), "player_list": {key: _lists(value) for key, value in players.items()}}
    return None
