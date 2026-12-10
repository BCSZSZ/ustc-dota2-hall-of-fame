import assert from "node:assert/strict";
import test from "node:test";

const { atLevel } = await import("../site/rpg/rpg-core.js?v=3");

test("an enchantment's tip shows the number for its level, the last one past the end", () => {
  assert.equal(atLevel("+⟦0/0/0/1⟧ 次充能", 4), "+1 次充能");
  assert.equal(atLevel("⟦+5/+10/+15/+20⟧ 与 ⟦1/2⟧", 1), "+5 与 1");
  assert.equal(atLevel("攻击速度：-⟦5/10/15/20/25⟧", 5), "攻击速度：-25");
  assert.equal(atLevel("⟦25/50/75/100⟧%", 5), "100%");
});

test("without a level every number shows", () => {
  assert.equal(atLevel("+⟦20/30/40⟧", null), "+20/30/40");
  assert.equal(atLevel("600", null), "600");
});
