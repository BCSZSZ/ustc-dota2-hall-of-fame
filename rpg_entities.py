"""Networked entity state of a Source 2 replay, decoded just far enough to read one field of one entity.

rpg_replay reads a run's results from the end-of-game summary, but Valve does not always write one (2 of 970 runs
on 2026-12-16, one of them a win). The difficulty is also on the game rules entity (CDOTAGamerulesProxy ->
m_pGameRules -> m_nCustomGameDifficulty), so for those runs it is read from the entity updates instead.

Entities are sent as bit-packed field changes: each update lists changed fields as paths into the class's flattened
serializer (Huffman-coded path operations), then each value with the decoder its field type needs. Every field of
every entity before the one wanted has to be decoded to find where the next one starts, so all field types are
handled here, after the layout the Source 2 replay parsers use (manta, clarity). Values are only kept for the
fields asked for.
"""

from __future__ import annotations

import heapq
import math
import re
import struct
from pathlib import Path
from typing import Any, Callable, Iterator

import cramjam

import rpg_replay

SEND_TABLES, CLASS_INFO = 4, 5
PACKET_ENTITIES = 55
Decoder = Callable[["_Reader"], Any]


class _Reader(rpg_replay._Bits):
    def boolean(self) -> bool:
        return bool(self.read(1))

    def varint(self) -> int:
        value = self.varuint()
        return ~(value >> 1) if value & 1 else value >> 1

    def ubitvar_fp(self) -> int:
        for width in (2, 4, 10, 17):
            if self.read(1):
                return self.read(width)
        return self.read(31)

    def float32(self) -> float:
        return struct.unpack("<f", self.read(32).to_bytes(4, "little"))[0]

    def coord(self) -> float:
        whole, fraction = self.read(1), self.read(1)
        if not whole and not fraction:
            return 0.0
        negative = self.read(1)
        value = (self.read(14) + 1 if whole else 0) + (self.read(5) / 32 if fraction else 0)
        return -value if negative else value

    def angle(self, bits: int) -> float:
        return self.read(bits) * 360 / (1 << bits)

    def normal(self) -> float:
        negative = self.read(1)
        value = self.read(11) / ((1 << 11) - 1)
        return -value if negative else value


# ---------- field paths ----------

def _pop(path: list[int], count: int) -> None:
    for _ in range(count):
        path.pop()


def _push(path: list[int], *values: int) -> None:
    path.extend(values)


def _non_topo(path: list[int], r: _Reader, read: Callable[[], int]) -> None:
    for i in range(len(path)):
        if r.read(1):
            path[i] += read()


def _add_last(path: list[int], value: int) -> None:
    path[-1] += value


# (weight, operation); a path is a list whose last element is the one operations add to.
_OPS: list[tuple[int, Callable[[list[int], _Reader], None] | None]] = [
    (36271, lambda p, r: _add_last(p, 1)),  # PlusOne
    (10334, lambda p, r: _add_last(p, 2)),  # PlusTwo
    (1375, lambda p, r: _add_last(p, 3)),  # PlusThree
    (646, lambda p, r: _add_last(p, 4)),  # PlusFour
    (4128, lambda p, r: _add_last(p, r.ubitvar_fp() + 5)),  # PlusN
    (35, lambda p, r: _push(p, 0)),  # PushOneLeftDeltaZeroRightZero
    (3, lambda p, r: _push(p, r.ubitvar_fp())),  # PushOneLeftDeltaZeroRightNonZero
    (521, lambda p, r: (_add_last(p, 1), _push(p, 0))),  # PushOneLeftDeltaOneRightZero
    (2942, lambda p, r: (_add_last(p, 1), _push(p, r.ubitvar_fp()))),  # PushOneLeftDeltaOneRightNonZero
    (560, lambda p, r: (_add_last(p, r.ubitvar_fp()), _push(p, 0))),  # PushOneLeftDeltaNRightZero
    (471, lambda p, r: (_add_last(p, r.ubitvar_fp() + 2), _push(p, r.ubitvar_fp() + 1))),  # ...NRightNonZero
    (10530, lambda p, r: (_add_last(p, r.read(3) + 2), _push(p, r.read(3) + 1))),  # ...Pack6Bits
    (251, lambda p, r: (_add_last(p, r.read(4) + 2), _push(p, r.read(4) + 1))),  # ...Pack8Bits
    (0, lambda p, r: _push(p, r.ubitvar_fp(), r.ubitvar_fp())),  # PushTwoLeftDeltaZero
    (0, lambda p, r: _push(p, r.read(5), r.read(5))),  # PushTwoPack5LeftDeltaZero
    (0, lambda p, r: _push(p, r.ubitvar_fp(), r.ubitvar_fp(), r.ubitvar_fp())),  # PushThreeLeftDeltaZero
    (0, lambda p, r: _push(p, r.read(5), r.read(5), r.read(5))),  # PushThreePack5LeftDeltaZero
    (0, lambda p, r: (_add_last(p, 1), _push(p, r.ubitvar_fp(), r.ubitvar_fp()))),  # PushTwoLeftDeltaOne
    (0, lambda p, r: (_add_last(p, 1), _push(p, r.read(5), r.read(5)))),  # PushTwoPack5LeftDeltaOne
    (0, lambda p, r: (_add_last(p, 1), _push(p, r.ubitvar_fp(), r.ubitvar_fp(), r.ubitvar_fp()))),
    (0, lambda p, r: (_add_last(p, 1), _push(p, r.read(5), r.read(5), r.read(5)))),
    (0, lambda p, r: (_add_last(p, r.ubitvar() + 2), _push(p, r.ubitvar_fp(), r.ubitvar_fp()))),
    (0, lambda p, r: (_add_last(p, r.ubitvar() + 2), _push(p, r.read(5), r.read(5)))),
    (0, lambda p, r: (_add_last(p, r.ubitvar() + 2), _push(p, r.ubitvar_fp(), r.ubitvar_fp(), r.ubitvar_fp()))),
    (0, lambda p, r: (_add_last(p, r.ubitvar() + 2), _push(p, r.read(5), r.read(5), r.read(5)))),
    (0, lambda p, r: _push_n(p, r)),  # PushN
    (310, lambda p, r: _push_n_non_topo(p, r)),  # PushNAndNonTopological
    (2, lambda p, r: (_pop(p, 1), _add_last(p, 1))),  # PopOnePlusOne
    (0, lambda p, r: (_pop(p, 1), _add_last(p, r.ubitvar_fp() + 1))),  # PopOnePlusN
    (1837, lambda p, r: (_pop(p, len(p) - 1), _add_last(p, 1))),  # PopAllButOnePlusOne
    (149, lambda p, r: (_pop(p, len(p) - 1), _add_last(p, r.ubitvar_fp() + 1))),  # PopAllButOnePlusN
    (300, lambda p, r: (_pop(p, len(p) - 1), _add_last(p, r.read(3) + 1))),  # ...Pack3Bits
    (634, lambda p, r: (_pop(p, len(p) - 1), _add_last(p, r.read(6) + 1))),  # ...Pack6Bits
    (0, lambda p, r: (_pop(p, r.ubitvar_fp()), _add_last(p, 1))),  # PopNPlusOne
    (0, lambda p, r: (_pop(p, r.ubitvar_fp()), _add_last(p, r.varint()))),  # PopNPlusN
    (1, lambda p, r: (_pop(p, r.ubitvar_fp()), _non_topo(p, r, r.varint))),  # PopNAndNonTopographical
    (76, lambda p, r: _non_topo(p, r, r.varint)),  # NonTopoComplex
    (271, lambda p, r: p.__setitem__(-2, p[-2] + 1)),  # NonTopoPenultimatePlusOne
    (99, lambda p, r: _non_topo(p, r, lambda: r.read(4) - 7)),  # NonTopoComplexPack4Bits
    (25474, None),  # FieldPathEncodeFinish
]


def _push_n(path: list[int], r: _Reader) -> None:
    count = r.ubitvar()
    path[-1] += r.ubitvar()
    for _ in range(count):
        path.append(r.ubitvar_fp())


def _push_n_non_topo(path: list[int], r: _Reader) -> None:
    _non_topo(path, r, lambda: r.varint() + 1)
    for _ in range(r.ubitvar()):
        path.append(r.ubitvar_fp())


def _huffman() -> Any:
    """The operation tree: a leaf is an operation index, a node (left, right) is taken on bit 0 / 1. Ties go to the
    later symbol first, as the engine builds it."""
    heap = [(max(weight, 1), -index, index) for index, (weight, _) in enumerate(_OPS)]
    heapq.heapify(heap)
    value = len(_OPS)
    while len(heap) > 1:
        weight_a, _, a = heapq.heappop(heap)
        weight_b, _, b = heapq.heappop(heap)
        heapq.heappush(heap, (weight_a + weight_b, -value, (a, b)))
        value += 1
    return heap[0][2]


_TREE = _huffman()


def _field_paths(r: _Reader) -> Iterator[tuple[int, ...]]:
    path = [-1]
    while True:
        node = _TREE
        while isinstance(node, tuple):
            node = node[r.read(1)]
        operation = _OPS[node][1]
        if operation is None:
            return
        operation(path, r)
        yield tuple(path)


# ---------- serializers ----------

_TYPE = re.compile(r"([^<\[\*]+)(<\s(.*)\s>)?(\*)?(\[(.*)\])?")
_VECTORS = ("CUtlVector", "CNetworkUtlVectorBase", "CUtlVectorEmbeddedNetworkVar")
ROUND_DOWN, ROUND_UP, ENCODE_ZERO, ENCODE_INTEGERS = 1, 2, 4, 8


def _type(text: str) -> tuple[str, str | None, bool, str | None]:
    """(base type, generic argument, pointer, array count) of a field type such as CHandle< CBaseEntity >[10]."""
    match = _TYPE.match(text)
    assert match
    return match.group(1).strip(), match.group(3), bool(match.group(4)), match.group(6)


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _quantized(bits: int | None, flags: int | None, low: float | None, high: float | None) -> Decoder:
    """A quantized float. Flags that a value can do without are dropped first, as the engine does in float32 (a low
    of 0 needs no round-down bit), so the bit layout depends on that arithmetic."""
    if not bits or bits >= 32:
        return _Reader.float32
    low, high, flags = _f32(0.0 if low is None else low), _f32(1.0 if high is None else high), flags or 0
    if (low == 0 and flags & ROUND_DOWN) or (high == 0 and flags & ROUND_UP):
        flags &= ~ENCODE_ZERO
    if low == 0 and flags & ENCODE_ZERO:
        flags = (flags | ROUND_DOWN) & ~ENCODE_ZERO
    if high == 0 and flags & ENCODE_ZERO:
        flags = (flags | ROUND_UP) & ~ENCODE_ZERO
    if low > 0 or high < 0:
        flags &= ~ENCODE_ZERO
    if flags & ENCODE_INTEGERS:
        flags &= ~(ROUND_UP | ROUND_DOWN | ENCODE_ZERO)
    steps = 1 << bits
    if flags & ROUND_DOWN:
        high = _f32(high - _f32(_f32(high - low) / steps))
    elif flags & ROUND_UP:
        low = _f32(low + _f32(_f32(high - low) / steps))
    if flags & ENCODE_INTEGERS:
        span = 1 << math.ceil(math.log2(max(high - low, 1)))
        while (1 << bits) <= span:
            bits += 1
        steps = 1 << bits
        high = _f32(low + span - _f32(span / steps))
    top = (1 << bits) - 1
    spread = _f32(high - low)
    multiplier = _f32(top / spread) if spread else float(top)
    for factor in (0.9999, 0.99, 0.9, 0.8, 0.7):
        if _f32(multiplier * spread) <= top:
            break
        multiplier = _f32(_f32(top / spread) * factor)
    step = _f32(1 / top)

    def quantize(value: float) -> float:
        if value < low:
            return low
        if value > high:
            return high
        return _f32(low + _f32(spread * _f32(int(_f32(_f32(value - low) * multiplier)) * step)))
    if flags & ROUND_DOWN and quantize(low) == low:
        flags &= ~ROUND_DOWN
    if flags & ROUND_UP and quantize(high) == high:
        flags &= ~ROUND_UP
    if flags & ENCODE_ZERO and quantize(0.0) == 0.0:
        flags &= ~ENCODE_ZERO

    def decode(r: _Reader) -> float:
        if flags & ROUND_DOWN and r.read(1):
            return low
        if flags & ROUND_UP and r.read(1):
            return high
        if flags & ENCODE_ZERO and r.read(1):
            return 0.0
        return low + spread * r.read(bits) * step
    return decode


class _Field:
    def __init__(self, parts: dict[int, Any], symbols: list[str]) -> None:
        self.name = symbols[parts.get(2, 0)]
        self.type = symbols[parts.get(1, 0)]
        self.base, self.generic, self.pointer, self.count = _type(self.type)
        self.bits = parts.get(3)
        self.low = struct.unpack("<f", parts[4])[0] if 4 in parts else None
        self.high = struct.unpack("<f", parts[5])[0] if 5 in parts else None
        self.flags = parts[6] - (1 << 64) if parts.get(6, 0) >= 1 << 63 else parts.get(6)
        self.encoder = symbols[parts[10]] if 10 in parts else None
        self.serializer_name = (symbols[parts[7]], parts.get(8, 0)) if 7 in parts else None
        self.serializer: _Serializer | None = None  # set by resolve
        self.decoder = self.child = None
        self.model = "simple"

    def resolve(self, serializers: dict[tuple[str, int], "_Serializer"]) -> None:
        if self.serializer_name:
            self.serializer = serializers[self.serializer_name]
            self.model = "table" if self.base in _VECTORS or self.count else "struct"
        elif self.count and self.base != "char":
            self.model, self.decoder = "array", self._decoder(self.base)
        elif self.base in _VECTORS:
            self.model, self.child = "vector", self._decoder(_type(self.generic or "")[0])
        else:
            self.decoder = self._decoder(self.base)

    def _decoder(self, base: str) -> Decoder:
        """A value of the base type, encoded as this field says (a vector's elements share its encoding)."""
        if base in ("bool", "CBodyComponent", "CPhysicsComponent", "CRenderComponent"):
            return _Reader.boolean
        if base in ("char", "CUtlString", "CUtlSymbolLarge"):
            return _Reader.string
        if self.name in ("m_flSimulationTime", "m_flAnimTime"):
            return lambda r: r.varuint() / 30
        if self.encoder == "fixed8":
            return lambda r: r.read(8)
        if base in ("int8", "int16", "int32", "int64"):
            return _Reader.varint
        if base in ("uint64", "CStrongHandle"):
            return (lambda r: r.read(32) | r.read(32) << 32) if self.encoder == "fixed64" else _Reader.varuint
        if base == "GameTime_t":
            return _Reader.float32
        if base == "CNetworkedQuantizedFloat":
            return _quantized(self.bits, self.flags, self.low, self.high)
        if base == "float32":
            return self._float()
        if base in ("Vector", "VectorWS", "Vector2D", "Vector4D", "Quaternion"):
            size = {"Vector2D": 2, "Vector4D": 4, "Quaternion": 4}.get(base, 3)
            if size == 3 and self.encoder == "normal":
                return _normal3
            one = self._float()
            return lambda r: [one(r) for _ in range(size)]
        if base == "QAngle":
            return self._qangle()
        return _Reader.varuint

    def _float(self) -> Decoder:
        if self.encoder == "coord":
            return _Reader.coord
        if self.encoder == "simtime":
            return lambda r: r.varuint() / 30
        if self.encoder == "runetime":
            return lambda r: r.read(4)
        if self.encoder not in (None, ""):
            raise ValueError(f"float encoder {self.encoder}")
        return _quantized(self.bits, self.flags, self.low, self.high)

    def _qangle(self) -> Decoder:
        bits = self.bits or 0
        if self.encoder == "qangle_pitch_yaw":  # the plain "qangle" encoder reads as the field's bit count says
            return lambda r: [r.angle(bits), r.angle(bits), 0.0]
        if self.encoder == "qangle_precise":
            def precise(r: _Reader) -> list[float]:
                present = [r.read(1), r.read(1), r.read(1)]
                return [r.angle(20) - 180 if has else 0.0 for has in present]
            return precise
        if bits:
            return lambda r: [r.angle(bits), r.angle(bits), r.angle(bits)]

        def coords(r: _Reader) -> list[float]:
            present = [r.read(1), r.read(1), r.read(1)]
            return [r.coord() if has else 0.0 for has in present]
        return coords


def _normal3(r: _Reader) -> list[float]:
    has_x, has_y = r.read(1), r.read(1)
    x = r.normal() if has_x else 0.0
    y = r.normal() if has_y else 0.0
    negative_z = r.read(1)
    z = math.sqrt(max(0.0, 1 - x * x - y * y))
    return [x, y, -z if negative_z else z]


class _Serializer:
    def __init__(self, name: str, fields: list[_Field]) -> None:
        self.name, self.fields = name, fields
        self._cache: dict[tuple[int, ...], tuple[Decoder, tuple[str, ...]]] = {}

    def lookup(self, path: tuple[int, ...]) -> tuple[Decoder, tuple[str, ...]]:
        """The decoder for a field path and the field names along it."""
        found = self._cache.get(path)
        if found is None:
            found = self._cache[path] = self._walk(path, 0)
        return found

    def _walk(self, path: tuple[int, ...], position: int) -> tuple[Decoder, tuple[str, ...]]:
        field = self.fields[path[position]]
        last = len(path) - 1
        if field.model == "struct":
            if last == position:
                return _Reader.boolean, (field.name,)
            assert field.serializer
            decoder, names = field.serializer._walk(path, position + 1)
        elif field.model == "table":
            if last == position:
                return _Reader.varuint, (field.name,)
            assert field.serializer
            decoder, names = field.serializer._walk(path, position + 2)
        elif field.model == "vector":
            return (field.child if last > position else _Reader.varuint), (field.name,)  # type: ignore[return-value]
        else:
            return field.decoder, (field.name,)  # type: ignore[return-value]
        return decoder, (field.name, *names)


def _serializers(message: bytes) -> dict[str, _Serializer]:
    """Each class's serializer by name. Fields name the serializer of a nested type with its version: several
    versions of one name can be sent (CBodyComponentBaseModelEntity has two), and a class uses the last."""
    symbols: list[str] = []
    raw_fields: list[dict[int, Any]] = []
    raw_serializers: list[bytes] = []
    for number, _, value in rpg_replay._fields(message):
        if number == 1:
            raw_serializers.append(value)
        elif number == 2:
            symbols.append(value.decode("utf-8", "replace"))
        elif number == 3:
            raw_fields.append({n: v for n, _, v in rpg_replay._fields(value)})
    fields = [_Field(parts, symbols) for parts in raw_fields]
    versions: dict[tuple[str, int], _Serializer] = {}
    for raw in raw_serializers:
        name, version, indexes = "", 0, []
        for number, wire, value in rpg_replay._fields(raw):
            if number == 1:
                name = symbols[value]
            elif number == 2:
                version = value
            elif number == 3:
                indexes.extend(_packed(value) if wire == 2 else [value])
        versions[(name, version)] = _Serializer(name, [fields[index] for index in indexes])
    for field in fields:
        field.resolve(versions)
    return {name: serializer for (name, _), serializer in versions.items()}


def _packed(value: bytes) -> list[int]:
    out, i = [], 0
    while i < len(value):
        number, i = rpg_replay._varint(value, i)
        out.append(number)
    return out


# ---------- entities ----------

def _read_fields(r: _Reader, serializer: _Serializer, wanted: dict[tuple[str, ...], Any] | None) -> None:
    for path in list(_field_paths(r)):
        decoder, names = serializer.lookup(path)
        value = decoder(r)
        if wanted is not None and names in wanted:
            wanted[names] = value


def _commands(demo: bytes) -> Iterator[tuple[int, int, bytes]]:
    i = 16
    while i < len(demo):
        command, i = rpg_replay._varint(demo, i)
        tick, i = rpg_replay._varint(demo, i)
        size, i = rpg_replay._varint(demo, i)
        body, i = demo[i:i + size], i + size
        compressed, command = command & rpg_replay.COMPRESSED, command & ~rpg_replay.COMPRESSED
        if compressed:
            body = bytes(cramjam.snappy.decompress_raw(body))
        yield tick, command, body


def entity_values(demo: bytes, class_name: str, names: tuple[str, ...],
                  until: Callable[[int, Any], bool] | None = None) -> Iterator[tuple[int, Any]]:
    """(tick, value) each time a field of an entity of the class is sent (from its baseline on creation too), names
    being the field path's names, e.g. ("m_pGameRules", "m_nCustomGameDifficulty"). Stops when until(tick, value)
    is true."""
    serializers: dict[str, _Serializer] = {}
    classes: dict[int, str] = {}
    class_bits = 0
    baselines: dict[int, bytes] = {}
    table_names: list[tuple[bytes, tuple[bool, int, int, bool]]] = []
    baseline_keys: dict[int, int] = {}
    entities: dict[int, str] = {}
    for tick, command, body in _commands(demo):
        if command == SEND_TABLES:
            data = rpg_replay._field(body, 1)
            size, start = rpg_replay._varint(data, 0)
            serializers = _serializers(data[start:start + size])
        elif command == CLASS_INFO:
            for number, _, entry in rpg_replay._fields(body):
                if number == 1:
                    parts = {n: v for n, _, v in rpg_replay._fields(entry)}
                    classes[parts.get(1, 0)] = parts.get(2, b"").decode()
            class_bits = int(math.log2(len(classes))) + 1
        elif command in (rpg_replay.PACKET, rpg_replay.SIGNON_PACKET):
            for kind, message in rpg_replay._messages(rpg_replay._field(body, 3),
                                                      {rpg_replay.CREATE_TABLE, rpg_replay.UPDATE_TABLE, PACKET_ENTITIES}):
                if kind in (rpg_replay.CREATE_TABLE, rpg_replay.UPDATE_TABLE):
                    parts = {number: value for number, _, value in rpg_replay._fields(message)}
                    if kind == rpg_replay.CREATE_TABLE:
                        meta = (bool(parts.get(3)), parts.get(5, 0), parts.get(6, 0), bool(parts.get(10)))
                        table_names.append((parts.get(1, b""), meta))
                        table, data = len(table_names) - 1, parts.get(7, b"")
                        if parts.get(9):
                            data = bytes(cramjam.snappy.decompress_raw(data))
                    else:
                        table, data = parts.get(1, 0), parts.get(3, b"")
                    name, meta = table_names[table]
                    if name == b"instancebaseline":
                        for index, key, value in rpg_replay._table_entries_keyed(data, parts.get(2, 0), meta):
                            if key is not None:
                                baseline_keys[index] = int(key)
                            if value is not None and index in baseline_keys:
                                baselines[baseline_keys[index]] = value
                    continue
                parts = {number: value for number, _, value in rpg_replay._fields(message)}
                r = _Reader(parts.get(7, b""))
                # The data size in bits of each entry that has data (not of deletions; serialized_entities, seen
                # 2026-12), so other entities are skipped instead of decoded.
                sizes = iter(_packed(parts[13])) if 13 in parts else None
                index = -1
                for _ in range(parts.get(2, 0)):
                    index += r.ubitvar() + 1
                    action = r.read(2)
                    if action & 1:
                        if action & 2:
                            entities.pop(index, None)
                        continue
                    if action & 2:
                        class_id = r.read(class_bits)
                        r.read(17)
                        r.varuint()
                        entities[index] = classes[class_id]
                    wanted = {names: None} if entities[index] == class_name else None
                    start, size = r.pos, next(sizes) if sizes else None
                    if wanted is None and size is not None:
                        r.pos += size
                        continue
                    serializer = serializers[entities[index]]
                    if action & 2 and class_id in baselines:
                        _read_fields(_Reader(baselines[class_id]), serializer, wanted)
                    _read_fields(r, serializer, wanted)
                    if size is not None and r.pos - start != size:
                        raise ValueError(f"{entities[index]} at tick {tick}: read {r.pos - start} bits of {size}")
                    if wanted and wanted[names] is not None:
                        yield tick, wanted[names]
                        if until and until(tick, wanted[names]):
                            return
                if r.size - r.pos >= 8:
                    raise ValueError(f"entity data left over at tick {tick}: {r.size - r.pos} bits")


GAME_RULES = "CDOTAGamerulesProxy"
DIFFICULTY = ("m_pGameRules", "m_nCustomGameDifficulty")


def ascension_level(path: Path) -> int | None:
    """The run's difficulty as the summary's ascension_level counts it (0 the lowest, 4 木偶王), or None if the replay
    never sends it. The game rules hold it one higher: checked 2026-12-16 on 12 replays with a summary, levels 0 and
    3-13, it was ascension_level + 1 in every one. It is sent once, at the start."""
    value = None
    for _, value in entity_values(rpg_replay.read_demo(path), GAME_RULES, DIFFICULTY):
        pass
    return None if value is None else value - 1
