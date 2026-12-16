"""The end-of-game summary of a 迷乱奇境 replay, without a replay parser.

Valve writes the run's whole result into one net message near the end of the replay (message type 557,
checked 2026-12 on a won and a lost run): difficulty (ascension_level), the rooms played with their stars and gold,
each player's damage, boss damage per boss, damage taken, healing, kills, abilities, items with their enchantments
(affix_list) and souvenirs, and the titles (accolade_list). It is protobuf holding a binary KeyValues ("VBKV") blob.
Only the framing is decoded here: demo commands, then the bit-packed net messages inside each packet.

The mini-games (bonus rounds) are split by player from messages during the run (checked 2026-12-08 on all six games
in five replays). Each round starts with a ui_notification of type 0 and ends with one of type 3 whose round_summary
has the round's gold (message 148, VBKV); combat rounds carry a round_number, mini-games none. In between, every gold
pickup shows over a hero (OverheadEvent 483, type 0 = gold) with the player's controller entity (its userinfo string
table index + 1) or, on a unicycle, the hero entity only. Per player these add up to the mini-game's coin gold in
five games, and the player with the most is the one the summary pays 200 or 400 more; Hero Cannonball shows none.
Attribute tomes and lives won for the team are dota_combat_event_message game events with the player ID. The demo's
file info lists the players in player ID order with their Steam IDs, which ties userinfo entries to player IDs.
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
# Demo commands that carry net messages; a FullPacket nests a CDemoPacket in field 2. FileInfo ends the demo.
FILE_INFO, PACKET, SIGNON_PACKET, FULL_PACKET = 2, 7, 8, 13
COMPRESSED = 64
CREATE_TABLE, UPDATE_TABLE, NOTIFICATION, EVENT_LIST, GAME_EVENT, OVERHEAD = 44, 45, 148, 205, 207, 483
ROUND_START, ROUND_END = 0, 3
COMBAT_EVENT = "dota_combat_event_message"
TOME, LIFE = "#DarkCarnival_AttributeTomeForTeam", "#DarkCarnival_LifeForTeam"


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

    def string(self) -> bytes:
        out = bytearray()
        while byte := self.read(8):
            out.append(byte)
        return bytes(out)


def _messages(packet: bytes, wanted: set[int]) -> Iterator[tuple[int, bytes]]:
    bits = _Bits(packet)
    while bits.size - bits.pos > 8:
        kind = bits.ubitvar()
        size = bits.varuint()
        if kind in wanted:
            yield kind, bits.take(size)
        else:
            bits.pos += size * 8


def read_demo(path: Path) -> bytes:
    raw = path.read_bytes()
    raw = bytes(cramjam.zstd.decompress(raw)) if raw[:4] == b"\x28\xb5\x2f\xfd" else bz2.decompress(raw)
    if raw[:8] != b"PBDEMS2\0":
        raise ValueError("not a Source 2 demo")
    return raw


def _read(demo: bytes, wanted: set[int]) -> Iterator[tuple[int, int, bytes]]:
    """(tick, net message type, body) for the wanted types, and (tick, FILE_INFO_KIND, body) for the file info."""
    i = 16
    while i < len(demo):
        command, i = _varint(demo, i)
        tick, i = _varint(demo, i)
        size, i = _varint(demo, i)
        body, i = demo[i:i + size], i + size
        compressed, command = command & COMPRESSED, command & ~COMPRESSED
        if command not in (PACKET, SIGNON_PACKET, FULL_PACKET, FILE_INFO):
            continue
        if compressed:
            body = bytes(cramjam.snappy.decompress_raw(body))
        if command == FILE_INFO:
            yield tick, FILE_INFO_KIND, body
            continue
        if command == FULL_PACKET:
            body = _field(body, 2)
        for kind, message in _messages(_field(body, 3), wanted):
            yield tick, kind, message


FILE_INFO_KIND = -1


def find_messages(demo: bytes, wanted: int) -> Iterator[bytes]:
    for _, kind, message in _read(demo, {wanted}):
        if kind == wanted:
            yield message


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


def _summary(message: bytes) -> dict[str, Any] | None:
    for blob in _vbkv(message):
        raw = keyvalues(blob, 8)[0].get(SUMMARY_KEY)
        if isinstance(raw, dict):
            # Player IDs start at 0, so this table is not a 1-based list.
            players = raw.pop("player_list", {})
            return {**_lists(raw), "player_list": {key: _lists(value) for key, value in players.items()}}
    return None


def extract_summary(path: Path) -> dict[str, Any] | None:
    """The run's summary with lists as arrays (player_list stays keyed by player ID "0"-"3"), or None if the
    replay has none."""
    return extract_run(path)["summary"]


def _table_entries(data: bytes, count: int, meta: tuple[bool, int, int, bool]) -> Iterator[tuple[int, bytes]]:
    """(index, value) of each entry in a string table create or update that sends a value."""
    for index, _, value in _table_entries_keyed(data, count, meta):
        if value is not None:
            yield index, value


def _table_entries_keyed(data: bytes, count: int,
                         meta: tuple[bool, int, int, bool]) -> Iterator[tuple[int, bytes | None, bytes | None]]:
    """(index, key, value) of each entry in a string table create or update, packed as the engine packs them; key
    and value are None when not sent."""
    fixed, fixed_bits, flags, varint_bits = meta
    bits, index, keys = _Bits(data), -1, []
    for _ in range(count):
        index = index + 1 if bits.read(1) else bits.varuint() + 1
        key: bytes | None = None
        if bits.read(1):
            if bits.read(1):  # the key starts like one of the last 32
                position, length = bits.read(5), bits.read(5)
                key = (keys[position][:length] if position < len(keys) else b"") + bits.string()
            else:
                key = bits.string()
            keys = (keys + [key])[-32:]
        if not bits.read(1):
            yield index, key, None
            continue
        compressed = False
        if fixed:
            size = fixed_bits
        else:
            if flags & 1:
                compressed = bool(bits.read(1))
            size = (bits.ubitvar() if varint_bits else bits.read(17)) * 8
        value = bits.take(size // 8)
        yield index, key, bytes(cramjam.snappy.decompress_raw(value)) if compressed else value


def _steam_id(info: bytes) -> int | None:
    """CMsgPlayerInfo's xuid (fixed64)."""
    value = next((value for field, wire, value in _fields(info) if field == 2 and wire == 1), None)
    return (int.from_bytes(value, "little") or None) if value else None


def _combat_events(events: list[tuple[int, bytes]], names: dict[int, tuple[str, list[str]]]) -> list[tuple[int, str, int, int]]:
    """(tick, message, player ID, int_value) of each dota_combat_event_message game event."""
    out = []
    for tick, message in events:
        event_id = next((value for field, _, value in _fields(message) if field == 2), None)
        name, keys = names.get(event_id, ("", []))
        if name != COMBAT_EVENT:
            continue
        values = []
        for field, _, key in _fields(message):
            if field == 3:
                parts = {number: value for number, _, value in _fields(key)}
                values.append(next((parts[number] for number in range(2, 9) if number in parts), 0))
        row = dict(zip(keys, values))
        text = row.get("message", b"")
        out.append((tick, text.decode("utf-8", "replace") if isinstance(text, bytes) else "",
                    row.get("player_id", 0) or 0, row.get("int_value", 0) or 0))
    return out


def bonus_rounds(*, summary: dict[str, Any], notes: list[tuple[int, dict[str, Any]]],
                 gold: list[tuple[int, int | None, int | None, int]], combat: list[tuple[int, str, int, int]],
                 controllers: dict[int, int], steam_ids: list[int | None]) -> list[dict[str, Any]]:
    """Each mini-game's gold, tomes and lives by player ID; a player's gold is None in a game that shows no pickups.
    Empty when the round notifications do not line up with the summary's rounds."""
    rooms = summary.get("round_list") or []
    ends = [(tick, note["round_summary"]) for tick, note in notes
            if note.get("notification_type") == ROUND_END and isinstance(note.get("round_summary"), dict)]
    player_of = {steam: str(player_id) for player_id, steam in enumerate(steam_ids) if steam}
    by_controller = {index + 1: player_of[steam] for index, steam in controllers.items() if steam in player_of}
    by_hero: dict[int, str] = {}
    for _, controller, hero, _ in gold:
        if controller in by_controller and hero:
            by_hero.setdefault(hero, by_controller[controller])
    result, previous = [], 0
    for index, (end, round_summary) in enumerate(ends[:len(rooms)]):
        room = rooms[index].get("encounter_name", "")
        if room.startswith("bonus_") == ("round_number" in round_summary):
            return []
        if room.startswith("bonus_"):
            start = max((tick for tick, note in notes if previous < tick < end
                         and note.get("notification_type") == ROUND_START), default=previous)
            players = {player_id: {"gold": 0, "tomes": 0, "lives": 0} for player_id in sorted(player_of.values())}
            shown = False
            for tick, controller, hero, amount in gold:
                player_id = by_controller.get(controller) if controller else by_hero.get(hero)
                if start < tick <= end and player_id in players:
                    players[player_id]["gold"] += amount
                    shown = True
            for tick, message, player_id, value in combat:
                entry = players.get(str(player_id))
                if start < tick <= end and entry is not None:
                    if message == TOME:
                        entry["tomes"] += value or 1
                    elif message == LIFE:
                        entry["lives"] += 1
            if not shown:
                for entry in players.values():
                    entry["gold"] = None
            result.append({"round": index + 1, "encounter_name": room, "gold": round_summary.get("gold_earned"),
                           "players": players})
        previous = end
    return result


def extract_run(path: Path) -> dict[str, Any]:
    """{"summary": the end-of-game summary or None, "bonus": the mini-games by player (see bonus_rounds)}."""
    summary: dict[str, Any] | None = None
    tables: list[tuple[bytes, tuple[bool, int, int, bool]]] = []
    controllers: dict[int, int] = {}
    steam_ids: list[int | None] = []
    notes: list[tuple[int, dict[str, Any]]] = []
    gold: list[tuple[int, int | None, int | None, int]] = []
    events: list[tuple[int, bytes]] = []
    names: dict[int, tuple[str, list[str]]] = {}
    wanted = {SUMMARY_MESSAGE, CREATE_TABLE, UPDATE_TABLE, NOTIFICATION, EVENT_LIST, GAME_EVENT, OVERHEAD}
    for tick, kind, message in _read(read_demo(path), wanted):
        if kind == SUMMARY_MESSAGE and summary is None:
            summary = _summary(message)
        elif kind in (CREATE_TABLE, UPDATE_TABLE):
            parts = {field: value for field, _, value in _fields(message)}
            if kind == CREATE_TABLE:
                tables.append((parts.get(1, b""), (bool(parts.get(3)), parts.get(5, 0), parts.get(6, 0), bool(parts.get(10)))))
                name, meta = tables[-1]
                data = parts.get(7, b"")
                data = bytes(cramjam.snappy.decompress_raw(data)) if parts.get(9) else data
            else:
                name, meta = tables[parts.get(1, 0)]
                data = parts.get(3, b"")
            if name == b"userinfo":
                for index, value in _table_entries(data, parts.get(2, 0), meta):
                    if value and index not in controllers and (steam := _steam_id(value)):
                        controllers[index] = steam
        elif kind == NOTIFICATION:
            for blob in _vbkv(message):
                note = keyvalues(blob, 8)[0].get("ui_notification")
                if isinstance(note, dict):
                    notes.append((tick, _lists(note)))
        elif kind == OVERHEAD:
            parts = {field: value for field, _, value in _fields(message)}
            if parts.get(1, 0) == 0:
                gold.append((tick, parts.get(3), parts.get(4), parts.get(2, 0)))
        elif kind == EVENT_LIST:
            for field, _, entry in _fields(message):
                if field == 1:
                    parts = {number: value for number, _, value in _fields(entry) if number in (1, 2)}
                    keys = [{number: value for number, _, value in _fields(key)}.get(2, b"").decode()
                            for number, _, key in _fields(entry) if number == 3]
                    names[parts.get(1, 0)] = (parts.get(2, b"").decode(), keys)
        elif kind == GAME_EVENT:
            events.append((tick, message))
        elif kind == FILE_INFO_KIND:
            for field, _, player in _fields(_field(_field(message, 4), 4)):
                if field == 4:
                    steam_ids.append(next((value for number, _, value in _fields(player) if number == 4), None))
    bonus = [] if summary is None else bonus_rounds(
        summary=summary, notes=notes, gold=gold, combat=_combat_events(events, names), controllers=controllers,
        steam_ids=steam_ids)
    return {"summary": summary, "bonus": bonus}
