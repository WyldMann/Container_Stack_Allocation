"use strict";
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {test} = require("node:test");
const vm = require("node:vm");
const source = readFileSync(join(__dirname, "../stacking_ui/static/app.js"), "utf8");
function functionSource(name) {
  const start = source.indexOf("function " + name + "(");
  const next = source.indexOf("\nfunction ", start + 1);
  return source.slice(start, next < 0 ? source.length : next);
}
class Element {
  constructor() {
    this.attributes = new Map(); this.children = []; this.dataset = {}; this.nodes = new Map();
    this.classes = new Set(); this.classList = {add: name => this.classes.add(name)};
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  append(...children) { this.children.push(...children); }
  addEventListener(name, callback) {
    this.listeners ??= new Map();
    const previous = this.listeners.get(name);
    this.listeners.set(name, previous ? () => { previous(); callback(); } : callback);
  }
  querySelectorAll() { return []; }
  cloneNode() { return new Element(); }
  dispatchEvent(event) { this.listeners?.get(event.type)?.(event); return true; }
  setCustomValidity(message) { this.validationMessage = message; }
  querySelector(selector) {
    if (!this.nodes.has(selector)) this.nodes.set(selector, new Element());
    return this.nodes.get(selector);
  }
  replaceChildren(...children) { this.children = children; }
}
const context = vm.createContext({Event: class { constructor(type) { this.type = type; } }, document: {createElementNS: () => new Element()}});
vm.runInContext([
  "const inboundMaxShiftsPath = 'feasibility.inbound_max_shifts';",
  "const reachStackerSideAccessPath = 'feasibility.reach_stacker_20ft_side_access';",
  source.slice(source.indexOf("const reachStackerHeightSettings"), source.indexOf("const tomlInteger")),
  source.slice(source.indexOf("const tomlInteger"), source.indexOf("const ruleModeChoices")),
  source.slice(source.indexOf("const tomlKey ="), source.indexOf("let files =")),
  "const accessOptionAliases = new Map();",
  ...["tomlValueEnd", "tomlParts", "readInlinePlacementOptions", "migrateLegacyReachToml", "drawReachHeight", "addIntegerFeasibilitySettings", "equipmentReachDiagram", "syncReachHeightRanges"].map(functionSource)
].join("\n"), context);

test("legacy table, dotted and inline reach settings migrate to explicit x/y/z", () => {
  for (const [input, expected] of [
    ["[feasibility]\nreach_stacker_jump_max_target_height = 4\nreach_stacker_jump_max_height_difference = 1 # old\n",
     "[feasibility]\nreach_stacker_jump_max_target_height = 5\nreach_stacker_jump_max_intervening_height = 4\nreach_stacker_jump_placement_offset = -1 # old\n"],
    ["feasibility = { reach_stacker_jump_max_height_difference = 0x2 }\n",
     "feasibility = { reach_stacker_jump_max_intervening_height = 4,  reach_stacker_jump_placement_offset = -2,  reach_stacker_jump_max_target_height = 5 }\n"],
    ["feasibility.reach_stacker_jump_max_target_height = 0x3\nfeasibility.reach_stacker_jump_max_height_difference = 0\n",
     "feasibility.reach_stacker_jump_max_target_height = 4\nfeasibility.reach_stacker_jump_max_intervening_height = 3\nfeasibility.reach_stacker_jump_placement_offset = 0\n"]
  ]) {
    assert.equal(context.migrateLegacyReachToml(input), expected);
    assert.equal(context.migrateLegacyReachToml(expected), expected);
  }
  const fresh = "[feasibility]\nreach_stacker_jump_max_intervening_height = 3\nreach_stacker_jump_max_target_height = 5\nreach_stacker_jump_placement_offset = -1\n";
  assert.equal(context.migrateLegacyReachToml(fresh), fresh);
});

test("diagram shades placement 3-5 and pickup 4-5 over a three-tier stack", () => {
  for (const [operation, z, expected] of [["placement", -1n, 3], ["pickup", 0n, 2], ["placement", -3n, 5]]) {
    const svg = new Element(); svg.dataset.reachHeight = operation;
    context.drawReachHeight(svg, {x: 3n, y: 5n, z});
    const target = svg.querySelector('[data-reach-stack="target"]').children;
    assert.equal(target.length, 5);
    assert.equal(target.filter(tier => tier.classes.has("reach-height-target")).length, expected);
    assert.equal(svg.querySelector('[data-reach-stack="intervening"]').children.length, 3);
  }
});

test("diagram handles disabled reach and abbreviated large limits", () => {
  for (const [x, y, z] of [[0n, 5n, -1n], [3n, 0n, -1n], [12n, 5n, -2n]]) {
    const svg = new Element(); svg.dataset.reachHeight = "placement";
    context.drawReachHeight(svg, {x, y, z});
    assert.equal(svg.querySelector('[data-reach-stack="target"]').children.filter(tier => tier.classes.has("reach-height-target")).length, 0);
    assert.ok(!svg.attributes.get("viewBox").includes("NaN"));
    assert.equal(svg.querySelector('[data-reach-limit="offset"]').textContent, "z = " + z);
  }
});


test("signed z input rejects positive, fractional and empty edits without changing saved value", () => {
  context.el = () => new Element();
  context.addPlacementOption = (rows, path, row, input) => { rows.set(path, input); return new Element(); };
  context.updateTomlSave = context.changed = () => {};
  const rows = new Map(); const fields = [];
  context.addIntegerFeasibilitySettings(rows, fields, new Map(), {start: 0, prefix: "", suffix: "\n", qualified: false});
  const z = rows.get("feasibility.reach_stacker_jump_placement_offset");
  assert.equal(z.value, "-1"); assert.equal(z.max, "0");
  z.value = "-3"; z.listeners.get("input")();
  assert.equal(z.dataset.currentValue, "-3");
  for (const invalid of ["1", "-1.5", ""]) {
    z.value = invalid; z.listeners.get("input")();
    assert.equal(z.getAttribute("aria-invalid"), "true");
    assert.equal(z.dataset.currentValue, "-3");
  }
  z.value = "0"; z.listeners.get("input")();
  assert.equal(z.dataset.currentValue, "0");
  assert.equal(z.getAttribute("aria-invalid"), "false");
  const x = rows.get("feasibility.reach_stacker_jump_max_intervening_height");
  x.value = "-1"; x.listeners.get("input")();
  assert.equal(x.getAttribute("aria-invalid"), "true");
  assert.equal(x.dataset.currentValue, "3");
});


test("mounted diagram redraws on x/y/z input after its template fragment has emptied", () => {
  const rows = new Map();
  context.el = () => new Element();
  context.addPlacementOption = (rows, path, row, input) => {
    const option = new Element(); option.nodes.set("input", input); rows.set(path, [option]); return option;
  };
  context.updateTomlSave = context.changed = () => {};
  context.addIntegerFeasibilitySettings(rows, [], new Map(), {start: 0, prefix: "", suffix: "\n", qualified: false});
  rows.set("feasibility.reach_stacker_20ft_side_access", [new Element()]);
  const fragment = new Element();
  const placement = fragment.querySelector('[data-reach-height="placement"]');
  const pickup = fragment.querySelector('[data-reach-height="pickup"]');
  placement.dataset.reachHeight = "placement"; pickup.dataset.reachHeight = "pickup";
  const abbreviated = fragment.querySelector("[data-reach-height-abbreviated]");
  context.$ = () => ({content: {cloneNode: () => fragment}});
  context.equipmentReachDiagram(rows);
  // Appending a DocumentFragment transfers its children into the live page.
  // Queries on the now-empty fragment no longer find the mounted elements.
  fragment.querySelector = () => null;
  const shaded = svg => svg.querySelector('[data-reach-stack="target"]').children
    .filter(tier => tier.classes.has("reach-height-target")).length;
  function edit(key, value) {
    const input = rows.get("feasibility.reach_stacker_jump_" + key)[0].querySelector("input");
    input.value = value; input.listeners.get("input")();
  }
  assert.equal(shaded(placement), 3); assert.equal(shaded(pickup), 2);
  edit("max_intervening_height", "2");
  assert.equal(shaded(placement), 4); assert.equal(shaded(pickup), 3);
  edit("max_target_height", "6");
  assert.equal(shaded(placement), 5); assert.equal(shaded(pickup), 4);
  edit("placement_offset", "0");
  assert.equal(shaded(placement), 4); assert.equal(shaded(pickup), 4);
  edit("placement_offset", "1");
  assert.equal(shaded(placement), 4);
  edit("max_intervening_height", "12");
  const xInput = rows.get("feasibility.reach_stacker_jump_max_intervening_height")[0].querySelector("input");
  assert.equal(xInput.getAttribute("aria-invalid"), "true");
  xInput.listeners.get("blur")();
  assert.equal(xInput.value, "5");
  assert.equal(placement.querySelector('[data-reach-limit="intervening"]').textContent, "x = 5");
  assert.equal(abbreviated.hidden, true);
});


test("linked x/y/z bounds clamp committed edits and keep diagram and TOML consistent", () => {
  const rows = new Map(); const fields = [];
  context.el = () => new Element();
  context.addPlacementOption = (rows, path, row, input) => { rows.set(path, input); return new Element(); };
  context.addIntegerFeasibilitySettings(rows, fields, new Map(), {start: 0, prefix: "", suffix: "\n", qualified: false});
  const x = rows.get("feasibility.reach_stacker_jump_max_intervening_height");
  const y = rows.get("feasibility.reach_stacker_jump_max_target_height");
  const z = rows.get("feasibility.reach_stacker_jump_placement_offset");
  const sync = () => context.syncReachHeightRanges([x, y, z]);
  for (const input of [x, y, z]) input.addEventListener("input", sync);
  sync();
  assert.equal(x.max, "4"); assert.equal(y.min, "4"); assert.equal(z.min, "-3");
  y.value = "3"; y.listeners.get("input")();
  assert.equal(y.getAttribute("aria-invalid"), "true");
  y.listeners.get("change")();
  assert.equal(y.value, "4"); assert.equal(y.dataset.currentValue, "4");
  z.value = "-3"; z.listeners.get("input")();
  x.value = "1"; x.listeners.get("input")();
  assert.equal(y.min, "2"); assert.equal(z.min, "-1");
  assert.equal(z.value, "-1"); assert.equal(z.dataset.currentValue, "-1");
  assert.ok(fields.some(field => field.format() === "reach_stacker_jump_placement_offset = -1\n") === false);
  z.value = "-20"; z.listeners.get("input")(); z.listeners.get("blur")();
  assert.equal(z.value, "-1");
  x.value = "0"; x.listeners.get("input")();
  assert.equal(z.min, "0"); assert.equal(z.value, "0"); assert.equal(y.min, "1");
  assert.ok(fields.some(field => field.format() === "reach_stacker_jump_placement_offset = 0\n"));
});
