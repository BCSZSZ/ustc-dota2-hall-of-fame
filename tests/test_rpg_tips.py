import rpg_tips
from rpg_stats import affix_name, read_localization

LOCALIZATION = r"""
"lang"
{
	"Tokens"
	{
		"dota_ability_variable_damage"				"攻击力"					// $damage
		"DOTA_Tooltip_Ability_item_dark_carnival_relic_pyrebrand"			"焚火烙印"
		"DOTA_Tooltip_ability_item_dark_carnival_relic_pyrebrand_Description"	"强攻会提供%max_health_regen_pct%%%最大生命值恢复，灼烧%burn_radius%距离内的敌人。<br><br>%unknown%"
		"DOTA_Tooltip_Ability_item_dark_carnival_relic_pyrebrand_max_health_regen_pct"	"%最大生命值恢复："
		"DOTA_Tooltip_ability_item_dc_blade"				"刃"
		"DOTA_Tooltip_ability_item_dc_blade_Description"	"<h1>被动：必然打击</h1>造成%certain_strike_damage%点额外伤害。"
		"DOTA_Tooltip_ability_item_dc_blade_bonus_attack_damage"	"+$damage"
		"DOTA_Tooltip_ability_sniper_take_aim_dc"			"瞄准"
		"DOTA_Tooltip_ability_sniper_take_aim_dc_Description"	"增加攻击距离。"
		"DOTA_Tooltip_ability_sniper_take_aim_dc_duration"	"持续时间："
		"DOTA_Tooltip_Ability_item_dark_carnival_affix_item_stat_bonus"	"物品基础属性"
		"DOTA_Tooltip_ability_item_dark_carnival_affix_item_stat_bonus_Description"	"<h1>使用：镶嵌</h1>把这个强化拖到有空镶孔的物品上，使该物品的属性提升%item_stat_bonus_pct%%%。"
		"DarkCarnival_Eldritch_eldritch_augment_attack_speed_Description"	"攻击速度：<span class='GameplayValues'>-{d:MODIFIER_PROPERTY_ATTACKSPEED_BONUS_CONSTANT}</span>"
	}
}
"""

KV = """
"DOTAAbilities"
{
	// a comment
	"item_dark_carnival_relic_pyrebrand"
	{
		"MaxLevel"						"1"
		"AbilityValues"
		{
			"burn_radius"
			{
				"value"						"600"
				"affected_by_aoe_increase"	"1"
			}
			"max_health_regen_pct"		"1"
		}
	}
	"item_dc_blade"
	{
		"AbilityCooldown"				"10"
		"AbilityValues"
		{
			"bonus_attack_damage"		"20 30 40"
			"certain_strike_damage"		"50"
		}
	}
	"item_dark_carnival_affix_sniper_take_aim_duration"
	{
		"AbilityValues"
		{
			"sniper_take_aim_dc"
			{
				"duration"					"1 2 3 4"
				"duration_end"				"1 2 3 4"
				"AbilityCooldown"			"8 12 16 20"
			}
		}
	}
	"item_dark_carnival_affix_item_stat_bonus"
	{
		"AbilityValues"
		{
			"item_stat_bonus_pct"				"25 50 75 100"
		}
	}
	"item_dark_carnival_affix_eldritch_attack_speed"
	{
		"EldritchModifier"				"eldritch_augment_attack_speed"
	}
}
"""

MODIFIERS = """
{
	eldritch_augment_attack_speed =
	{
		m_mapModifierFunctions =
		{
			MODIFIER_PROPERTY_ATTACKSPEED_BONUS_CONSTANT = -5.0
		}
		m_mapModifierFunctionsPerRarity =
		{
			MODIFIER_PROPERTY_ATTACKSPEED_BONUS_CONSTANT = -5.0
		}
	}
}
"""


def tips():
    table = read_localization([LOCALIZATION])
    blocks = rpg_tips.kv_blocks([KV])
    keys = {"item": {"item_dc_blade"}, "souvenir": {"item_dark_carnival_relic_pyrebrand"},
            "affix": {"item_dark_carnival_affix_sniper_take_aim_duration", "item_dark_carnival_affix_item_stat_bonus",
                      "item_dark_carnival_affix_eldritch_attack_speed", "item_dark_carnival_affix_unknown"}}
    return rpg_tips.build_tips(table, blocks, rpg_tips.parse_modifiers(MODIFIERS), keys)


def test_a_pair_followed_by_a_comment_is_read() -> None:
    assert read_localization([LOCALIZATION])["dota_ability_variable_damage"] == "攻击力"


def test_items_and_souvenirs_get_their_stats_and_description_with_the_numbers_filled_in() -> None:
    result = tips()
    assert result["souvenir"]["item_dark_carnival_relic_pyrebrand"] == [
        ["v", "最大生命值恢复", "1%"],
        ["p", "强攻会提供1%最大生命值恢复，灼烧600距离内的敌人。"],
        ["p", "?"],
    ]
    # A number that differs by item level shows every level; a cooldown without a stat line is not a line.
    assert result["item"]["item_dc_blade"] == [
        ["v", "攻击力", "+⟦20/30/40⟧"], ["h", "被动：必然打击"], ["p", "造成50点额外伤害。"]]


def test_an_enchantment_shows_what_it_adds_per_level_and_drops_values_without_a_label() -> None:
    result = tips()["affix"]
    assert result["item_dark_carnival_affix_sniper_take_aim_duration"] == [
        ["h", "瞄准"], ["v", "持续时间", "⟦+1/+2/+3/+4⟧"], ["v", "冷却时间", "-⟦8/12/16/20⟧%"]]
    # The "put it on an item" part is left out.
    assert result["item_dark_carnival_affix_item_stat_bonus"] == [["p", "使该物品的属性提升⟦25/50/75/100⟧%。"]]
    assert "item_dark_carnival_affix_unknown" not in result


def test_an_eldritch_cost_grows_with_the_enchantment_level() -> None:
    assert tips()["affix"]["item_dark_carnival_affix_eldritch_attack_speed"] == [["p", "攻击速度：-⟦5/10/15/20/25⟧"]]


def test_an_enchantment_whose_words_lead_nowhere_is_named_from_what_it_changes() -> None:
    table = read_localization([LOCALIZATION])
    targets = rpg_tips.affix_targets(rpg_tips.kv_blocks([KV.replace("affix_sniper_take_aim_duration", "affix_snipr_aim")]))
    assert affix_name(table, "item_dark_carnival_affix_snipr_aim") is None
    assert affix_name(table, "item_dark_carnival_affix_snipr_aim", targets) == "瞄准 · 持续时间/冷却时间"
