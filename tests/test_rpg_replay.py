import bz2
import struct
from pathlib import Path

from rpg_replay import LIFE, TOME, bonus_rounds, extract_summary


def varint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    return bytes(out + bytes([value]))


def field(number: int, payload: bytes | int) -> bytes:
    if isinstance(payload, int):
        return varint(number << 3) + varint(payload)
    return varint(number << 3 | 2) + varint(len(payload)) + payload


def kv_table(name: str, items: dict) -> bytes:
    out = b"\x00" + name.encode() + b"\0"
    for key, value in items.items():
        if isinstance(value, dict):
            out += kv_table(key, value)
        elif isinstance(value, str):
            out += b"\x01" + key.encode() + b"\0" + value.encode() + b"\0"
        else:
            out += b"\x02" + key.encode() + b"\0" + struct.pack("<i", value)
    return out + b"\x08"


class BitWriter:
    def __init__(self) -> None:
        self.value = self.size = 0

    def write(self, value: int, count: int) -> None:
        self.value |= value << self.size
        self.size += count

    def message(self, kind: int, body: bytes) -> None:
        # ubitvar: 4 low bits plus a 2-bit width tag, then the rest (8 more bits here).
        self.write((kind & 15) | 0x20, 6)
        self.write(kind >> 4, 8)
        for byte in varint(len(body)) + body:
            self.write(byte, 8)

    def bytes(self) -> bytes:
        return self.value.to_bytes((self.size + 7) // 8 + 1, "little")


SUMMARY = {"won_game": 1, "ascension_level": 2,
           "round_list": {"1": {"encounter_name": "combat_1_cosmic_horrors", "stars_earned": 3}},
           "player_list": {"0": {"boss_damage": 135036, "item_list": {"1": {"name": "item_cyclone", "souvenir": 0}}}},
           "accolade_list": {"1": {"accolade": "most_boss_damage", "player_id": 0}}}


def fake_replay(path: Path, summary: dict | None = SUMMARY) -> Path:
    """A bzip2 demo whose one packet holds a chat-like message (type 40) and, at a misaligned bit offset, the summary."""
    bits = BitWriter()
    bits.message(40, b"\x0a\x03abc")
    if summary is not None:
        blob = b"VBKV\0\0\0\0" + kv_table("dark_carnival_event_metadata", summary) + b"\x08"
        bits.message(557, field(1, 3) + field(2, 9126160845) + field(3, field(5, blob)))
    packet = field(3, bits.bytes())
    demo = b"PBDEMS2\0" + b"\0" * 8 + varint(7) + varint(100) + varint(len(packet)) + packet + varint(0) + varint(0) + varint(0)
    path.write_bytes(bz2.compress(demo))
    return path


def test_summary_is_read_from_the_end_of_game_message_with_lists_as_arrays(tmp_path: Path) -> None:
    summary = extract_summary(fake_replay(tmp_path / "1.dem.bz2"))
    assert summary == {
        "won_game": 1, "ascension_level": 2,
        "round_list": [{"encounter_name": "combat_1_cosmic_horrors", "stars_earned": 3}],
        "accolade_list": [{"accolade": "most_boss_damage", "player_id": 0}],
        # Player IDs start at 0, so the player table stays keyed by ID while its own lists become arrays.
        "player_list": {"0": {"boss_damage": 135036, "item_list": [{"name": "item_cyclone", "souvenir": 0}]}},
    }


def test_replay_without_the_summary_gives_none(tmp_path: Path) -> None:
    assert extract_summary(fake_replay(tmp_path / "2.dem.bz2", summary=None)) is None


def test_mini_game_pickups_go_to_their_player_within_the_round() -> None:
    summary = {"round_list": [{"encounter_name": "combat_1_bubble_frogs"}, {"encounter_name": "bonus_player_battle"},
                              {"encounter_name": "bonus_hero_cannonball"}]}
    notes = [(100, {"notification_type": 3, "round_summary": {"round_number": 1}}),
             (150, {"notification_type": 0}), (200, {"notification_type": 3, "round_summary": {"gold_earned": 900}}),
             (250, {"notification_type": 0}), (300, {"notification_type": 3, "round_summary": {"gold_earned": 0}})]
    # Player 0 (steam 70) is controller 2 with hero 9; player 1 (steam 71) is controller 1 and is seen only by hero 8.
    steam_ids, controllers = [70, 71], {1: 70, 0: 71}
    gold = [(90, 2, 9, 500),  # the combat round's gold is not the mini-game's
            (120, 2, 9, 50),  # before the mini-game starts
            (160, 2, 9, 400), (170, 1, 8, 100), (180, None, 8, 400)]
    combat = [(210, TOME, 0, 5),  # between the rounds
              (260, TOME, 1, 3), (270, LIFE, 1, 0), (280, TOME, 0, 2)]
    assert bonus_rounds(summary=summary, notes=notes, gold=gold, combat=combat, controllers=controllers,
                        steam_ids=steam_ids) == [
        {"round": 2, "encounter_name": "bonus_player_battle", "gold": 900,
         "players": {"0": {"gold": 400, "tomes": 0, "lives": 0}, "1": {"gold": 500, "tomes": 0, "lives": 0}}},
        {"round": 3, "encounter_name": "bonus_hero_cannonball", "gold": 0,
         "players": {"0": {"gold": None, "tomes": 2, "lives": 0}, "1": {"gold": None, "tomes": 3, "lives": 1}}},
    ]
    # Notifications that do not line up with the summary give nothing rather than wrong rounds.
    assert bonus_rounds(summary=summary, notes=notes[1:], gold=gold, combat=combat, controllers=controllers,
                        steam_ids=steam_ids) == []
