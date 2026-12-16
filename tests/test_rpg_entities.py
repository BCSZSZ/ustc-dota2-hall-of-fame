import bz2
import struct
from pathlib import Path

import pytest

import rpg_entities
from rpg import read_replay
from test_rpg_replay import field, varint


class Bits:
    def __init__(self) -> None:
        self.value = self.size = 0

    def write(self, value: int, count: int) -> "Bits":
        self.value |= value << self.size
        self.size += count
        return self

    def op(self, index: int) -> "Bits":
        """The Huffman code of a field path operation, as the reader walks the tree."""
        def find(node, code):
            if not isinstance(node, tuple):
                return code if node == index else None
            return find(node[0], code + [0]) or find(node[1], code + [1])
        for bit in find(rpg_entities._TREE, []):
            self.write(bit, 1)
        return self

    def bytes(self) -> bytes:
        return self.value.to_bytes((self.size + 7) // 8, "little")


PLUS_ONE, PUSH_ZERO, FINISH = 0, 5, len(rpg_entities._OPS) - 1
SYMBOLS = ["CDOTAGamerulesProxy", "m_pGameRules", "CDOTAGameRules*", "CDOTAGameRules", "m_nCustomGameDifficulty",
           "int32", "COther", "m_flX", "float32"]


def send_tables() -> bytes:
    fields = [field(1, 2) + field(2, 1) + field(7, 3) + field(8, 0),  # m_pGameRules: CDOTAGameRules*
              field(1, 5) + field(2, 4),  # m_nCustomGameDifficulty: int32
              field(1, 8) + field(2, 7)]  # COther's m_flX: float32
    serializers = [field(1, 3) + field(2, 0) + field(3, 1), field(1, 0) + field(2, 0) + field(3, 0),
                   field(1, 6) + field(2, 0) + field(3, 2)]
    message = (b"".join(field(1, s) for s in serializers) + b"".join(field(2, s.encode()) for s in SYMBOLS)
               + b"".join(field(3, f) for f in fields))
    return field(1, varint(len(message)) + message)


def entities(difficulty: int, *, size_error: int = 0) -> bytes:
    """Entity 0 (COther, 40 bits of data that are only skipped) and entity 1 (the game rules proxy)."""
    data = Bits()
    data.write(0, 6).write(2, 2).write(1, 2).write(0, 17).write(0, 8)  # index 0, create, class 1, serial, varuint
    data.write(0xDEADBEEF12, 40)
    data.write(0, 6).write(2, 2).write(0, 2).write(0, 17).write(0, 8)  # index 1, create, class 0
    start = data.size
    data.op(PLUS_ONE).op(PUSH_ZERO).op(FINISH)  # paths (0,) and (0, 0)
    data.write(1, 1)  # the m_pGameRules pointer is set
    data.write(difficulty * 2, 8)  # zigzag varint
    sizes = varint(40) + varint(data.size - start + size_error)
    return field(2, 2) + field(7, data.bytes()) + field(13, sizes)


def entity_demo(path: Path, difficulty: int = 5, **options) -> Path:
    classes = field(1, field(1, 0) + field(2, b"CDOTAGamerulesProxy")) + field(1, field(1, 1) + field(2, b"COther"))
    message = entities(difficulty, **options)
    bits = Bits()
    bits.write((55 & 15) | 0x20, 6).write(55 >> 4, 8)
    for byte in varint(len(message)) + message:
        bits.write(byte, 8)
    packet = field(3, bits.bytes())
    commands = [(4, send_tables()), (5, classes), (7, packet)]
    demo = b"PBDEMS2\0" + b"\0" * 8 + b"".join(varint(c) + varint(2) + varint(len(b)) + b for c, b in commands)
    path.write_bytes(bz2.compress(demo + varint(0) + varint(0) + varint(0)))
    return path


def test_difficulty_is_read_from_the_game_rules_one_above_the_summary_level(tmp_path: Path) -> None:
    assert rpg_entities.ascension_level(entity_demo(tmp_path / "a.dem.bz2", difficulty=5)) == 4


def test_a_replay_without_a_summary_gets_its_level_from_the_entities(tmp_path: Path) -> None:
    run = read_replay(entity_demo(tmp_path / "a.dem.bz2", difficulty=1))
    assert (run["summary"], run["level"]) == (None, 0)


def test_data_that_does_not_fill_its_stated_size_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        rpg_entities.ascension_level(entity_demo(tmp_path / "a.dem.bz2", size_error=3))


def test_a_quantized_float_from_zero_drops_its_round_down_bit() -> None:
    # As in CBodyComponent's m_vecX: 13 bits, round down, 0 to 256; the engine sends no round-down flag bit.
    decode = rpg_entities._quantized(13, 1, None, 256.0)
    reader = rpg_entities._Reader((4096).to_bytes(4, "little"))
    assert decode(reader) == pytest.approx(128, abs=0.05)
    assert reader.pos == 13


def test_float32_reads_32_bits() -> None:
    reader = rpg_entities._Reader(struct.pack("<f", 1.0))
    assert reader.float32() == 1.0
