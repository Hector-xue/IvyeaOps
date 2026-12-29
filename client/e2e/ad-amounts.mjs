// node e2e/ad-amounts.mjs
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import ts from "typescript";

const source = await readFile(new URL("../src/pages/workbench/commerce/adAmounts.ts", import.meta.url), "utf8");
const code = ts.transpile(source, {module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020});
const {ruleAmount, spendChange} = await import("data:text/javascript," + encodeURIComponent(code));
assert.equal(ruleAmount(0, null), "待核实");
assert.equal(ruleAmount(null, "USD"), "待核实");
assert.match(ruleAmount(0, "CAD"), /^CAD\s*0\.00$/);
assert.match(ruleAmount(.004, "GBP"), /^< GBP\s*0\.01$/);
assert.match(ruleAmount(42, "JPY"), /^JPY\s*42$/);
assert.match(spendChange(null, null), /无法汇总/);
assert.match(spendChange(0, "USD"), /持平 USD\s*0\.00/);
assert.match(spendChange(-12, "CNY"), /增加 CNY\s*12\.00/);
assert.match(spendChange(2, "USD"), /减少 USD\s*2\.00/);
console.log("ad amounts ok");
