"use strict";

const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const {existsSync} = require("node:fs");
const {homedir} = require("node:os");
const path = require("node:path");
const {test} = require("node:test");
const {pathToFileURL} = require("node:url");
const {startWorker} = require("../stacking_ui/browser.cjs");

const root = path.resolve(__dirname, "..");
const bundledNode = path.join(homedir(), ".cache", "codex-runtimes", "codex-primary-runtime", "dependencies", "node");
const {chromium} = require(require.resolve("playwright-core", {paths: [root, bundledNode]}));
const localPython = process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python";
const python = process.env.STACKING_TEST_PYTHON ??
  (existsSync(path.join(root, localPython)) ? path.join(root, localPython) : "python");

function scenarioDraft(count, {firstId = "", firstSize = "20", firstCondition = "", equipmentChoices = "", invalidPosition = 0,
  shiftTarget = false, twoShiftTargets = false, firstWeight = "", inboundShift = false, bufferEquipment = ""}) {
  return JSON.parse(execFileSync(python, ["-B", "-c", [
    "import json, sys",
    "from tests.test_stacking_scenario import ScenarioTests",
    "scenario = ScenarioTests()",
    "scenario.setUp()",
    "scenario.rows['inbound_containers'] = [dict(container_id=f'NEW{i:02d}', container_size='20')",
    "    for i in range(1, int(sys.argv[1]) + 1)]",
    "if sys.argv[2]: scenario.rows['inbound_containers'][0]['container_id'] = sys.argv[2]",
    "if sys.argv[9]: scenario.rows['inbound_containers'][0]['weight'] = sys.argv[9]",
    "if scenario.rows['inbound_containers']: scenario.rows['inbound_containers'][0]['container_size'] = sys.argv[4]",
    "if sys.argv[5]: scenario.rows['inbound_containers'][0]['container_condition'] = sys.argv[5]",
    "if int(sys.argv[6]): scenario.rows['inbound_containers'][int(sys.argv[6]) - 1]['container_id'] = 'OLD'",
    "if sys.argv[3]:",
    "    scenario.rows['yard_blocks'].append(scenario.rows['yard_blocks'][0] |",
    "        dict(block_id='11', block_code='B', pos_x='10'))",
    "    equipment = [('SL1', 'SL', 'A'), ('RS1', 'RS', 'A')]",
    "    if sys.argv[3] in ('open', 'target_pickup'): equipment.append(('RTG2', 'RTG', 'B'))",
    "    for code, kind, block in equipment:",
    "        scenario.rows['master_equipment'].append(dict(equipment_code=code, equipment_type=kind))",
    "        scenario.rows['equipment_history'].append(scenario.rows['equipment_history'][0] |",
    "            dict(equipment_code=code, block_code=block))",
    "    if sys.argv[3] == 'relocation':",
    "        scenario.rows['yard_blocks'][-1].update(row_count='3', slot_count='2')",
    "        scenario.rows['master_equipment'].append(dict(equipment_code='SPARE', equipment_type='SL', branch_id='JKT74'))",
    "    if sys.argv[3] == 'blocked':",
    "        scenario.rows['existing_containers'].append(scenario.rows['existing_containers'][0] |",
    "            dict(container_id='OBSTACLE', block_code='B', row_no='2', slot_no='2'))",
    "        scenario.rows['block_settings'] = [dict(block_id='11', above='false', below='true',",
    "            left='true', right='false')]",
    "    if sys.argv[3] == 'target_pickup':",
    "        target = scenario.rows['existing_containers'][0]",
    "        target['row_no'] = '2'",
    "        scenario.rows['existing_containers'].append(target | dict(container_id='APPROACH', row_no='1'))",
    "        scenario.rows['block_settings'] = [dict(block_id='10', above='true', below='false', left='false', right='false')]",
    "if sys.argv[7] == 'true':",
    "    target = scenario.rows['existing_containers'][0]",
    "    target.update(container_size='40', slot_no='2')",
    "    scenario.rows['existing_containers'].extend([target | dict(container_id='LOWER', tier_no='2'),",
    "                                                   target | dict(container_id='UPPER', tier_no='3')])",
    "    if sys.argv[3] == 'open':",
    "        scenario.rows['block_settings'] = [dict(block_id='11', above='true', below='true', left='true', right='true',",
    "                                               block_priority_multiplier='5')]",
    "    if sys.argv[3] == 'shift_unreachable':",
    "        scenario.rows['yard_blocks'][0]['row_count'] = '1'",
    "        scenario.rows['block_settings'] = [dict(block_id='10', above='false', below='false', left='true', right='false')]",
    "    if sys.argv[8] == 'true':",
    "        scenario.rows['existing_containers'].extend([target | dict(container_id='OTHER', block_code='B'),",
    "            target | dict(container_id='OTHER-UP', block_code='B', tier_no='2')])",
    "if sys.argv[10] == 'true':",
    "    scenario.inbound_shift_fixture(((18000, 12000), (26000, 22000), (24000,)), 28000, 2, size='40')",
    "if sys.argv[11]:",
    "    scenario.rows['yard_blocks'][0].update(row_count='1', slot_count='2')",
    "    if sys.argv[11] != 'RTG': scenario.set_shift_loader(sys.argv[11])",
    "scenario.write_files()",
    "print(json.dumps(scenario.payload | {'version': 1, 'file_source': 'upload'}))"
  ].join("\n"), String(count), firstId, equipmentChoices, firstSize, firstCondition, String(invalidPosition),
  String(shiftTarget), String(twoShiftTargets), firstWeight, String(inboundShift), bufferEquipment],
  {cwd: root, encoding: "utf8"}));
}

async function openPreview(t, count, viewport = {width: 1200, height: 900}, fixture = {}) {
  const draft = scenarioDraft(count, fixture);
  const browser = await chromium.launch({channel: "msedge", headless: true});
  t.after(() => browser.close());
  const worker = startWorker(python);
  t.after(() => worker.close());
  const page = await browser.newPage({offline: true, locale: "en-US", viewport});
  page.setDefaultTimeout(10000);
  const pageErrors = [];
  page.on("pageerror", error => pageErrors.push(error.message));
  t.after(() => assert.deepEqual(pageErrors, []));

  await page.exposeFunction("generateStackingPreview", input => worker.request({op: "preview", draft: {
    ...draft, config_toml: input.config_toml
  }}));
  for (const [method, op] of [
    ["suggestStackingAssignment", "suggest"],
    ["getStackingManualEquipment", "manual_equipment"],
    ["getStackingEquipmentLocation", "equipment_location"],
    ["updateStackingEquipmentScope", "update_equipment_scope"],
    ["relocateStackingEquipment", "relocate_equipment"],
    ["getStackingContainerPickupAccess", "container_pickup_access"],
    ["getStackingContainerShiftPlan", "container_shift_plan"],
    ["getStackingContainerShiftClearance", "container_shift_clearance"],
    ["stageStackingContainerShiftPlan", "stage_container_shift_plan"],
    ["stepStackingSimulation", "step"],
    ["addStackingQueueRow", "add_queue_row"],
    ["editStackingQueueRow", "edit_queue_row"],
    ["reorderStackingQueue", "reorder_queue"],
    ["deleteStackingQueueRow", "delete_queue_row"],
    ["updateStackingBlockAccess", "update_block_access"],
    ["updateStackingBlockStart", "update_block_stacking_start"],
    ["updateStackingBlockPriorityMultiplier", "update_block_priority_multiplier"],
    ["addStackingDummy", "add_stack_dummy"],
    ["removeStackingTop", "remove_stack_top"],
    ["queueStackingContainerMove", "queue_container_move"],
    ["removeStackingSlot", "remove_stack_slot"]
  ]) {
    await page.exposeFunction(method, request => {
      fixture.onRequest?.(op);
      return worker.request({...request, op});
    });
  }
  if (fixture.onSaveBlockSettings) await page.exposeFunction("saveStackingBlockSettings", fixture.onSaveBlockSettings);
  await page.goto(pathToFileURL(path.join(root, "stacking_ui", "static", "index.html")).href);
  if (fixture.configToml) {
    await page.locator("#load-config").setInputFiles({
      name: "block-preferences.toml", mimeType: "application/toml", buffer: Buffer.from(fixture.configToml)
    });
    await page.getByText("Loaded block-preferences.toml.", {exact: true}).waitFor();
  }
  await page.getByRole("button", {name: "Generate preview", exact: true}).click();
  return page;
}

const button = (page, name) => page.getByRole("button", {name, exact: true});
const cardIds = page => page.locator(".inbound-card strong");
const feedback = (page, text) => page.getByText(text, {exact: true});
const runEquipmentDialog = page => page.getByRole("dialog", {name: "Equipment for this run"});
const openPlacementSettings = page => page.locator("#placement-settings > summary").click();

test("skip container sits before placement and advances a placeable inbound row", async t => {
  const page = await openPreview(t, 2);
  const controls = page.getByRole("group", {name: "Simulation controls"});
  const lock = controls.getByRole("checkbox", {name: "Lock equipment to assigned blocks"});
  const skip = button(controls, "Skip container");
  const place = button(controls, "Place container");
  await place.waitFor();
  const [lockBounds, skipBounds, placeBounds] = await Promise.all([
    lock.boundingBox(), skip.boundingBox(), place.boundingBox()
  ]);
  assert.ok(lockBounds.x + lockBounds.width <= skipBounds.x);
  assert.ok(lockBounds.y < skipBounds.y + skipBounds.height && skipBounds.y < lockBounds.y + lockBounds.height);
  assert.ok(skipBounds.x + skipBounds.width <= placeBounds.x);
  assert.equal(skipBounds.y, placeBounds.y);

  await page.setViewportSize({width: 320, height: 800});
  const [mobileSkip, mobilePlace] = await Promise.all([skip.boundingBox(), place.boundingBox()]);
  assert.equal(mobileSkip.y, mobilePlace.y);
  assert.ok(mobileSkip.x + mobileSkip.width <= mobilePlace.x);

  await skip.click();
  await controls.getByText("1 of 2 processed · 0 placed", {exact: true}).waitFor();
  await page.locator(".inbound-card.inbound-unplaced").getByText("Skipped by user.").waitFor();
  await page.locator('[aria-current="step"]').getByText("NEW02").waitFor();
  await place.click();
  await controls.getByText("Simulation complete · 1 placed · 1 unplaced · 0 invalid", {exact: true}).waitFor();
  assert.equal(await skip.count(), 0);
});

test("blocked arrival previews, applies, and records the moves that free a stack", async t => {
  const page = await openPreview(t, 1, undefined, {inboundShift: true});
  await button(page, "Skip container").waitFor();
  await openPlacementSettings(page);
  const limit = page.getByRole("spinbutton", {name: "Maximum shifts for a blocked arrival (WIP)", exact: true});
  assert.equal(await limit.inputValue(), "0");
  await limit.fill("2");
  assert.match(await page.evaluate(() => buildDraft().config_toml), /inbound_max_shifts = 2/);
  await button(page, "Generate preview").click();
  const place = button(page, "Shift and place");
  await place.waitFor();
  const shifts = page.getByRole("table", {name: "Shifts before placement"});
  await shifts.waitFor();
  assert.equal(await shifts.getByRole("cell", {name: "STACK1-2", exact: true}).count(), 1);
  assert.equal(await shifts.getByRole("cell", {name: "STACK1-1", exact: true}).count(), 1);
  await place.click();
  await page.getByRole("combobox", {name: "View assignment"}).selectOption("0");
  await page.getByRole("heading", {name: "Shifts completed before placement"}).waitFor();
});

test("the preview button resets the active simulation and returns to Generate preview after input edits", async t => {
  const page = await openPreview(t, 2);
  const reset = button(page, "Reset simulator");
  const preview = page.getByRole("region", {name: "Yard preview and simulation"});
  await reset.waitFor();
  assert.equal(await button(preview, "Reset simulator").count(), 1);
  await page.getByRole("link", {name: "Go to yard preview"}).click();
  assert.equal(await preview.getByRole("heading", {name: "Yard preview and simulation"}).evaluate(
    heading => document.activeElement === heading
  ), true);
  const originalInputs = await page.evaluate(() => buildDraft());
  await button(page, "Place container").click();
  await feedback(page, "1 of 2 processed Â· 1 placed").waitFor();

  page.once("dialog", dialog => dialog.dismiss());
  await reset.click();
  await feedback(page, "1 of 2 processed Â· 1 placed").waitFor();
  page.once("dialog", async dialog => {
    assert.match(dialog.message(), /clears simulation progress/);
    await dialog.accept();
  });
  await reset.click();
  await feedback(page, "0 of 2 processed Â· 0 placed").waitFor();
  assert.equal(await reset.isEnabled(), true);
  assert.deepEqual(await page.evaluate(() => buildDraft()), originalInputs);

  await openPlacementSettings(page);
  const scanOrder = page.getByRole("radiogroup", {name: "Scan order"});
  await scanOrder.getByText("Row-wise", {exact: true}).click();
  const generate = button(preview, "Generate preview");
  await generate.click();
  await reset.waitFor();
});

test("the preview heading receives focus and the queue can be searched or skipped by keyboard", async t => {
  const page = await openPreview(t, 12, {width: 390, height: 844});
  await page.waitForFunction(() => document.activeElement.textContent === "Scenario ready");
  assert.equal(await page.locator("#placement-settings").getAttribute("open"), null);
  assert.equal(await page.locator("#dataset-options").getAttribute("open"), null);
  const cards = page.locator(".inbound-card");
  assert.equal(await cards.and(page.locator('[tabindex="0"]')).count(), 1);
  await cards.first().focus();
  await page.keyboard.press("ArrowRight");
  assert.equal(await cards.nth(1).evaluate(card => card === document.activeElement), true);
  await page.keyboard.press("End");
  assert.equal(await cards.last().evaluate(card => card === document.activeElement), true);
  await page.keyboard.press("Tab");
  assert.equal(await button(page, "Move to front").evaluate(control => control === document.activeElement), true);

  const search = page.getByRole("searchbox", {name: "Find by container ID"});
  await search.fill("new08");
  await search.press("Enter");
  assert.equal(await cards.nth(7).evaluate(card => card === document.activeElement && card.tabIndex === 0), true);
  const skip = button(page, "Skip to simulation controls");
  assert.ok((await skip.boundingBox()).height <= 1);
  await page.getByRole("heading", {name: "Inbound queue"}).focus();
  await page.keyboard.press("Tab");
  assert.equal(await skip.evaluate(control => control === document.activeElement), true);
  assert.ok(await skip.evaluate(control => Math.round(parseFloat(getComputedStyle(control).height)) >= 44));
  await page.keyboard.press("Enter");
  assert.equal(await button(page, "Place container").evaluate(control => control === document.activeElement), true);
});

test("mobile simulation actions stay compact and map zoom remains reachable", async t => {
  const page = await openPreview(t, 2, {width: 320, height: 800});
  assert.equal(await page.evaluate(() => getComputedStyle(document.body).zoom), "0.9");
  const more = button(page, "More actions");
  await more.waitFor();
  assert.equal(await button(page, "Run").count(), 0);
  assert.ok((await page.locator(".simulation-controls").boundingBox()).height < 100);
  await more.click();
  await button(page, "Run").waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await more.getAttribute("aria-expanded"), "false");
  const zoom = page.getByRole("slider", {name: "Yard map zoom"});
  await zoom.evaluate(control => control.scrollIntoView({block: "start"}));
  await zoom.focus();
  await page.waitForFunction(() => {
    const control = document.activeElement;
    const bar = document.querySelector(".simulation-controls");
    return control.getBoundingClientRect().top >= bar.getBoundingClientRect().bottom;
  });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 320);
  const map = page.getByRole("region", {name: "Top-down yard map"});
  await map.hover();
  const level = page.locator(".yard-map-zoom-level");
  const originalZoom = await level.textContent();
  await page.mouse.wheel(0, 200);
  await map.evaluate(() => new Promise(resolve => requestAnimationFrame(resolve)));
  assert.equal(await level.textContent(), originalZoom);
  await page.getByRole("button", {name: "Zoom in", exact: true}).click();
  assert.notEqual(await level.textContent(), originalZoom);

  await more.click();
  await page.getByRole("spinbutton", {name: "Delay (s)"}).fill("60");
  await button(page, "Run").click();
  await button(runEquipmentDialog(page), "Start run").click();
  await feedback(page, "1 of 2 processed Â· 1 placed").waitFor();
  await page.keyboard.press("Escape");
  assert.equal(await more.getAttribute("aria-expanded"), "false");
  await more.click();
  await button(page, "Pause").click();
  await button(page, "Run").waitFor();
});

test("yard tiles, stripes, and parameter headings use pastels with the original label colors", async t => {
  const page = await openPreview(t, 1);
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  const styles = await page.evaluate(async () => {
    const {preview} = await generateStackingPreview(buildDraft());
    const [branch] = preview.branches;
    branch.yard_map.parameters = {
      1: {name: "Blue", param_color: "#0000ff"},
      2: {name: "Red", param_color: "#ff0000"}
    };
    const [dark, light, crowded, , partner, anchor] = branch.yard_map.blocks[0].stacks;
    const [tier] = dark.tiers;
    dark.parameters = ["1"];
    light.parameters = ["2"];
    crowded.parameters = ["1"];
    crowded.capacity = 1;
    crowded.tiers = [tier, {...tier, tier: 2}];
    partner.parameters = ["2"];
    anchor.parameters = ["1"];
    partner.tiers = anchor.tiers = [{...tier, size: "40", anchor_slot: anchor.slot}];
    const {element} = createYardMap(branch);
    document.body.append(element);

    const [darkTile, lightTile, crowdedTile, , stripedTile] = element.querySelectorAll(".yard-tile");
    darkTile.click();
    const font = node => getComputedStyle(node).color;
    const fill = node => getComputedStyle(node).backgroundColor;
    const heading = element.querySelector(".yard-parameter summary");
    const result = {
      blueFill: fill(darkTile), redFill: fill(lightTile),
      count: font(darkTile.querySelector(".yard-count")),
      warning: font(crowdedTile.querySelector(".yard-count")),
      stripedCount: font(stripedTile.querySelector(".yard-count")),
      stripes: getComputedStyle(stripedTile).backgroundImage,
      strokeWidth: getComputedStyle(stripedTile.querySelector("small")).webkitTextStrokeWidth,
      headingFill: fill(heading), headingText: font(heading)
    };
    element.remove();
    return result;
  });
  assert.equal(styles.blueFill, "rgb(230, 230, 255)");
  assert.equal(styles.redFill, "rgb(255, 225, 225)");
  assert.equal(styles.count, "rgb(62, 0, 0)");
  assert.equal(styles.stripedCount, styles.count);
  assert.equal(styles.warning, "rgb(208, 0, 0)");
  assert.ok(styles.stripes.startsWith("linear-gradient") && styles.stripes.includes(styles.blueFill) &&
    styles.stripes.includes(styles.redFill));
  assert.equal(styles.strokeWidth, "0px");
  assert.equal(styles.headingFill, styles.blueFill);
  assert.equal(styles.headingText, "rgb(25, 52, 75)");
});

test("the desktop worker queues pickup checks alongside placement suggestions", async t => {
  const worker = startWorker(python);
  t.after(() => worker.close());
  const {simulation} = await worker.request({op: "preview", draft: scenarioDraft(1, {})});
  const scope = {id: simulation.id, branch: "JKT74"};
  const [pickup, suggestion] = await Promise.all([
    worker.request({op: "container_pickup_access", container_id: "OLD", ...scope}),
    worker.request({op: "suggest", ...scope})
  ]);
  assert.equal(pickup.accessible, true);
  assert.equal(suggestion.row.container_id, "NEW01");
});

test("Advanced Settings defaults off and toggles visibility without changing placement settings", async t => {
  const page = await openPreview(t, 1);
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  await openPlacementSettings(page);
  const advanced = page.getByRole("switch", {name: "Advanced Settings", exact: true});
  const group = name => page.getByRole("group", {name, exact: true});
  const safety = group("Stacking safety");
  const access = group("Equipment access");
  const weight = group("Container weight difference");
  const capacity = group("Stack capacity");
  const distance = group("Equipment distance");
  const ignorePickup = access.getByRole("switch", {name: "Ignore Pickup Accessibility", exact: true});
  const occupiedAccess = access.getByRole("radiogroup", {name: "Loss of access to occupied stacks"});
  const occupiedWeight = access.getByRole("textbox", {name: "Occupied access loss weight"});
  const futureAccess = access.getByRole("radiogroup", {name: "Loss of access to future receiving locations"});
  const futureWeight = access.getByRole("textbox", {name: "Future access loss weight"});
  const advancedItems = [
    capacity, distance, safety.getByText("Pyramid stacking score", {exact: true}),
    safety.getByText("Considered neighbors", {exact: true}),
    safety.getByRole("switch", {name: "Reduce score as the tier gap grows"}),
    safety.getByRole("spinbutton", {name: "Start reducing score"}),
    safety.getByRole("spinbutton", {name: "Score at maximum difference"}),
    access.getByRole("radiogroup", {name: "Unreachable destinations"}),
    access.getByRole("textbox", {name: "Unreachable destination multiplier"}),
    access.getByText("Destination access score", {exact: true}),
    futureAccess, futureWeight,
    access.getByText("Future receiving access score", {exact: true})
  ];
  const basicItems = [
    safety.getByRole("switch", {name: "Reject placements above the tier gap limit"}),
    safety.getByRole("spinbutton", {name: "Maximum tier difference"}),
    occupiedAccess, occupiedWeight, ignorePickup,
    access.getByText("Occupied-stack access score", {exact: true}),
    weight.getByRole("switch", {name: "Score container weight difference"}),
    weight.getByText("Score model", {exact: true})
  ];
  const config = () => page.evaluate(() => buildDraft().config_toml);
  const weightColumns = () => weight.locator(".placement-options").evaluate(
    options => getComputedStyle(options).gridTemplateColumns.split(" ").length
  );
  const initial = await config();
  assert.equal(await advanced.isChecked(), false);
  for (const item of advancedItems) assert.equal(await item.isVisible(), false);
  for (const item of basicItems) assert.equal(await item.isVisible(), true);
  assert.equal(await occupiedAccess.getByRole("radio", {name: "Off"}).isChecked(), true);
  assert.equal(await occupiedWeight.inputValue(), "0.1");
  assert.equal(await occupiedWeight.isDisabled(), true);
  assert.equal(await ignorePickup.isDisabled(), true);
  const fullWidth = (await weight.boundingBox()).width;
  assert.equal(await weightColumns(), 2);

  await advanced.check();
  for (const item of advancedItems) assert.equal(await item.isVisible(), true);
  for (const item of basicItems) assert.equal(await item.isVisible(), true);
  assert.equal(await config(), initial);
  assert.equal(await futureAccess.getByRole("radio", {name: "Off"}).isChecked(), true);
  assert.equal(await futureWeight.isDisabled(), true);
  assert.match(initial, /preserve_occupied_access_mode = "off"/);
  assert.match(initial, /^occupied_access_loss_weight = 0\.1$/m);
  assert.match(initial, /preserve_future_access_mode = "off"/);
  assert.equal(await page.locator("#preview-status").textContent(), "Preview generated.");
  assert.ok((await weight.boundingBox()).width < fullWidth);
  assert.equal(await weightColumns(), 1);

  await capacity.getByText("Reduce score", {exact: true}).click();
  await futureAccess.getByText("Reduce score", {exact: true}).click();
  await futureWeight.fill("0.35");
  await advanced.uncheck();
  await occupiedAccess.getByText("Reduce score", {exact: true}).click();
  await occupiedWeight.fill("0.45");
  await ignorePickup.uncheck();
  const edited = await config();
  assert.match(edited, /stack_capacity_mode = "heuristic"/);
  assert.match(edited, /future_access_loss_weight = 0\.35/);
  assert.match(edited, /preserve_occupied_access_mode = "heuristic"/);
  assert.match(edited, /occupied_access_loss_weight = 0\.45/);
  assert.match(edited, /ignore_stacks_without_legal_next_tier = false/);
  for (const item of advancedItems) assert.equal(await item.isVisible(), false);
  for (const item of basicItems) assert.equal(await item.isVisible(), true);
  assert.equal(await config(), edited);
  assert.ok(Math.abs((await weight.boundingBox()).width - fullWidth) < 0.5);
  await page.setViewportSize({width: 390, height: 840});
  assert.equal(await weightColumns(), 1);
  await advanced.check();
  assert.equal(await futureAccess.getByRole("radio", {name: "Reduce score"}).isChecked(), true);
  assert.equal(await futureWeight.inputValue(), "0.35");
  assert.equal(await occupiedWeight.inputValue(), "0.45");
  assert.equal(await ignorePickup.isChecked(), false);
  await page.reload();
  await openPlacementSettings(page);
  assert.equal(await advanced.isChecked(), false);
});

test("weight order filters independently of scoring and preserves fallback values", async t => {
  const page = await openPreview(t, 1);
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  await openPlacementSettings(page);
  const weight = page.getByRole("group", {name: "Container weight difference", exact: true});
  const reject = weight.getByRole("switch", {name: "Enforce supporting weight limit"});
  const limit = weight.getByRole("spinbutton", {name: "Supporting weight limit (%)"});
  const score = weight.getByRole("switch", {name: "Score container weight difference"});
  const fallback = weight.getByRole("textbox", {name: "Heavier incoming container score"});
  const peak = weight.getByRole("textbox", {name: "Maximum weight score"});
  const config = () => page.evaluate(() => buildDraft().config_toml);
  assert.equal(await reject.isChecked(), true);
  assert.equal(await score.isChecked(), true);
  assert.match(await config(), /^enable_delta_container_mass = true$/m);
  assert.equal(await peak.isEnabled(), true);
  assert.match(await weight.locator(".placement-graph-note").textContent(), /rejected/);
  assert.equal(await fallback.isDisabled(), true);
  assert.equal(await weight.locator(".rejected-zone").count(), 1);
  assert.equal(await limit.inputValue(), "100");
  await limit.fill("110.5");
  assert.equal(await fallback.isEnabled(), true);
  assert.match(await config(), /max_support_weight_percent = 110.5/);
  assert.match(await weight.locator(".placement-graph-note").textContent(), /110.5%/);
  await limit.fill("90");
  assert.equal(await fallback.isDisabled(), true);
  await reject.uncheck();
  assert.equal(await limit.isDisabled(), true);
  await fallback.fill("0.42");
  assert.equal(await weight.locator(".rejected-zone").count(), 0);
  assert.match(await config(), /reject_heavier_on_lighter = false/);
  await reject.check();
  assert.equal(await fallback.isDisabled(), true);
  assert.match(await config(), /heavier_container_fallback_score = 0.42/);
  await score.uncheck();
  assert.equal(await peak.isDisabled(), true);
  assert.equal(await reject.isEnabled(), true);
  await reject.uncheck();
  assert.equal(await fallback.isDisabled(), true);
  await score.check();
  assert.equal(await fallback.inputValue(), "0.42");
  await button(page, "Generate preview").click();
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
});

test("Container Weight nests weight difference and saves heavy container settings", async t => {
  const page = await openPreview(t, 1);
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  await openPlacementSettings(page);
  const weight = page.getByRole("group", {name: "Container Weight", exact: true});
  const modes = weight.getByRole("radiogroup", {name: "Heavy containers start new stack"});
  const twenty = weight.getByRole("spinbutton", {name: "Heavy weight threshold for 20 ft containers"});
  const forty = weight.getByRole("spinbutton", {name: "Heavy weight threshold for 40 ft containers"});
  const penalty = weight.getByRole("spinbutton", {name: "Heavy container penalty multiplier"});
  const config = () => page.evaluate(() => buildDraft().config_toml);
  const load = async (name, text) => {
    await page.locator("#load-config").setInputFiles({name, mimeType: "application/toml", buffer: Buffer.from(text)});
    await feedback(page, `Loaded ${name}.`).waitFor();
  };

  assert.equal(await weight.getByRole("group", {name: "Container weight difference", exact: true}).isVisible(), true);
  assert.equal(await modes.getByRole("radio", {name: "Reduce score"}).isChecked(), true);
  assert.equal(await twenty.inputValue(), "24000");
  assert.equal(await forty.inputValue(), "28000");
  assert.equal(await penalty.inputValue(), "0.5");

  const oldConfig = "feasibility = { stacking_safety = false }\nheuristic = { enable_delta_container_mass = true }\n";
  await load("old-weights.toml", oldConfig);
  assert.equal(await config(), oldConfig);
  await twenty.fill("23500.5");
  await forty.fill("27500");
  await penalty.fill("0.35");
  await penalty.press("Tab");
  await modes.getByText("Off", {exact: true}).click();
  assert.equal(await twenty.isDisabled(), true);
  assert.equal(await forty.isDisabled(), true);
  assert.equal(await penalty.isDisabled(), true);
  await modes.getByText("Reject", {exact: true}).click();
  assert.equal(await twenty.isEnabled(), true);
  assert.equal(await penalty.isDisabled(), true);
  const edited = await config();
  assert.match(edited, /heavy_container_start_mode = "feasibility"/);
  assert.match(edited, /heavy_container_20ft_threshold = 23500\.5/);
  assert.match(edited, /heavy_container_40ft_threshold = 27500/);
  assert.match(edited, /heavy_container_penalty_multiplier = 0\.35/);
  await load("edited-weights.toml", edited);
  assert.equal(await modes.getByRole("radio", {name: "Reject"}).isChecked(), true);
  assert.equal(await twenty.inputValue(), "23500.5");
  assert.equal(await forty.inputValue(), "27500");
  assert.equal(await penalty.inputValue(), "0.35");
  await button(page, "Generate preview").click();
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();

  await page.setViewportSize({width: 375, height: 800});
  assert.ok(await weight.evaluate(element => element.scrollWidth <= element.clientWidth));
});

test("container size clustering edits and previews independent size multipliers", async t => {
  const page = await openPreview(t, 1);
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  await openPlacementSettings(page);
  const cluster = page.getByRole("group", {name: "Container size clustering", exact: true});
  const twenty = cluster.getByRole("textbox", {name: "20 ft multiplier"});
  const forty = cluster.getByRole("textbox", {name: "40 ft multiplier"});
  const size = cluster.getByRole("combobox", {name: "Incoming size"});
  const graph = cluster.locator(".placement-graph-note");
  const config = () => page.evaluate(() => buildDraft().config_toml);
  const load = async (name, text) => {
    await page.locator("#load-config").setInputFiles({name, mimeType: "application/toml", buffer: Buffer.from(text)});
    await feedback(page, `Loaded ${name}.`).waitFor();
  };

  assert.equal(await twenty.inputValue(), "0.0");
  assert.equal(await forty.inputValue(), "1.0");
  await forty.fill("2.0");
  await graph.getByText(/Matching support at distance 0 Â· 1\.587Ã—/).waitFor();
  await size.selectOption("20");
  await graph.getByText("Clustering is off for 20 ft containers Â· 1Ã— for any neighbor.").waitFor();
  await twenty.fill("1.0");
  await graph.getByText(/Matching support at distance 0 Â· 1\.26Ã—/).waitFor();
  const edited = await config();
  assert.match(edited, /^size_cluster_20ft_multiplier = 1\.0$/m);
  assert.match(edited, /^size_cluster_40ft_multiplier = 2\.0$/m);
  await load("edited-clustering.toml", edited);
  assert.equal(await twenty.inputValue(), "1.0");
  assert.equal(await forty.inputValue(), "2.0");

  const legacy = "heuristic = {}\n";
  await load("legacy-clustering.toml", legacy);
  assert.equal(await config(), legacy);
  assert.equal(await twenty.inputValue(), "0.0");
  assert.equal(await forty.inputValue(), "1.0");
  await size.selectOption("20");
  await graph.getByText("Clustering is off for 20 ft containers Â· 1Ã— for any neighbor.").waitFor();
  await twenty.fill("0.5");
  await forty.fill("1.25");
  const inline = "heuristic = {size_cluster_20ft_multiplier = 0.5, size_cluster_40ft_multiplier = 1.25}\n";
  assert.equal(await config(), inline);
  await load("inline-clustering.toml", inline);
  assert.equal(await twenty.inputValue(), "0.5");
  assert.equal(await forty.inputValue(), "1.25");
  await button(page, "Generate preview").click();
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  await page.setViewportSize({width: 375, height: 800});
  assert.ok(await cluster.evaluate(element => element.scrollWidth <= element.clientWidth));
});

test("container size clustering saves and previews row and slot limits independently", async t => {
  const page = await openPreview(t, 1);
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  await openPlacementSettings(page);
  const cluster = page.getByRole("group", {name: "Container size clustering", exact: true});
  const reward = cluster.getByRole("region", {name: "Same-size reward"});
  const penalty = cluster.getByRole("region", {name: "Different-size penalty"});
  const toggle = (panel, axis) => panel.getByRole("switch", {name: "Limit " + axis + "s"});
  const distance = (panel, axis) => panel.getByRole("textbox", {name: axis === "row" ? "Row distance" : "Slot distance", exact: true});
  const config = () => page.evaluate(() => buildDraft().config_toml);
  const load = async (name, text) => {
    await page.locator("#load-config").setInputFiles({name, mimeType: "application/toml", buffer: Buffer.from(text)});
    await feedback(page, `Loaded ${name}.`).waitFor();
  };
  for (const axis of ["row", "slot"]) {
    assert.equal(await distance(reward, axis).inputValue(), "1");
    assert.equal(await distance(penalty, axis).inputValue(), "5");
    assert.ok(await toggle(penalty, axis).isDisabled());
  }
  assert.equal(await reward.locator(".is-inactive").count(), 0);
  await distance(reward, "row").fill("2.5");
  await distance(reward, "slot").fill("0");
  await toggle(reward, "row").uncheck();
  assert.ok(await distance(reward, "row").isDisabled());
  assert.ok(await distance(reward, "slot").isEnabled());
  await penalty.getByRole("switch", {name: "Enable slot penalty"}).check();
  await toggle(penalty, "slot").check();
  assert.ok(await distance(penalty, "row").isDisabled());
  await distance(penalty, "slot").fill("3");
  await cluster.getByRole("combobox", {name: "Preview direction"}).selectOption("slot");
  const note = cluster.locator(".placement-graph-note");
  assert.match(await note.textContent(), /along slots.*slot limit 0, gap 1 gives 1.*slot limit 3/);
  const edited = await config();
  assert.match(edited, /enable_size_cluster_reward_row_cutoff = false/);
  assert.match(edited, /size_cluster_reward_slot_distance = 0/);
  assert.match(edited, /size_cluster_penalty_slot_distance = 3/);
  assert.doesNotMatch(edited, /_radius/);
  await load("axis-limits.toml", edited);
  assert.equal(await distance(reward, "row").inputValue(), "2.5");
  assert.ok(await distance(reward, "row").isDisabled());
  assert.ok(await distance(penalty, "slot").isEnabled());
  assert.equal(await distance(penalty, "slot").inputValue(), "3");
  await button(page, "Generate preview").click();
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();

  const legacy = "heuristic = { size_cluster_reward_radius = 1.5, enable_size_cluster_reward_cutoff = false }\n";
  await load("legacy-radius.toml", legacy);
  assert.equal(await config(), legacy);
  for (const axis of ["row", "slot"]) {
    assert.equal(await distance(reward, axis).inputValue(), "1.5");
    assert.ok(await distance(reward, axis).isDisabled());
  }
  await toggle(reward, "slot").check();
  await distance(reward, "slot").fill("4");
  await load("inline-limits.toml", await config());
  assert.equal(await distance(reward, "slot").inputValue(), "4");
  assert.ok(await distance(reward, "row").isDisabled());
  assert.ok(await distance(reward, "slot").isEnabled());
  await page.setViewportSize({width: 375, height: 800});
  assert.ok(await cluster.evaluate(element => element.scrollWidth <= element.clientWidth));
});

test("container size clustering enables rows and slots independently and restores saved values", async t => {
  const page = await openPreview(t, 1);
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  await openPlacementSettings(page);
  const cluster = page.getByRole("group", {name: "Container size clustering", exact: true});
  const toggle = name => cluster.getByRole("switch", {name: "Enable " + name, exact: true});
  const reward = cluster.getByRole("region", {name: "Same-size reward"});
  const rowStrength = reward.getByRole("textbox", {name: "Row strength"});
  const note = cluster.locator(".placement-graph-note");
  const config = () => page.evaluate(() => buildDraft().config_toml);
  const load = async (name, text) => {
    await page.locator("#load-config").setInputFiles({name, mimeType: "application/toml", buffer: Buffer.from(text)});
    await feedback(page, `Loaded ${name}.`).waitFor();
  };
  for (const axis of ["row", "slot"]) {
    assert.ok(await toggle(axis + " reward").isChecked());
    assert.equal(await toggle(axis + " penalty").isChecked(), false);
  }
  await rowStrength.fill("2.5");
  await toggle("row reward").uncheck();
  for (const name of ["Row distance", "Row half-influence", "Row strength", "Row smoothing"]) {
    assert.ok(await reward.getByRole("textbox", {name, exact: true}).isDisabled());
  }
  assert.ok(await reward.getByRole("switch", {name: "Limit rows"}).isDisabled());
  assert.ok(await reward.getByRole("textbox", {name: "Slot strength"}).isEnabled());
  assert.match(await note.textContent(), /Matching support at distance 0 .*1\.149.*row scoring off/);
  await toggle("row penalty").check();
  assert.match(await note.textContent(), /Penalty row limit off.*slot scoring off/);
  const saved = await config();
  assert.match(saved, /enable_size_cluster_reward_row = false/);
  assert.match(saved, /enable_size_cluster_penalty_row = true/);
  assert.doesNotMatch(saved, /enable_size_cluster_(reward|penalty) =/);
  await load("switches.toml", saved);
  assert.equal(await toggle("row reward").isChecked(), false);
  assert.ok(await toggle("row penalty").isChecked());
  await toggle("row reward").check();
  assert.equal(await rowStrength.inputValue(), "2.5");
  assert.ok(await reward.getByRole("switch", {name: "Limit rows"}).isChecked());
  for (const legacy of [
    "[heuristic]\nenable_size_cluster_reward = false\nenable_size_cluster_penalty = true\n",
    "heuristic = { enable_size_cluster_reward = false, enable_size_cluster_penalty = true }\n",
  ]) {
    await load("legacy-switches.toml", legacy);
    assert.equal(await config(), legacy);
    assert.ok(await toggle("slot penalty").isChecked());
    assert.equal(await toggle("slot reward").isChecked(), false);
    await toggle("row reward").check();
    await toggle("slot penalty").uncheck();
    await load("mixed-switches.toml", await config());
    assert.ok(await toggle("row reward").isChecked());
    assert.ok(await toggle("row penalty").isChecked());
    assert.equal(await toggle("slot reward").isChecked(), false);
    assert.equal(await toggle("slot penalty").isChecked(), false);
  }
  await button(page, "Generate preview").click();
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
});

test("container size clustering scores and saves directional curves including legacy TOML", async t => {
  const page = await openPreview(t, 1);
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();
  await openPlacementSettings(page);
  const cluster = page.getByRole("group", {name: "Container size clustering", exact: true});
  const reward = cluster.getByRole("region", {name: "Same-size reward"});
  const penalty = cluster.getByRole("region", {name: "Different-size penalty"});
  const field = (panel, name) => panel.getByRole("textbox", {name, exact: true});
  const note = cluster.locator(".placement-graph-note");
  const config = () => page.evaluate(() => buildDraft().config_toml);
  const load = async (name, text) => {
    await page.locator("#load-config").setInputFiles({name, mimeType: "application/toml", buffer: Buffer.from(text)});
    await feedback(page, `Loaded ${name}.`).waitFor();
  };
  await field(reward, "Row half-influence").fill("1");
  await field(reward, "Row strength").fill("2");
  await field(reward, "Row smoothing").fill("1");
  await field(reward, "Slot half-influence").fill("2");
  assert.match(await note.textContent(), /row limit 1, gap 1 gives 1\.587.*slot limit 1, gap 1 gives 1\.149/);
  await cluster.getByRole("combobox", {name: "Preview direction"}).selectOption("slot");
  assert.match(await cluster.locator("svg .point title").allTextContents().then(items => items.join(" ")),
    /Along slots.*gap 1.*1\.149/);
  assert.ok(await field(penalty, "Slot strength").isDisabled());
  await penalty.getByRole("switch", {name: "Enable slot penalty"}).check();
  assert.ok(await field(penalty, "Slot distance").isDisabled());
  await field(penalty, "Slot half-influence").fill("1.5");
  await field(penalty, "Slot strength").fill("2");
  await field(penalty, "Slot smoothing").fill("0.5");
  assert.match(await note.textContent(), /Penalty.*slot limit off, gap 1 gives 0\.5/);
  const edited = await config();
  assert.match(edited, /hl_size_cluster_reward_row_distance = 1\n/);
  assert.match(edited, /size_cluster_reward_row_prior = 1\n/);
  assert.match(edited, /size_cluster_penalty_slot_bias = 2\n/);
  await load("curves.toml", edited);
  assert.equal(await field(reward, "Row strength").inputValue(), "2");
  assert.equal(await field(penalty, "Slot half-influence").inputValue(), "1.5");
  await button(page, "Generate preview").click();
  await page.locator("#preview-status").getByText("Preview generated.").waitFor();

  const legacy = "heuristic = { size_cluster_prior = 7, size_cluster_reward_bias = 3, hl_size_cluster_reward_distance = 1.25 }\n";
  await load("legacy-curves.toml", legacy);
  assert.equal(await config(), legacy);
  for (const axis of ["Row", "Slot"]) {
    assert.equal(await field(reward, axis + " half-influence").inputValue(), "1.25");
    assert.equal(await field(reward, axis + " strength").inputValue(), "3");
    assert.equal(await field(reward, axis + " smoothing").inputValue(), "7");
  }
  await field(reward, "Slot strength").fill("0");
  await load("split-curves.toml", await config());
  assert.equal(await field(reward, "Slot strength").inputValue(), "0");
  assert.equal(await field(reward, "Row strength").inputValue(), "3");
  await page.setViewportSize({width: 375, height: 800});
  assert.ok(await cluster.evaluate(element => element.scrollWidth <= element.clientWidth));
});

test("slot adjacency previews decay, switches modes and preserves legacy TOML", async t => {
  const page = await openPreview(t, 1);
  await page.waitForFunction(() => !document.getElementById("generate-preview").disabled);
  await openPlacementSettings(page);
  const group = page.getByRole("group", {name: "Slot adjacency", exact: true});
  const modes = group.getByRole("radiogroup", {name: "Gaps between stacks"});
  const half = group.getByRole("textbox", {name: "Half-influence (rows)"});
  const note = group.locator(".placement-graph-note");
  const config = () => page.evaluate(() => buildDraft().config_toml);
  assert.equal(await modes.getByRole("radio", {name: "Reduce score"}).isChecked(), true);
  assert.equal(await half.inputValue(), "1.0");
  assert.match(await note.textContent(), /0\.5Ã—.*0\.25Ã—/);
  await half.fill("0.5");
  assert.match(await note.textContent(), /0\.25Ã—.*0\.0625Ã—/);
  assert.match(await config(), /^hl_slot_adjacency = 0\.5$/m);
  for (const [label, mode, pattern] of [["Reject", "feasibility", /rejection/], ["Off", "off", /full score/]]) {
    await modes.getByText(label, {exact: true}).click();
    assert.equal(await half.isDisabled(), true);
    assert.match(await note.textContent(), pattern);
    assert.ok((await config()).includes('slot_adjacency_mode = "' + mode + '"'));
  }
  for (const [source, label] of [
    ["feasibility = { require_slot_adjacency = true, stacking_safety = false }\n", "Reject"],
    ["[feasibility]\nrequire_slot_adjacency = false # saved\n", "Off"],
    ["feasibility = { stacking_safety = false }\n", "Reduce score"]
  ]) {
    await page.locator("#load-config").setInputFiles({
      name: "legacy.toml", mimeType: "application/toml", buffer: Buffer.from(source)
    });
    await feedback(page, "Loaded legacy.toml.").waitFor();
    assert.equal(await modes.getByRole("radio", {name: label}).isChecked(), true);
    assert.equal(await config(), source);
    await modes.getByText(label === "Reduce score" ? "Off" : "Reduce score", {exact: true}).click();
    const expected = label === "Reduce score" ? source.replace("{ ", '{ slot_adjacency_mode = "off", ') :
      source.replace(/require_slot_adjacency = (true|false)/, 'slot_adjacency_mode = "heuristic"');
    assert.equal(await config(), expected);
    await modes.getByText(label, {exact: true}).click();
    assert.equal(await config(), source);
  }
});

test("scan order switch writes the selected mode into the preview TOML", async t => {
  const page = await openPreview(t, 1);
  await page.waitForFunction(() => !document.getElementById("generate-preview").disabled);
  await openPlacementSettings(page);
  await page.getByRole("switch", {name: "Advanced Settings", exact: true}).check();
  const switchGroup = page.getByRole("radiogroup", {name: "Scan order"});
  const rowWise = switchGroup.getByRole("radio", {name: "Row-wise"});
  const slotWise = switchGroup.getByRole("radio", {name: "Slot-wise"});
  const penaltyStart = page.getByRole("spinbutton", {name: "Start reducing score", exact: true});
  const previewToml = () => page.evaluate(() => buildDraft().config_toml);
  const load = text => page.locator("#load-config").setInputFiles({
    name: "scan-order.toml", mimeType: "application/toml", buffer: Buffer.from(text)
  });

  assert.equal(await slotWise.isChecked(), true);
  assert.equal(await penaltyStart.inputValue(), "0");
  await load("[heuristic]\nenable_equipment_distance = false\n");
  await feedback(page, "Loaded scan-order.toml.").waitFor();
  assert.equal(await slotWise.isChecked(), true);
  assert.equal(await penaltyStart.inputValue(), "0");
  await switchGroup.getByText("Row-wise", {exact: true}).click();
  assert.equal(await rowWise.isChecked(), true);
  assert.equal(await previewToml(), '[heuristic]\nscan_order = "row_wise"\nenable_equipment_distance = false\n');
  await switchGroup.getByText("Slot-wise", {exact: true}).click();
  assert.equal(await previewToml(), "[heuristic]\nenable_equipment_distance = false\n");

  await load("heuristic = { scan_order = 'slot_wise', enable_equipment_distance = false }\n");
  await feedback(page, "Loaded scan-order.toml.").waitFor();
  assert.equal(await slotWise.isChecked(), true);
  await switchGroup.getByText("Row-wise", {exact: true}).click();
  assert.equal(await previewToml(), 'heuristic = { scan_order = "row_wise", enable_equipment_distance = false }\n');
});

test("block settings close on a backdrop click", async t => {
  const page = await openPreview(t, 1);
  const trigger = button(page, "Block A settings");
  const dialog = page.getByRole("dialog", {name: "Block A settings"});
  await trigger.click();
  const {x, y} = await dialog.boundingBox();
  await page.mouse.click(x + 5, y + 5);
  assert.equal(await dialog.isVisible(), true);
  await page.mouse.move(x + 5, y + 5);
  await page.mouse.down();
  await page.mouse.move(x - 5, y + 5);
  await page.mouse.up();
  assert.equal(await dialog.isVisible(), true);

  const priority = dialog.getByRole("spinbutton", {name: "Block priority multiplier"});
  await priority.fill("1.5");
  await page.mouse.click(x - 5, y + 5);
  await dialog.waitFor({state: "hidden"});
  assert.equal(await trigger.evaluate(element => element === document.activeElement), true);
  await trigger.click();
  assert.equal(await priority.inputValue(), "1.5");
  await page.mouse.click(x - 5, y + 5);
  await dialog.waitFor({state: "hidden"});
});

test("block priority arrows step by a tenth and zero shows a warning", async t => {
  const page = await openPreview(t, 1);
  const trigger = button(page, "Block A settings");
  const dialog = page.getByRole("dialog", {name: "Block A settings"});
  const priority = dialog.getByRole("spinbutton", {name: "Block priority multiplier"});
  const warning = dialog.getByText("A multiplier of 0 puts this block at the lowest possible priority.", {exact: true});
  const firstCell = dialog.getByRole("table", {name: "Combined score multiplier"}).getByRole("cell").first();
  await trigger.click();
  assert.equal(await warning.isVisible(), false);
  assert.equal(await firstCell.textContent(), "1.00");
  await priority.press("ArrowDown");
  assert.equal(await priority.inputValue(), "0.9");
  assert.equal(await firstCell.textContent(), "0.90");

  await priority.fill("0");
  await warning.waitFor();
  assert.equal(await firstCell.textContent(), "0.00");
  await priority.press("Tab");
  await button(dialog, "Close").click();
  await trigger.click();
  assert.equal(await warning.isVisible(), true);
  assert.equal(await firstCell.textContent(), "0.00");
  await priority.press("ArrowUp");
  await warning.waitFor({state: "hidden"});
  assert.equal(await priority.inputValue(), "0.1");
  assert.equal(await firstCell.textContent(), "0.10");

  await priority.fill("0.05");
  await priority.press("Tab");
  await button(dialog, "Close").click();
  await trigger.click();
  assert.equal(await priority.inputValue(), "0.05");
  assert.equal(await firstCell.textContent(), "0.05");
});

test("block settings grey inactive preferences and lock the full settings group after the branch starts", async t => {
  const saved = [];
  const page = await openPreview(t, 2, {width: 980, height: 850}, {
    equipmentChoices: "open",
    onSaveBlockSettings: request => { saved.push(request); },
    configToml: '[heuristic]\nstacking_start_axis = "row"\nenable_equipment_distance = false\n' +
      'enable_delta_container_mass = false\nenable_size_cluster = false\n' +
      '[stacking_start_by_block."JKT74"."11"]\naxis = "slot"\nposition = 3\n' +
      '[stacking_start_by_block."OTHER"]\n"10" = {axis = "off"}\n'
  });
  const a = page.getByRole("dialog", {name: "Block A settings"});
  const b = page.getByRole("dialog", {name: "Block B settings"});
  const startSettings = dialog => dialog.getByRole("group", {name: "Start stacking from", exact: true});
  const aStart = startSettings(a);
  const axisSettings = (group, axis) => group.getByRole("group", {name: axis, exact: true});
  const aRow = axisSettings(aStart, "Row");
  const aSlot = axisSettings(aStart, "Slot");
  const bSlot = axisSettings(startSettings(b), "Slot");
  const settingsFields = a.getByRole("group", {name: "Block settings controls", exact: true});
  const lockNotice = a.locator(".yard-block-settings-lock-notice");
  const lockIcon = a.locator(".yard-access-lock");
  const enabled = group => group.getByRole("switch", {name: "Enable", exact: true});
  const heatmap = a.getByRole("table", {name: "Combined score multiplier"});
  const heatmapCell = (row, slot) => heatmap.locator("tbody tr").nth(row - 1).getByRole("cell").nth(slot - 1);
  const heatmapValue = (row, slot) => heatmapCell(row, slot).textContent();
  const background = locator => locator.evaluate(element => getComputedStyle(element).backgroundColor);
  const optionsBackground = group => background(group.locator(".yard-stacking-start-options"));
  const start = aRow.getByRole("spinbutton", {name: "Row number"});
  const half = aRow.getByRole("spinbutton", {name: "Distance for half score"});
  const slotNumber = aSlot.getByRole("spinbutton", {name: "Slot number"});
  await button(page, "Block B settings").click();
  await bSlot.getByText("Slot scoring is off.", {exact: true}).waitFor();
  assert.equal(await enabled(bSlot).isChecked(), false);
  const offBackground = await optionsBackground(bSlot);
  assert.equal(await b.getByRole("switch", {name: "Block B above border access"}).isEnabled(), true);
  assert.equal(await bSlot.getByRole("spinbutton", {name: "Slot number"}).inputValue(), "3");
  await button(b, "Close").click();
  await button(page, "Block A settings").click();
  const save = button(a, "Save block settings");
  const priority = a.getByRole("spinbutton", {name: "Block priority multiplier", exact: true});
  assert.equal(await priority.inputValue(), "1");
  await priority.fill("-1");
  await priority.press("Tab");
  await a.getByText("Enter a block priority multiplier of 0 or more.", {exact: true}).waitFor();
  assert.equal(await priority.inputValue(), "1");
  await priority.fill("1.5");
  await priority.press("Tab");
  await page.waitForFunction(() => !document.querySelector(".yard-block-save").disabled);
  await save.click();
  await a.getByText("Saved settings for block A.", {exact: true}).waitFor();
  assert.equal(await priority.inputValue(), "1.5");
  saved.length = 0;
  assert.equal(await lockIcon.count(), 1);
  assert.equal(await lockIcon.isVisible(), false);
  const editableBackground = await background(settingsFields);
  const rowBackground = await background(aRow);
  assert.equal(await save.isDisabled(), true);
  assert.equal(await start.isEnabled(), true);
  assert.equal(await enabled(aRow).isChecked(), false);
  assert.equal(await enabled(aSlot).isChecked(), false);
  assert.equal(await heatmapValue(1, 1), "1.50");
  await start.fill("3");
  await start.press("Tab");
  await aRow.getByText("Choose a whole number from 1 to 2.", {exact: true}).waitFor();
  await start.fill("2");
  await start.press("Tab");
  await aRow.getByText("Choose a whole number from 1 to 2.", {exact: true}).waitFor({state: "hidden"});
  await half.fill("1.5");
  await half.press("Tab");
  await slotNumber.fill("3");
  await slotNumber.press("Tab");
  assert.deepEqual(await aRow.locator("svg .point title").allTextContents(), ["Row 1 · 1×", "Row 2 · 1×"]);
  assert.deepEqual(await aSlot.locator("svg .point title").allTextContents(),
    ["Slot 1 · 1×", "Slot 2 · 1×", "Slot 3 · 1×", "Slot 4 · 1×"]);
  assert.equal(await heatmapValue(1, 1), "1.50");
  await a.getByRole("switch", {name: "Block A above border access"}).click();
  await page.waitForFunction(() => !document.querySelector("dialog[open] .yard-block-save").disabled);
  assert.equal(await a.getByRole("switch", {name: "Block A above border access"}).isChecked(), false);
  await save.click();
  await a.getByText("Saved settings for block A.", {exact: true}).waitFor();
  assert.equal(await save.isDisabled(), true);
  assert.deepEqual(saved.map(({branch, block_id}) => [branch, block_id]), [["JKT74", "10"]]);
  await enabled(aRow).click();
  await aRow.getByText("Active preference · Row 2", {exact: true}).waitFor();
  assert.deepEqual(await aRow.locator("svg .point title").allTextContents(), ["Row 1 · 0.63×", "Row 2 · 1×"]);
  assert.equal(await heatmapValue(1, 1), "0.94");
  assert.notEqual(await optionsBackground(aRow), offBackground);
  assert.equal(await optionsBackground(aSlot), offBackground);
  assert.equal(await enabled(aSlot).isChecked(), false);
  await enabled(aSlot).click();
  await aSlot.getByText("Active preference · Slot 3", {exact: true}).waitFor();
  assert.deepEqual(await aSlot.locator("svg .point title").allTextContents(),
    ["Slot 1 · 0.5×", "Slot 2 · 0.7071×", "Slot 3 · 1×", "Slot 4 · 0.7071×"]);
  assert.equal(await enabled(aRow).isChecked(), true);
  assert.equal(await heatmapValue(1, 1), "0.47");
  assert.equal(await heatmapValue(2, 3), "1.50");
  const heatmapColor = (row, slot) => heatmapCell(row, slot).evaluate(cell => getComputedStyle(cell).backgroundColor);
  assert.notEqual(await heatmapColor(1, 1), await heatmapColor(2, 3));
  assert.notEqual(await heatmapColor(2, 3), "rgba(0, 0, 0, 0)");
  await button(a, "Close").click();
  await button(page, "Block B settings").click();
  assert.equal(await enabled(bSlot).isChecked(), false);
  await enabled(bSlot).click();
  await bSlot.getByText("Active preference · Slot 3", {exact: true}).waitFor();
  await button(b, "Close").click();
  await button(page, "Block A settings").click();
  assert.equal(await enabled(aRow).isChecked(), true);
  assert.equal(await enabled(aSlot).isChecked(), true);
  await enabled(aRow).click();
  await aRow.getByText("Row scoring is off.", {exact: true}).waitFor();
  assert.equal(await enabled(aSlot).isChecked(), true);
  assert.equal(await heatmapValue(1, 1), "0.75");
  assert.equal(await optionsBackground(aRow), offBackground);
  assert.equal(await start.inputValue(), "2");
  assert.equal(await half.inputValue(), "1.5");
  await enabled(aSlot).click();
  await aSlot.getByText("Slot scoring is off.", {exact: true}).waitFor();
  assert.equal(await heatmapValue(1, 1), "1.50");
  assert.equal(await save.isDisabled(), true);
  const toml = await page.evaluate(() => buildDraft().config_toml);
  assert.doesNotMatch(toml, /half_distance = 1.5/);
  assert.match(toml, /\[stacking_start_by_block\."OTHER"\]\n"10" = \{axis = "off"\}/);

  await enabled(aSlot).click();
  await aSlot.getByText("Active preference · Slot 3", {exact: true}).waitFor();
  const editableSlotInput = await background(slotNumber);
  const editableHeatmapColor = await heatmapColor(1, 1);
  await button(a, "Close").click();
  assert.equal(await page.getByRole("switch", {name: "Block A above border access"}).isChecked(), false);
  await button(page, "Place container").click();
  await page.getByText(/1 of 2 processed/).waitFor();
  await button(page, "Block A settings").click();
  await lockNotice.waitFor();
  assert.equal(await lockNotice.evaluate(element => element === document.activeElement), true);
  assert.equal(await lockIcon.count(), 1);
  assert.equal(await lockIcon.isVisible(), true);
  assert.equal(await settingsFields.evaluate(element => element.disabled), true);
  assert.equal(await settingsFields.locator("button:enabled, input:enabled").count(), 0);
  assert.equal(await priority.isDisabled(), true);
  assert.notEqual(await background(settingsFields), editableBackground);
  assert.equal(await settingsFields.evaluate(element => getComputedStyle(element).filter), "grayscale(1)");
  assert.equal(await background(aRow), rowBackground);
  assert.equal(await optionsBackground(aRow), offBackground);
  assert.equal(await background(slotNumber), editableSlotInput);
  assert.equal(await settingsFields.locator(".yard-stacking-heatmap").count(), 0);
  assert.equal(await heatmapColor(1, 1), editableHeatmapColor);
  assert.equal(await heatmapValue(1, 1), "0.75");
  assert.equal(await enabled(aRow).isDisabled(), true);
  assert.equal(await enabled(aSlot).isDisabled(), true);
  assert.equal(await enabled(aSlot).isChecked(), true);
});

test("distance patterns can be edited, reordered, and previewed independently on both axes", async t => {
  const page = await openPreview(t, 2, {width: 1440, height: 900}, {
    configToml: '[stacking_start_by_block."JKT74"."10"]\n' +
      'row = {position = 1, enabled = true}\nslot = {position = 1, enabled = true}\n',
    onSaveBlockSettings: () => undefined,
  });
  await button(page, "Block A settings").click();
  const dialog = page.getByRole("dialog", {name: "Block A settings"});
  const row = dialog.getByRole("group", {name: "Row", exact: true});
  const slot = dialog.getByRole("group", {name: "Slot", exact: true});
  const patternToggle = group => group.getByRole("switch", {name: "Enable distance pattern"});
  const disclosure = group => group.locator(".yard-distance-pattern details");
  const rate = (group, index) => group.getByRole("spinbutton", {name: "Interval " + index + " rate"});
  const chartIntervals = group => group.getByRole("list", {name: "Distance pattern", exact: true});
  const cell = (row, slot) => dialog.getByRole("table", {name: "Combined score multiplier"})
    .locator("tbody tr").nth(row - 1).getByRole("cell").nth(slot - 1);
  const waitForValue = (row, slot, value) => cell(row, slot).and(dialog.getByRole("cell", {name: value, exact: true})).waitFor();
  assert.ok((await dialog.boundingBox()).width >= 1200);
  assert.equal(await disclosure(slot).getAttribute("open"), null);
  assert.equal(await patternToggle(slot).isChecked(), false);
  assert.equal(await cell(2, 4).textContent(), "0.25");
  await patternToggle(slot).check();
  await button(slot, "Add interval").click();
  await rate(slot, 2).fill("-1");
  await chartIntervals(slot).getByText("2 steps · Rate -1", {exact: true}).waitFor();
  assert.deepEqual(await slot.locator("svg .point.distance-pattern title").allTextContents(),
    ["Slot 1 · 1×", "Slot 2 · 0.7071×", "Slot 3 · 0.25×", "Slot 4 · 0.3536×"]);
  const slotCurves = await slot.locator("svg").evaluate(svg => {
    const [first, second, third] = svg.querySelectorAll("circle.distance-pattern");
    const slotWidth = second.cx.baseVal.value - first.cx.baseVal.value;
    const scoreHeight = (third.cy.baseVal.value - first.cy.baseVal.value) / 0.75;
    return Array.from(svg.querySelectorAll("polyline.distance-pattern"), line =>
      Array.from(line.points, ({x, y}) => [
        1 + (x - first.cx.baseVal.value) / slotWidth,
        1 - (y - first.cy.baseVal.value) / scoreHeight,
      ]));
  });
  assert.equal(slotCurves.length, 2);
  assert.ok(slotCurves.every(curve => curve.some(([position]) => Math.abs(position - Math.round(position)) > 0.01)));
  const [forward, reversed] = slotCurves;
  for (const [position, multiplier] of forward) {
    assert.ok(Math.abs(multiplier - 2 ** (-(position - 1) / 2)) < 0.000001);
  }
  for (const [position, multiplier] of reversed) {
    assert.ok(Math.abs(multiplier - 2 ** (-(7 - position) / 2)) < 0.000001);
  }
  assert.ok(Math.abs(forward.at(-1)[0] - reversed[0][0]) < 0.000001);
  assert.ok(Math.abs(forward.at(-1)[1] - 0.5) < 0.000001);
  assert.ok(Math.abs(reversed[0][1] - 0.25) < 0.000001);
  assert.equal(await cell(1, 3).textContent(), "0.50");
  await rate(slot, 2).press("Tab");
  await waitForValue(1, 3, "0.25");
  const intervals = slot.locator(".yard-distance-interval");
  await intervals.nth(1).locator(".yard-distance-drag").dragTo(intervals.nth(0));
  await waitForValue(1, 3, "0.50");
  assert.equal(await rate(slot, 1).inputValue(), "-1");
  await button(slot, "Move down interval 1").click();
  await waitForValue(1, 3, "0.25");
  assert.equal(await rate(slot, 2).inputValue(), "-1");
  assert.equal(await patternToggle(row).isChecked(), false);

  await patternToggle(row).check();
  await rate(row, 1).fill("0");
  await chartIntervals(row).getByText("2 steps · Rate 0", {exact: true}).waitFor();
  const rowChart = row.locator(".placement-graph");
  assert.equal(await rowChart.locator(".placement-graph-axis").textContent(), "Row number");
  assert.deepEqual(await rowChart.locator("svg .point.distance-pattern title").allTextContents(), ["Row 1 · 1×", "Row 2 · 1×"]);
  assert.ok(await rowChart.locator("polyline.original-decay").evaluate(line => line.points.length > 2));
  const rowLength = row.getByRole("spinbutton", {name: "Interval 1 length"});
  await rate(row, 1).press("Tab");
  await waitForValue(2, 3, "0.25");
  await rowLength.fill("9");
  await chartIntervals(row).getByText("9 steps · Rate 0", {exact: true}).waitFor();
  await rowChart.getByText(/Pattern repeats every 9 steps/).waitFor();
  await rowLength.press("Tab");
  await patternToggle(slot).uncheck();
  await waitForValue(2, 3, "0.50");
  await patternToggle(slot).check();
  await waitForValue(2, 3, "0.25");
  assert.equal(await rate(slot, 2).inputValue(), "-1");
  await button(dialog, "Save block settings").click();
  await dialog.getByText("Saved settings for block A.", {exact: true}).waitFor();
  await button(dialog, "Close").click();
  await button(page, "Place container").click();
  await page.getByText(/1 of 2 processed/).waitFor();
  await button(page, "Block A settings").click();
  assert.equal(await disclosure(slot).getAttribute("open"), null);
  assert.equal(await patternToggle(slot).isChecked(), true);
  assert.equal(await patternToggle(slot).isDisabled(), true);
  await disclosure(slot).locator("summary").click();
  assert.equal(await rate(slot, 2).isDisabled(), true);
  assert.equal(await rate(slot, 2).inputValue(), "-1");
  await page.setViewportSize({width: 390, height: 800});
  assert.ok((await slot.boundingBox()).y > (await row.boundingBox()).y);
  assert.ok(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth));
});

test("equipment access controls can edit a TOML with legacy loader keys", async t => {
  const page = await openPreview(t, 1);
  await page.waitForFunction(() => !document.getElementById("generate-preview").disabled);
  await openPlacementSettings(page);
  await page.getByRole("switch", {name: "Advanced Settings", exact: true}).check();
  const group = page.getByRole("group", {name: "Equipment access", exact: true});
  await group.getByText(/When the blockâ€™s RTG serves the placement/).waitFor();
  for (const name of ["Loss of access to occupied stacks", "Loss of access to future receiving locations"]) {
    assert.equal(await group.getByRole("radiogroup", {name, exact: true}).count(), 1);
  }
  assert.equal(await page.getByRole("radiogroup", {name: "Placements above the stack height limit", exact: true}).count(), 1);
  const text = '[feasibility]\nreach_stacker_20ft_side_access = true\nloader_destination_access_mode = "heuristic"\n' +
    '[heuristic]\nloader_inaccessible_destination_multiplier = 0.6\n';
  await page.locator("#load-config").setInputFiles({
    name: "legacy-access.toml", mimeType: "application/toml", buffer: Buffer.from(text)
  });
  await feedback(page, "Loaded legacy-access.toml.").waitFor();

  const modes = group.getByRole("radiogroup", {name: "Unreachable destinations"});
  const weight = group.getByRole("textbox", {name: "Unreachable destination multiplier"});
  const sideAccess = group.getByRole("switch", {name: "Allow reach stackers to access 20 ft containers from the side"});
  const diagram = group.getByRole("figure", {name: "Equipment reach"});
  const blockedLabels = diagram.locator('[data-destination-access="blocked"] .reach-destination-label');
  const sideLabel = diagram.locator('[data-destination-access="sides"] .reach-destination-label');
  const visibleCrosses = diagram.locator(".reach-destination-cross:visible");
  const rtg = diagram.getByRole("img", {name: /^The crane spans the yard rows/});
  assert.equal(await modes.getByRole("radio", {name: "Reduce score"}).isChecked(), true);
  assert.equal(await weight.inputValue(), "0.6");
  assert.deepEqual(await blockedLabels.allTextContents(), ["0.6Ã—", "0.6Ã—", "0.6Ã—"]);
  assert.equal(await sideLabel.textContent(), "1Ã—");
  assert.deepEqual(await rtg.locator(".reach-destination-label").allTextContents(), ["1Ã—", "1Ã—"]);
  await weight.fill("0.7");
  assert.deepEqual(await blockedLabels.allTextContents(), ["0.7Ã—", "0.7Ã—", "0.7Ã—"]);
  assert.equal(await page.evaluate(() => buildDraft().config_toml), text.replace("0.6", "0.7"));
  await sideAccess.uncheck();
  assert.equal(await sideLabel.textContent(), "0.7Ã—");
  await sideAccess.check();
  await modes.getByText("Reject", {exact: true}).click();
  assert.equal(await visibleCrosses.count(), 3);
  assert.deepEqual(await blockedLabels.allTextContents(), ["", "", ""]);
  assert.equal(await sideLabel.textContent(), "1Ã—");
  assert.deepEqual(await rtg.locator(".reach-destination-label").allTextContents(), ["1Ã—", "1Ã—"]);
  assert.match(await page.evaluate(() => buildDraft().config_toml), /loader_destination_access_mode = "feasibility"/);
  await modes.getByText("Off", {exact: true}).click();
  assert.equal(await visibleCrosses.count(), 0);
  await sideAccess.uncheck();
  assert.deepEqual(await diagram.locator(".reach-destination-label").allTextContents(), Array(9).fill("1Ã—"));
  assert.equal(await visibleCrosses.count(), 0);
  assert.match(await page.evaluate(() => buildDraft().config_toml), /loader_destination_access_mode = "off"/);
  await sideAccess.check();
  await modes.getByText("Reduce score", {exact: true}).click();
  assert.deepEqual(await blockedLabels.allTextContents(), ["0.7Ã—", "0.7Ã—", "0.7Ã—"]);
  assert.equal(await sideLabel.textContent(), "1Ã—");
  assert.match(await page.evaluate(() => buildDraft().config_toml), /loader_destination_access_mode = "heuristic"/);
});

test("reach stacker side access defaults to off and updates the TOML and equipment diagram", async t => {
  const page = await openPreview(t, 1);
  await openPlacementSettings(page);
  await page.waitForFunction(() => !document.getElementById("generate-preview").disabled);
  const group = page.getByRole("group", {name: "Equipment access", exact: true});
  const reachStacker = group.getByRole("region", {name: "Reach stacker (RS)"});
  const toggle = reachStacker.getByRole("switch", {name: "Allow reach stackers to access 20 ft containers from the side"});
  const rs = reachStacker.locator("[data-reach-stacker-20ft]");
  const sideApproaches = rs.locator("[data-side-approach]:visible");
  const sideExample = rs.locator(":scope > g").filter({has: page.locator('[data-destination-access="sides"]')});
  const leftArrow = sideExample.locator('.reach-arrow[data-side-approach="left"]');
  const rightArrow = sideExample.locator('.reach-arrow[data-side-approach="right"]');
  const sideCross = sideExample.locator(".reach-destination-cross:visible");
  const blockedCross = rs.locator('[data-destination-access="blocked"] .reach-destination-cross:visible');
  const fortyFootCross = group.locator('svg[aria-describedby="reach-pair-outcome"] .reach-destination-cross:visible');
  const previewToml = () => page.evaluate(() => buildDraft().config_toml);
  assert.equal(await rs.locator("text:not(.reach-destination-label)").count(), 0);
  assert.equal(await toggle.isChecked(), false);
  assert.match(await previewToml(), /^reach_stacker_20ft_side_access = false$/m);
  assert.equal(await sideApproaches.count(), 0);
  assert.equal(await sideCross.count(), 1);
  await toggle.check();
  assert.match(await previewToml(), /^reach_stacker_20ft_side_access = true$/m);
  assert.equal(await leftArrow.isVisible(), true);
  assert.equal(await rightArrow.isVisible(), true);
  assert.equal(await sideCross.count(), 0);
  assert.equal(await blockedCross.count(), 1);
  assert.equal(await fortyFootCross.count(), 1);
  await toggle.uncheck();
  assert.match(await previewToml(), /^reach_stacker_20ft_side_access = false$/m);
  assert.equal(await sideApproaches.count(), 0);
  assert.equal(await sideCross.count(), 1);
  assert.equal(await blockedCross.count(), 1);
  assert.equal(await fortyFootCross.count(), 1);

  for (const [source, enabled] of [
    ["[feasibility]\nstacking_safety = false\n",
      "[feasibility]\nreach_stacker_20ft_side_access = true\nstacking_safety = false\n"],
    ["feasibility = { stacking_safety = false }\n",
      "feasibility = { reach_stacker_20ft_side_access = true, stacking_safety = false }\n"]
  ]) {
    await page.locator("#load-config").setInputFiles({
      name: "side-access.toml", mimeType: "application/toml", buffer: Buffer.from(source)
    });
    await feedback(page, "Loaded side-access.toml.").waitFor();
    assert.equal(await toggle.isChecked(), false);
    assert.equal(await previewToml(), source);
    await toggle.check();
    assert.equal(await previewToml(), enabled);
    await toggle.uncheck();
    assert.equal(await previewToml(), source);
  }
});

test("reach stacker height limits shade accessible tiers and enforce signed placement offset", async t => {
  const page = await openPreview(t, 1, {width: 390, height: 844});
  await openPlacementSettings(page);
  const access = page.getByRole("group", {name: "Equipment access", exact: true});
  const reach = access.getByRole("region", {name: "Reach stacker (RS)"});
  const x = reach.getByRole("spinbutton", {name: "Maximum intervening height (x)", exact: true});
  const y = reach.getByRole("spinbutton", {name: "Maximum target tier (y)", exact: true});
  const z = reach.getByRole("spinbutton", {name: "Placement offset (z)", exact: true});
  const placement = reach.locator('[data-reach-height="placement"]');
  const pickup = reach.locator('[data-reach-height="pickup"]');
  const shaded = diagram => diagram.locator('[data-reach-stack="target"] .reach-height-target').count();
  const config = () => page.evaluate(() => buildDraft().config_toml);
  assert.deepEqual(await Promise.all([x.inputValue(), y.inputValue(), z.inputValue()]), ["3", "5", "-1"]);
  assert.equal(await shaded(placement), 3);
  assert.equal(await shaded(pickup), 2);
  assert.match(await placement.locator("title").textContent(), /Accessible target tiers 3 through 5/);
  assert.match(await pickup.locator("title").textContent(), /Accessible target tiers 4 through 5/);
  await z.fill("0");
  assert.equal(await shaded(placement), 2);
  await z.fill("-3");
  assert.equal(await shaded(placement), 5);
  assert.equal(await shaded(pickup), 2);
  assert.match(await config(), /^reach_stacker_jump_placement_offset = -3$/m);
  for (const invalid of ["1", "-1.5", ""]) {
    await z.fill(invalid);
    assert.equal(await z.getAttribute("aria-invalid"), "true");
    assert.equal(await shaded(placement), 5);
    assert.match(await config(), /^reach_stacker_jump_placement_offset = -3$/m);
  }
  await z.fill("-1");
  await x.fill("4");
  await y.fill("6");
  assert.equal(await shaded(placement), 3);
  assert.equal(await shaded(pickup), 2);
  assert.match(await config(), /^reach_stacker_jump_max_intervening_height = 4$/m);
  assert.match(await config(), /^reach_stacker_jump_max_target_height = 6$/m);
  await x.fill("0");
  assert.equal(await shaded(placement), 0);
  await x.fill("-1");
  assert.equal(await x.getAttribute("aria-invalid"), "true");
  await x.fill("3");
  await y.fill("0");
  assert.equal(await y.getAttribute("aria-invalid"), "true");
  await y.blur();
  assert.equal(await y.inputValue(), "4");

  async function loadConfig(text) {
    await page.locator("#load-config").setInputFiles({
      name: "reach-limits.toml", mimeType: "application/toml", buffer: Buffer.from(text)
    });
    await feedback(page, "Loaded reach-limits.toml.").waitFor();
  }
  const imported = "feasibility = { reach_stacker_jump_max_target_height = 0x5, reach_stacker_jump_placement_offset = -2 }\n";
  await loadConfig(imported);
  assert.deepEqual(await Promise.all([x.inputValue(), y.inputValue(), z.inputValue()]), ["3", "5", "-2"]);
  assert.equal(await config(), imported);
  assert.equal(await shaded(placement), 4);
  await y.fill("15");
  await x.fill("12");
  assert.equal(await reach.locator("[data-reach-height-abbreviated]").isVisible(), true);
  assert.equal(await placement.locator('[data-reach-limit="intervening"]').textContent(), "x = 12");
  assert.match(await config(), /reach_stacker_jump_max_intervening_height = 12/);
});

test("block dead space uses the yard's loaders and updates with border access", async t => {
  const page = await openPreview(t, 1, undefined, {equipmentChoices: "target_pickup"});
  const block = page.locator(".yard-block").filter({has: page.getByRole("heading", {name: "Block A", exact: true})});
  const counts = block.locator(".yard-dead-space");
  const above = block.getByRole("switch", {name: "Block A above border access"});
  await counts.getByText("Dead Space (SL) 2", {exact: true}).waitFor();
  assert.deepEqual(await counts.locator("span").allTextContents(), [
    "Dead Space (RS) 0", "Dead Space (RTG) 0", "Dead Space (SL) 2"
  ]);
  await above.click();
  await counts.getByText("Dead Space (SL) 22", {exact: true}).waitFor();
  assert.deepEqual(await counts.locator("span").allTextContents(), [
    "Dead Space (RS) 22", "Dead Space (RTG) 0", "Dead Space (SL) 22"
  ]);
});

test("block access switches show locks once the first inbound row is processed", async t => {
  const page = await openPreview(t, 2);
  const switches = page.getByRole("switch", {name: /border access/});
  const locks = switches.locator(".yard-access-lock:visible");
  const above = switches.filter({hasText: "Above"}).first();
  await above.waitFor();
  const count = await switches.count();
  assert.ok(count >= 4);
  assert.equal(await above.isEnabled(), true);
  assert.equal(await locks.count(), 0);

  await page.evaluate(() => {
    const update = globalThis.updateStackingBlockAccess;
    globalThis.updateStackingBlockAccess = async access => {
      await new Promise(resolve => { globalThis.finishAccessUpdate = resolve; });
      return update(access);
    };
  });
  await above.click();
  await page.waitForFunction(() => typeof globalThis.finishAccessUpdate === "function");
  assert.equal(await above.isDisabled(), true);
  assert.equal(await locks.count(), 0);
  await page.evaluate(() => globalThis.finishAccessUpdate());
  await page.waitForFunction(() => !document.querySelector(".yard-access-above").disabled);
  assert.equal(await above.isChecked(), false);

  await page.evaluate(() => {
    const step = globalThis.stepStackingSimulation;
    globalThis.stepStackingSimulation = async request => {
      await new Promise(resolve => { globalThis.finishFirstStep = resolve; });
      return step(request);
    };
  });
  await button(page, "Place container").click();
  await page.waitForFunction(() => typeof globalThis.finishFirstStep === "function");
  assert.equal(await above.isDisabled(), true);
  assert.equal(await locks.count(), 0);
  await page.evaluate(() => globalThis.finishFirstStep());
  await page.getByText(/1 of 2 processed/).waitFor();
  assert.equal(await locks.count(), count);
  assert.equal(await above.isDisabled(), true);
  assert.equal(await above.isChecked(), false);
  assert.equal(await above.getAttribute("aria-description"), "Block access is locked.");
});

async function containerDetails(page, name = "Container details") {
  return page.getByRole("region", {name, exact: true}).locator("dl > div").evaluateAll(
    fields => Object.fromEntries(fields.map(field => [
      field.querySelector("dt").textContent, field.querySelector("dd").textContent
    ]))
  );
}

test("optional container details match the focused card and survive placement", async t => {
  const page = await openPreview(t, 0, {width: 390, height: 844});
  const form = page.locator("#inbound-add-form");
  const textbox = name => form.getByRole("textbox", {name, exact: true});
  const select = name => form.getByRole("combobox", {name, exact: true});
  const optionalFields = {
    "Grade": "FG", "Operation": "D", "Principal": "MRT",
    "Port of loading": "THLCH", "Port of transshipment": "SGSIN", "Port of discharge": "IDJKT",
    "Vessel": "MPS", "Voyage": "KN286W", "Vessel operator": "MRT"
  };

  await button(page, "Add container").click();
  await textbox("Container ID").fill("DISCARD");
  await button(page, "Cancel adding container").click();
  assert.equal(await form.isVisible(), false);
  await button(page, "Add container").click();
  assert.equal(await textbox("Container ID").inputValue(), "");
  await textbox("Container ID").fill("MAN-40");
  await select("Size").selectOption("40");
  assert.equal(await textbox("Vessel").isVisible(), false);
  await form.getByText("Container details (optional)", {exact: true}).click();
  assert.ok(await form.evaluate(element => element.scrollWidth === element.clientWidth));
  const labels = await form.locator(".inbound-add-fields label span").allTextContents();

  await select("Full / empty").selectOption("F");
  assert.equal(await select("Condition").inputValue(), "0");
  await form.getByRole("spinbutton", {name: "Weight", exact: true}).fill("12500.12345");
  for (const [label, value] of Object.entries(optionalFields)) await textbox(label).fill(value.toLowerCase());
  await textbox("Move time").fill("sometime");
  await button(page, "Add to queue").click();
  await form.getByText(/Enter a valid move time/).waitFor();
  assert.equal(await cardIds(page).count(), 0);
  assert.equal(await textbox("Vessel").inputValue(), "mps");

  await textbox("Move time").fill("2026-11-23 14:25");
  await button(page, "Add to queue").click();
  await feedback(page, "MAN-40 added to the inbound queue.").waitFor();
  const details = await containerDetails(page);
  assert.deepEqual(Object.keys(details).slice(2, -1), labels);
  assert.deepEqual(details, {Status: "pending", Size: "40 ft", "Full / empty": "Full", Weight: "12,500.12345",
    Condition: "0 / AV",
    ...optionalFields, "Move time": "2026-11-23 14:25", Source: "Manual entry"});
  await button(page, "Place container").click();
  await page.getByText(/Simulation complete.*1 placed/).waitFor();
  assert.deepEqual(await containerDetails(page), {...details, Status: "placed"});

  await page.getByRole("button", {name: /^Block A, row \d, Slots \d\dâ€“\d\d,/}).click();
  await button(page.locator(".yard-tier-table"), "MAN-40").click();
  await page.getByRole("region", {name: "Yard container details", exact: true})
    .getByText("Accessible", {exact: true}).waitFor();
  const {Location, "Pickup access": pickupAccess, ...yardFields} = await containerDetails(page, "Yard container details");
  const expectedYardFields = {...details};
  delete expectedYardFields.Status;
  delete expectedYardFields.Source;
  assert.match(Location, /^JKT74 Â· A Â· Row \d\d Â· Slots \d\dâ€“\d\d Â· Tier \d+$/);
  assert.equal(pickupAccess, "Accessible");
  assert.deepEqual(yardFields, expectedYardFields);

  await button(page, "Add container").click();
  assert.equal(await textbox("Vessel").isVisible(), false);
  await textbox("Container ID").fill("QUICK-20");
  await select("Size").selectOption("20");
  await button(page, "Add to queue").click();
  await feedback(page, "QUICK-20 added to the inbound queue.").waitFor();
  assert.equal((await containerDetails(page)).Weight, "â€”");
});

test("editing the focused queue card uses dropdowns and refreshes the next placement", async t => {
  const page = await openPreview(t, 2, {width: 390, height: 844}, {firstCondition: "DMG"});
  const cards = page.locator(".inbound-card");
  const edit = button(page, "Edit container");
  const dialog = page.getByRole("dialog", {name: "Edit container"});
  const identifier = dialog.getByRole("textbox", {name: "Container ID"});
  const select = name => dialog.getByRole("combobox", {name, exact: true});

  await cards.first().focus();
  assert.equal((await containerDetails(page)).Condition, "1 / DM / DMG");
  await edit.click();
  assert.equal(await identifier.inputValue(), "NEW01");
  assert.equal(await select("Size").inputValue(), "20");
  assert.equal(await select("Condition").inputValue(), "1");
  assert.deepEqual(await select("Condition").locator("option").evaluateAll(options =>
    options.map(option => [option.value, option.textContent])), [["0", "0 / AV"], ["1", "1 / DM / DMG"]]);
  assert.ok(await dialog.evaluate(element => element.scrollWidth === element.clientWidth));
  await identifier.fill("CANCELLED");
  await page.keyboard.press("Escape");
  assert.deepEqual(await cardIds(page).allTextContents(), ["NEW01", "NEW02"]);

  await edit.click();
  await identifier.fill("NEW02");
  await button(dialog, "Save changes").click();
  await dialog.getByRole("status").getByText(/already in the yard or inbound queue/).waitFor();
  assert.deepEqual(await cardIds(page).allTextContents(), ["NEW01", "NEW02"]);

  await identifier.fill("EDITED");
  for (const [label, value] of [["Size", "40"], ["Full / empty", "E"], ["Condition", "0"],
    ["Grade", "FG"], ["Operation", "D"]]) await select(label).selectOption(value);
  await dialog.getByRole("textbox", {name: "Vessel", exact: true}).fill("MPS");
  await button(dialog, "Save changes").click();
  await feedback(page, "EDITED updated in the inbound queue.").waitFor();
  assert.equal(await cards.first().evaluate(card => card === document.activeElement), true);
  assert.deepEqual(await cardIds(page).allTextContents(), ["EDITED", "NEW02"]);
  const details = await containerDetails(page);
  assert.deepEqual([details.Size, details.Weight, details.Condition, details.Vessel], ["40 ft", "4,000", "0 / AV", "MPS"]);

  await button(page, "Place container").click();
  await page.getByText(/1 of 2 processed/).waitFor();
  assert.deepEqual(await containerDetails(page), {...details, Status: "placed"});
  assert.equal(await edit.isDisabled(), true);
});

test("the dummy option disables optional details and leaves drafted values for a regular container", async t => {
  const page = await openPreview(t, 0);
  const form = page.locator("#inbound-add-form");
  await button(page, "Add container").click();
  const identifier = form.getByRole("textbox", {name: "Container ID", exact: true});
  const size = form.getByRole("combobox", {name: "Size", exact: true});
  const dummy = form.getByRole("checkbox", {name: "Dummy container"});
  const optional = form.getByText("Container details (optional)", {exact: true});
  await identifier.fill("MANUAL");
  await size.selectOption("20");
  await optional.click();
  const vessel = form.getByRole("textbox", {name: "Vessel", exact: true});
  await vessel.fill("DRAFT");
  await dummy.check();
  assert.equal(await identifier.isDisabled(), true);
  assert.equal(await vessel.isDisabled(), true);
  assert.equal(await size.isEnabled(), true);
  await dummy.uncheck();
  assert.equal(await identifier.inputValue(), "MANUAL");
  assert.equal(await vessel.inputValue(), "DRAFT");
  assert.equal(await vessel.isEnabled(), true);
  await dummy.check();
  await button(page, "Add to queue").click();
  await feedback(page, "DUMMY-INBOUND-1 added to the inbound queue.").waitFor();
  const details = await containerDetails(page);
  assert.equal(details.Size, "20 ft");
  assert.equal(details.Vessel, "â€”");
  assert.equal(details.Source, "Dummy container");
});

test("tier contents keep their columns and open container details and trace below the table", async t => {
  const page = await openPreview(t, 1, {width: 390, height: 900}, {firstSize: "40"});
  const contents = page.locator(".yard-tier-table");
  const tier = name => contents.getByRole("row").filter({has: page.getByText(name, {exact: true})});
  const details = page.locator(".yard-tier-table + .yard-container-details");
  const assignment = page.getByRole("combobox", {name: "View assignment"});
  const status = page.locator(".simulation-outcome [role=status]");
  await button(page, "Place container").waitFor();

  await page.getByRole("button", {name: /^Block A, row 1, Slot 01,/}).click();
  const oldContainer = button(contents, "OLD");
  await tier("OLD").getByText("100", {exact: true}).waitFor();
  assert.deepEqual(await contents.getByRole("columnheader").allTextContents(),
    ["Tier", "Container", "Size", "Fill", "Op.", "Grade", "Weight"]);
  assert.equal(await details.isHidden(), true);
  await oldContainer.press("Enter");
  await details.getByRole("heading", {name: "Container details Â· OLD"}).waitFor();
  await details.getByText("Accessible", {exact: true}).waitFor();
  assert.equal(await oldContainer.getAttribute("aria-expanded"), "true");
  assert.equal((await containerDetails(page, "Yard container details")).Weight, "100");
  assert.equal(await details.getByText("View trace", {exact: true}).count(), 0);
  await oldContainer.press("Enter");
  await details.waitFor({state: "hidden"});
  assert.equal(await oldContainer.getAttribute("aria-expanded"), "false");
  assert.equal(await tier("Empty").getByRole("button").count(), 0);
  await oldContainer.press("Enter");
  await button(page, "Add dummy container").click();
  const dummyTier = button(contents, "DUMMY-YARD-1");
  await dummyTier.waitFor();
  await details.getByText("Not accessible", {exact: true}).waitFor();
  await dummyTier.click();
  await details.getByText("Accessible", {exact: true}).waitFor();
  await button(details, "Add to shift plan").click();
  await button(page, "Clear shift plan").click();
  await oldContainer.click();
  await button(page, "Place container").waitFor();
  await oldContainer.press("Enter");
  await details.waitFor({state: "hidden"});

  await button(page, "Add container").click();
  const form = page.locator("#inbound-add-form");
  await form.getByRole("checkbox", {name: "Dummy container"}).check();
  await form.getByRole("combobox", {name: "Size", exact: true}).selectOption("20");
  await button(page, "Add to queue").click();
  await feedback(page, "DUMMY-INBOUND-2 added to the inbound queue.").waitFor();

  await button(page, "Place container").click();
  await status.filter({hasText: "#2 DUMMY-INBOUND-2"}).waitFor();
  const pairedStack = page.getByRole("button", {name: /^Block A, row \d, Slots \d\dâ€“\d\d,/});
  await pairedStack.click();
  assert.equal(await contents.getByText("View trace", {exact: true}).count(), 0);
  await button(contents, "NEW01").click();
  await details.getByText("40 ft", {exact: true}).waitFor();
  const viewTrace = button(details, "View trace for NEW01");
  assert.equal(await viewTrace.textContent(), "View trace");
  assert.deepEqual(await details.locator(".yard-tier-actions button").allTextContents(),
    ["Queue move container", "Add to shift plan", "View trace"]);
  await viewTrace.click();
  await status.filter({hasText: "#1 NEW01 placed"}).waitFor();
  assert.equal(await assignment.inputValue(), "0");
  assert.equal(await assignment.evaluate(select => select === document.activeElement), true);
  assert.equal(await pairedStack.getAttribute("aria-pressed"), "true");
  assert.equal(await details.isVisible(), true);

  await assignment.selectOption("current");
  await button(page, "Place container").click();
  await status.filter({hasText: "#2 DUMMY-INBOUND-2 placed"}).waitFor();
  await button(contents, "DUMMY-INBOUND-2").click();
  await details.getByRole("heading", {name: "Container details Â· DUMMY-INBOUND-2"}).waitFor();
  await details.getByText("20 ft", {exact: true}).waitFor();
  assert.equal(await details.getByText("View trace", {exact: true}).count(), 0);
});

test("queue move is disabled for buried containers and makes an accessible container the next arrival", async t => {
  const page = await openPreview(t, 1, {width: 390, height: 900}, {shiftTarget: true});
  const contents = page.locator(".yard-tier-table");
  const details = page.locator(".yard-tier-table + .yard-container-details");
  const queueMove = button(details, "Queue move container");
  const stack = page.getByRole("button", {name: /^Block A, row 1, Slots 01â€“02,/});
  await stack.click();
  await button(contents, "OLD").click();
  await details.getByText("Not accessible", {exact: true}).waitFor();
  assert.equal(await queueMove.isDisabled(), true);
  assert.deepEqual(await cardIds(page).allTextContents(), ["NEW01"]);

  await button(contents, "UPPER").click();
  await details.getByText("Accessible", {exact: true}).waitFor();
  assert.equal(await queueMove.isEnabled(), true);
  await queueMove.click();
  await page.getByText(/UPPER moved to the front of the inbound queue/).waitFor();
  assert.deepEqual(await cardIds(page).allTextContents(), ["UPPER", "NEW01"]);
  assert.deepEqual(await page.locator('.inbound-card[aria-current="step"] strong').allTextContents(), ["UPPER"]);
  assert.match(await stack.getAttribute("aria-label"), /2\/3 tiers occupied/);
  assert.equal(await button(contents, "UPPER").count(), 0);
  await cardIds(page).first().locator("..").focus();
  const queuedDetails = await containerDetails(page);
  assert.deepEqual([queuedDetails.Size, queuedDetails.Weight, queuedDetails.Source], ["40 ft", "100", "Yard move"]);
  await button(page, "Place container").click();
  await page.locator('.inbound-card[aria-current="step"]').getByText("NEW01", {exact: true}).waitFor();
  assert.equal(await page.locator(".inbound-card.inbound-placed strong").textContent(), "UPPER");
});

test("queue move reopens a finished inbound queue and retains the container's earlier trace", async t => {
  const page = await openPreview(t, 1);
  const assignment = page.getByRole("combobox", {name: "View assignment"});
  await button(page, "Place container").click();
  await page.getByText(/Simulation complete.*1 placed/).waitFor();
  await page.locator(".yard-tile.yard-placed").click();
  await button(page.locator(".yard-tier-table"), "NEW01").click();
  await button(page, "Queue move container").click();
  await page.getByText(/NEW01 moved to the front of the inbound queue/).waitFor();
  assert.deepEqual(await cardIds(page).allTextContents(), ["NEW01", "NEW01"]);
  assert.equal(await page.locator('.inbound-card[aria-current="step"]').getAttribute("value"), "2");
  assert.equal(await assignment.inputValue(), "current");
  await assignment.selectOption("0");
  await page.locator(".simulation-outcome [role=status]").getByText(/#1 NEW01 placed/).waitFor();
  await assignment.selectOption("current");
  await button(page, "Place container").click();
  await page.getByText(/Simulation complete.*2 placed/).waitFor();
});

test("the shift plan displays lift order without staging destinations or equipment", async t => {
  const operations = [];
  const page = await openPreview(t, 0, {width: 1200, height: 900}, {
    shiftTarget: true, onRequest: op => operations.push(op),
    configToml: '[heuristic]\nenable_equipment_distance = false\nenable_delta_container_mass = false\nenable_size_cluster = false\n'
  });
  const map = page.getByRole("region", {name: "Top-down yard map"});
  const panel = page.locator(".yard-map-scroll + .yard-shift-plan");
  const idle = panel.getByText("Select a container and choose Add to shift plan.");
  const tierContents = page.locator(".yard-tier-table");
  await idle.waitFor();
  await map.getByRole("button", {name: /^Block A, row 1, Slots 01â€“02,/}).click();
  await button(tierContents, "OLD").click();
  const trigger = button(page, "Add to shift plan");
  assert.equal(await panel.isVisible(), true);
  await trigger.click();
  await panel.getByText("Choose Start planning to calculate the lift order.").waitFor();
  assert.equal(await trigger.isDisabled(), true);
  assert.equal(await button(panel, "Start planning").textContent(), "Start planning");
  assert.deepEqual(operations.filter(op => op.startsWith("container_shift_")), []);
  await button(panel, "Start planning").click();
  await panel.getByText("Clearance order ready Â· 2 shifts").waitFor();
  assert.deepEqual(operations.filter(op => op.startsWith("container_shift_")), ["container_shift_clearance"]);
  assert.equal(await button(panel, "Find staging locations").count(), 0);
  assert.equal(await panel.getByRole("combobox").count(), 0);
  assert.equal(await panel.getByRole("columnheader", {name: "Equipment"}).count(), 0);
  assert.equal(await panel.getByRole("columnheader", {name: "Set down"}).count(), 0);
  assert.deepEqual(await panel.locator("tbody tr td:nth-child(2)").allTextContents(), ["UPPER", "LOWER", "OLD"]);
  await button(panel, "Show lift 1 for UPPER").click();
  assert.equal(await map.locator(".yard-shift-marker").count(), 1);
  await button(page, "Block A settings").click();
  const settings = page.getByRole("dialog", {name: "Block A settings"});
  const rowSettings = settings.getByRole("group", {name: "Row", exact: true});
  await rowSettings.getByRole("switch", {name: "Enable", exact: true}).check();
  await rowSettings.getByText(/Active preference/).waitFor();
  await button(settings, "Close").click();
  await panel.getByText("Choose Start planning to calculate the lift order.").waitFor();
  await button(panel, "Start planning").click();
  await panel.getByText("Clearance order ready Â· 2 shifts").waitFor();
  const rows = panel.locator("tbody tr");
  await button(panel, "Show lift 2 for LOWER").click();
  assert.equal(await map.locator(".yard-shift-marker").count(), 1);
  await button(panel, "Clear shift plan").click();
  await idle.waitFor();
  assert.equal(await map.locator(".yard-shift-marker").count(), 0);
  assert.equal(await trigger.evaluate(node => node === document.activeElement), true);

  await button(tierContents, "UPPER").click();
  await trigger.click();
  await button(panel, "Start planning").click();
  await panel.getByText("Clearance order ready Â· no shifts needed", {exact: true}).waitFor();
  assert.equal(await rows.count(), 1);
  page.once("dialog", dialog => dialog.accept());
  await button(page, "Remove top container").click();
  await idle.waitFor();
  await button(tierContents, "OLD").click();
  await trigger.click();
  await button(panel, "Start planning").click();
  await panel.getByText("Clearance order ready Â· 1 shift").waitFor();
  assert.equal(await rows.count(), 2);
});

test("adding a shift target replaces the previous target and its lift order", async t => {
  const page = await openPreview(t, 0, {width: 1200, height: 900}, {shiftTarget: true});
  const panel = page.locator(".yard-shift-plan");
  const queue = panel.getByRole("list", {name: "Shift target"});
  await page.getByRole("button", {name: /^Block A, row 1, Slots 01â€“02,/}).click();
  await button(page.locator(".yard-tier-table"), "OLD").click();
  await button(page, "Add to shift plan").click();
  await button(panel, "Start planning").click();
  await panel.getByText("Clearance order ready Â· 2 shifts").waitFor();
  await button(page.locator(".yard-tier-table"), "LOWER").click();
  await button(page, "Add to shift plan").click();
  assert.deepEqual(await queue.locator("strong").allTextContents(), ["LOWER"]);
  assert.equal(await panel.locator("tbody tr").count(), 0);
  assert.equal(await button(panel, "Stage shift plan").count(), 0);
  await button(panel, "Start planning").click();
  await panel.getByText("Clearance order ready Â· 1 shift", {exact: true}).waitFor();
  assert.deepEqual(await panel.locator("tbody tr td:nth-child(2)").allTextContents(), ["UPPER", "LOWER"]);
});

test("one staged shift shows initial coordinates and honors equipment overrides", async t => {
  const operations = [];
  const page = await openPreview(t, 2, {width: 1200, height: 900}, {
    shiftTarget: true, equipmentChoices: "open", twoShiftTargets: true, onRequest: op => operations.push(op),
    configToml: '[feasibility]\nmax_support_weight_percent = 110\n',
  });
  const panel = page.locator(".yard-shift-plan");
  const queue = page.locator(".inbound-track");
  await page.getByRole("button", {name: /^Block A, row 1, Slots 01–02,/}).click();
  await button(page.locator(".yard-tier-table"), "OLD").click();
  await button(page, "Add to shift plan").click();
  async function actionPositions(name) {
    const positions = [];
    for (const width of [320, 1200]) {
      await page.setViewportSize({width, height: 900});
      positions.push(await button(panel, name).evaluate(control => {
        const bounds = control.getBoundingClientRect();
        const section = control.closest(".yard-shift-plan").getBoundingClientRect();
        return [bounds.x - section.x, bounds.y - section.y, bounds.width, bounds.height];
      }));
    }
    return positions;
  }
  const startPositions = await actionPositions("Start planning");
  await button(panel, "Start planning").press("Enter");
  const stagePlan = button(panel, "Stage shift plan");
  await stagePlan.waitFor();
  assert.equal(await stagePlan.evaluate(control => control === document.activeElement), true);
  assert.equal(await button(panel, "Start planning").count(), 0);
  assert.deepEqual(await actionPositions("Stage shift plan"), startPositions);
  await stagePlan.click();
  const groups = queue.locator(":scope > .inbound-shift-group");
  await groups.first().waitFor();
  const lockEquipment = page.getByRole("checkbox", {name: "Lock equipment to assigned blocks"});
  await page.locator('.simulation-equipment-lock input[data-access-locked="true"]').waitFor();
  assert.equal(await lockEquipment.isDisabled(), true);
  assert.deepEqual(await groups.locator(".inbound-shift-header strong").allTextContents(), [
    "Shifting for OLD",
  ]);
  const staged = groups.locator(".inbound-move-order");
  assert.deepEqual(await staged.locator("strong").allTextContents(), ["UPPER", "LOWER"]);
  const pickup = groups.locator(".inbound-lift-on");
  assert.deepEqual(await groups.locator(".inbound-card strong").allTextContents(), ["UPPER", "LOWER", "OLD"]);
  await pickup.getByText("#3 · Lift on / delete", {exact: true}).waitFor();
  await pickup.getByText("From A · Row 1 · Slots 1–2 · Tier 1", {exact: true}).waitFor();
  assert.equal(operations.includes("container_shift_plan"), false);
  assert.equal(await staged.getByText("Destination assigned when current").count(), 0);
  assert.deepEqual(await staged.locator(".inbound-meta").allTextContents(), [
    "From A · Row 1 · Slots 1–2 · Tier 3", "From A · Row 1 · Slots 1–2 · Tier 2",
  ]);
  const sourceStack = page.getByRole("button", {name: /^Block A, row 1, Slots 01–02,/});
  await sourceStack.getByText("From", {exact: true}).waitFor();
  assert.equal(await groups.locator('.inbound-card[draggable="true"]').count(), 0);
  await page.locator(".inbound-queue").getByText("2 move orders · 1 lift-on order · 2 inbound containers", {exact: true}).waitFor();
  await page.getByRole("button", {name: /^Block B, row 1, Slots 01–02,/}).click();
  await button(page.locator(".yard-tier-table"), "OTHER").click();
  await button(page, "Add to shift plan").click();
  await panel.getByText("Finish the staged shift before planning another.").waitFor();
  assert.equal(await button(panel, "Start planning").isDisabled(), true);
  assert.deepEqual(await queue.locator(":scope > .inbound-card strong").allTextContents(), ["NEW01", "NEW02"]);
  await staged.first().focus();
  assert.equal(await button(page, "Move to end").isDisabled(), true);
  assert.equal(await button(page, "Delete container").isDisabled(), true);
  await queue.locator(":scope > .inbound-card").last().focus();
  await button(page, "Move to front").click();
  await queue.locator(":scope > .inbound-card").first().getByText("NEW02").waitFor();
  assert.deepEqual(await staged.locator("strong").allTextContents(), ["UPPER", "LOWER"]);
  await button(page, "Run to end").click();
  const runDialog = page.getByRole("dialog", {name: "Equipment for this run"});
  await runDialog.getByRole("combobox").selectOption("RTG2");
  await button(runDialog, "Start run").click();
  await page.getByText("RTG2 cannot lift UPPER at its current location.", {exact: true}).waitFor();
  assert.equal(await staged.getByText(/Moved/).count(), 0);
  const equipment = page.getByRole("combobox", {name: "Suggested assignment equipment"});
  await equipment.selectOption("SL1");
  await page.locator(".simulation-outcome").getByText(/UPPER · SL1 · /).waitFor();
  for (let index = 0; index < 2; index++) {
    await button(page, "Execute move order").click();
    await staged.nth(index).getByText(/Moved/).waitFor();
  }
  await queue.locator('[aria-current="step"]').getByText("OLD", {exact: true}).waitFor();
  assert.equal(await button(panel, "Start planning").isDisabled(), true);
  await pickup.focus();
  assert.equal(await button(page, "Delete container").isDisabled(), true);
  await equipment.selectOption("RTG2");
  const liftOn = button(page, "Lift on / delete container");
  await page.getByText(/#3 OLD · RTG2 cannot lift OLD at its current location/).waitFor();
  assert.equal(await liftOn.isDisabled(), true);
  await button(page.locator(".yard-tier-table"), "OLD").waitFor();
  await equipment.selectOption("");
  await liftOn.click();
  await pickup.getByText(/Removed/).waitFor();
  await queue.locator('[aria-current="step"]').getByText("NEW02").waitFor();
  await page.locator('.simulation-equipment-lock input[data-access-locked="false"]:enabled').waitFor();
  assert.equal(await page.locator(".yard-shift-marker").getByText("From", {exact: true}).count(), 0);
  await feedback(page, "3 of 5 processed · 2 placed · 1 removed").waitFor();
  await page.getByLabel("View assignment").selectOption("2");
  await page.getByText(/#3 OLD removed · Block A · Row 1 · Slots 1–2 · Tier 1/).waitFor();
  await button(panel, "Start planning").click();
  await panel.getByText(/^Clearance order ready · [1-9]/).waitFor();
});

test("an accessible shift target can be queued and lifted on by Run to end", async t => {
  const page = await openPreview(t, 0);
  const panel = page.locator(".yard-shift-plan");
  const stack = page.getByRole("button", {name: /^Block A, row 1, Slot 01,/});
  await stack.click();
  await button(page.locator(".yard-tier-table"), "OLD").click();
  await button(page, "Add to shift plan").click();
  await button(panel, "Start planning").click();
  await panel.getByText("Clearance order ready Â· no shifts needed", {exact: true}).waitFor();
  await button(panel, "Stage shift plan").click();
  await page.locator('[aria-current="step"].inbound-lift-on').getByText("OLD", {exact: true}).waitFor();
  await button(page.locator(".yard-tier-table"), "OLD").waitFor();
  await button(page, "Run to end").click();
  await button(runEquipmentDialog(page), "Start run").click();
  await feedback(page, "Simulation complete Â· 0 placed Â· 1 removed Â· 0 unplaced Â· 0 invalid").waitFor();
  await page.locator(".inbound-lift-on").getByText("RTG1 Â· Removed", {exact: true}).waitFor();
  await page.getByRole("button", {name: /^Block A, row 1, Slot 01, 0\//}).waitFor();
});

for (const kind of ["RTG", "RS", "SL"]) {
  test(`${kind} buffer returns appear as move orders after lift-on`, t => checkBufferReturns(t, kind));
}

async function checkBufferReturns(t, bufferEquipment) {
  const page = await openPreview(t, 1, undefined, {shiftTarget: true, bufferEquipment});
  const panel = page.locator(".yard-shift-plan");
  const group = page.getByRole("list", {name: "Shifting operations for OLD"});
  const grid = page.getByRole("table", {name: "Stack grid for block A"});
  const buffer = grid.locator(".yard-buffer-row");
  const stack = grid.getByRole("button", {name: /^Block A, row 1, Slots 01â€“02,/});
  const bufferStack = buffer.getByRole("button", {name: /^Block A, temporary buffer, Slots 01â€“02,/});
  const inspector = page.locator(".yard-inspector");
  await stack.click();
  await button(page.locator(".yard-tier-table"), "OLD").click();
  await button(page, "Add to shift plan").click();
  await button(panel, "Start planning").click();
  await button(panel, "Stage shift plan").click();
  await buffer.getByText("Proposed Â· Tier 1").waitFor();
  await buffer.locator('td[colspan="2"]').getByText("0/âˆž", {exact: true}).waitFor();
  await stack.focus();
  await stack.press("ArrowDown");
  assert.equal(await bufferStack.evaluate(tile => tile === document.activeElement), true);
  assert.equal(await bufferStack.getAttribute("aria-pressed"), "true");
  await inspector.getByText("UPPER (proposed)", {exact: true}).waitFor();
  assert.equal(await inspector.getByRole("button").count(), 0);
  await bufferStack.press("ArrowUp");
  assert.equal(await stack.evaluate(tile => tile === document.activeElement), true);
  await button(page, "Execute move order").click();
  await buffer.getByText("Proposed Â· Tier 2").waitFor();
  await group.getByText("#4 Â· Return move order", {exact: true}).waitFor();
  assert.deepEqual(await group.locator(".inbound-card strong").allTextContents(), ["UPPER", "LOWER", "OLD", "UPPER"]);
  await button(page, "Execute move order").click();
  await bufferStack.getByText("2/âˆž", {exact: true}).waitFor();
  await bufferStack.click();
  await inspector.getByText("2 occupied Â· No tier limit", {exact: true}).waitFor();
  const tiers = inspector.locator(".yard-tier-table tbody tr");
  assert.deepEqual(await tiers.locator("td:nth-child(2)").allTextContents(), ["LOWER", "UPPER"]);
  assert.deepEqual(await tiers.locator("td:nth-child(3)").allTextContents(), ["40 ft", "40 ft"]);
  assert.deepEqual(await tiers.locator("td:nth-child(7)").allTextContents(), ["100", "100"]);
  assert.equal(await inspector.getByRole("button").count(), 0);
  await group.getByText("#5 Â· Return move order", {exact: true}).waitFor();
  assert.deepEqual(await group.locator(".inbound-card strong").allTextContents(), ["UPPER", "LOWER", "OLD", "LOWER", "UPPER"]);
  await page.locator(".inbound-queue").getByText("4 move orders Â· 1 lift-on order Â· 1 inbound container", {exact: true}).waitFor();
  const returns = page.getByRole("table", {name: "Returns after lift-on"});
  await returns.waitFor();
  assert.deepEqual(await returns.locator("tbody tr td:first-child").allTextContents(), ["LOWER", "UPPER"]);
  await button(page, "Lift on / delete container").click();
  await group.locator('[aria-current="step"]').getByText("LOWER", {exact: true}).waitFor();
  await bufferStack.getByText("2/âˆž", {exact: true}).waitFor();
  await button(page, "Execute move order").click();
  await group.locator('[aria-current="step"]').getByText("UPPER", {exact: true}).waitFor();
  await bufferStack.getByText("1/âˆž", {exact: true}).waitFor();
  await button(page, "Execute move order").click();
  await buffer.waitFor({state: "hidden"});
  await page.locator('.inbound-card[aria-current="step"]').getByText("NEW01", {exact: true}).waitFor();
  await stack.click();
  await button(page.locator(".yard-tier-table"), "UPPER").waitFor();
  assert.equal(await button(page.locator(".yard-tier-table"), "OLD").count(), 0);
}

test("equipment can be relocated beside the placement controls before and after the queue runs", async t => {
  const operations = [];
  const page = await openPreview(t, 1, undefined, {equipmentChoices: "relocation", onRequest: op => operations.push(op)});
  const controls = page.getByRole("group", {name: "Simulation controls"});
  const relocate = button(controls, "Relocate equipment");
  const lockEquipment = controls.getByRole("checkbox", {name: "Lock equipment to assigned blocks"});
  const forcedEquipment = page.getByRole("combobox", {name: "Suggested assignment equipment"});
  const spareOption = forcedEquipment.locator("option").filter({hasText: /^SPARE$/});
  const dialog = page.getByRole("dialog", {name: "Relocate equipment"});
  const equipment = dialog.getByRole("combobox", {name: "Equipment", exact: true});
  const destination = dialog.getByRole("combobox", {name: "Destination block", exact: true});
  const row = dialog.getByRole("spinbutton", {name: "Row", exact: true});
  const slot = dialog.getByRole("spinbutton", {name: "Slot", exact: true});
  function block(code) {
    return page.locator(".yard-block").filter({has: page.getByRole("heading", {name: "Block " + code, exact: true})});
  }
  async function move(blockCode, rowNumber, slotNumber) {
    await destination.selectOption({label: blockCode});
    await row.fill(rowNumber);
    await slot.fill(slotNumber);
    await button(dialog, "Relocate").click();
    await dialog.waitFor({state: "hidden"});
  }
  async function checkLocation(blockCode, rowNumber, slotNumber) {
    await dialog.getByRole("status").getByText(`Currently at block ${blockCode}, row ${rowNumber}, slot ${slotNumber}.`).waitFor();
    assert.equal(await destination.locator("option:checked").textContent(), blockCode);
    assert.equal(await row.inputValue(), rowNumber);
    assert.equal(await slot.inputValue(), slotNumber);
  }

  await button(controls, "Place container").waitFor();
  assert.equal(await relocate.evaluate(control => control.previousElementSibling.tagName), "STRONG");
  assert.equal(await lockEquipment.isChecked(), false);
  await spareOption.waitFor({state: "attached"});
  await forcedEquipment.selectOption("SPARE");
  await lockEquipment.check();
  await page.locator(".simulation-outcome").getByRole("status").getByText(/No stack qualified for SPARE/).waitFor();
  assert.equal(await forcedEquipment.inputValue(), "SPARE");
  assert.equal(await spareOption.evaluate(option => option.disabled), true);
  await button(controls, "Run to end").click();
  const runDialog = runEquipmentDialog(page);
  assert.equal(await runDialog.locator("option").filter({hasText: /^SPARE$/}).evaluate(option => option.disabled), true);
  await button(runDialog, "Cancel").click();
  await relocate.click();
  await equipment.selectOption("RTG1");
  await checkLocation("A", "1", "1");
  await equipment.selectOption("SPARE");
  await dialog.getByRole("status").getByText("No current location set. Enter a destination.").waitFor();
  assert.deepEqual(await Promise.all([destination.inputValue(), row.inputValue(), slot.inputValue()]), ["", "", ""]);
  await equipment.selectOption("RTG1");
  await checkLocation("A", "1", "1");
  await dialog.getByText("Rows 1–2 · Slots 1–4", {exact: true}).waitFor();
  await destination.selectOption({label: "B"});
  await dialog.getByText("Rows 1–3 · Slots 1–2", {exact: true}).waitFor();
  await row.fill("0");
  await slot.fill("3");
  assert.equal(await row.evaluate(input => input.validity.rangeUnderflow), true);
  assert.equal(await slot.evaluate(input => input.validity.rangeOverflow), true);
  await button(dialog, "Relocate").click();
  assert.equal(await dialog.isVisible(), true);
  assert.equal(operations.includes("relocate_equipment"), false);
  await move("B", "3", "2");
  assert.equal(operations.includes("update_equipment_scope"), true);
  assert.equal(await lockEquipment.isChecked(), true);
  await block("B").getByText("Equipment: RTG1", {exact: true}).waitFor();
  await block("A").getByText("Equipment: RS1, SL1", {exact: true}).waitFor();
  await controls.getByText("RTG1 moved to block B, row 3, slot 2.").waitFor();
  assert.equal(await page.locator('.inbound-card[aria-current="step"] strong').textContent(), "NEW01");

  await relocate.click();
  await equipment.selectOption("SPARE");
  await move("B", "1", "1");
  await forcedEquipment.locator("option:enabled").filter({hasText: /^SPARE$/}).waitFor({state: "attached"});
  await forcedEquipment.selectOption("SL1");
  await button(controls, "Place container").click();
  await controls.getByText(/Simulation complete/).waitFor();
  await relocate.click();
  await equipment.selectOption("RTG1");
  await checkLocation("B", "3", "2");
  await move("A", "1", "1");
  await block("A").getByText(/^Equipment: RTG1/).waitFor();
});

test("simulation action buttons keep their positions when labels and visibility change", async t => {
  const page = await openPreview(t, 3);
  const trace = button(page, "View trace");
  const manual = button(page, "Use manual input");
  const engine = button(page, "Use engine recommendation");
  async function actionBounds() {
    const layouts = [];
    for (const width of [900, 1200]) {
      await page.setViewportSize({width, height: 900});
      layouts.push(await page.locator(".simulation-actions button:not(.simulation-more), .simulation-delay").evaluateAll(controls => {
        const toolbar = controls[0].closest(".simulation-controls").getBoundingClientRect();
        return controls.map(control => {
          const bounds = control.getBoundingClientRect();
          return [bounds.x - toolbar.x, bounds.y - toolbar.y, bounds.width, bounds.height];
        });
      }));
    }
    return layouts;
  }

  await manual.waitFor();
  assert.equal(await trace.count(), 0);
  const initial = await actionBounds();
  await manual.click();
  await engine.waitFor();
  assert.deepEqual(await actionBounds(), initial);
  await engine.click();

  await button(page, "Place container").click();
  await trace.waitFor();
  await manual.waitFor();
  assert.deepEqual(await actionBounds(), initial);

  await trace.click();
  const assignments = page.getByRole("combobox", {name: "View assignment", exact: true});
  assert.equal(await assignments.evaluate(select => {
    const toolbar = document.querySelector(".simulation-controls");
    return select === document.activeElement && select.getBoundingClientRect().top >= toolbar.getBoundingClientRect().bottom;
  }), true);
  await assignments.selectOption("0");
  assert.equal(await manual.count(), 0);
  assert.deepEqual(await actionBounds(), initial);

  await assignments.selectOption("current");
  const delay = page.getByRole("spinbutton", {name: "Delay (s)", exact: true});
  await delay.fill("60");
  await button(page, "Run").click();
  await button(runEquipmentDialog(page), "Start run").click();
  await feedback(page, "2 of 3 processed · 2 placed").waitFor();
  assert.equal(await delay.isDisabled(), true);
  assert.deepEqual(await actionBounds(), initial);
  await button(page, "Pause").click();
  await page.locator(".simulation-delay input:enabled").waitFor();
  assert.deepEqual(await actionBounds(), initial);

  await button(page, "Run to end").click();
  await button(runEquipmentDialog(page), "Start run").click();
  await page.getByText(/Simulation complete/).waitFor();
  assert.deepEqual(await actionBounds(), initial);
});

test("timed run focuses the next placement during the configured delay", async t => {
  const page = await openPreview(t, 5, undefined, {firstSize: "40", invalidPosition: 2});
  const run = button(page, "Run");
  const pause = button(page, "Pause");
  const delay = page.getByRole("spinbutton", {name: "Delay (s)", exact: true});
  const selectedSuggestion = page.locator('.yard-tile.yard-trace-winner[aria-pressed="true"]');
  async function expectNextPlacement(position) {
    await page.locator(".simulation-outcome [role=status]").filter({hasText: "#" + position + " NEW0" + position}).waitFor();
    assert.match(await selectedSuggestion.getAttribute("aria-description"), /Suggested placement/);
  }
  await run.waitFor();
  assert.match(await selectedSuggestion.getAttribute("class"), /yard-trace-pair/);
  assert.equal(await delay.inputValue(), "1");
  await page.clock.install();
  await page.clock.pauseAt(Date.now() + 60_000);
  await page.evaluate(() => {
    const step = globalThis.stepStackingSimulation;
    globalThis.requestedSteps = [];
    globalThis.stepStackingSimulation = request => {
      requestedSteps.push(request.position);
      return step(request);
    };
  });
  const requestedSteps = () => page.evaluate(() => globalThis.requestedSteps);

  await run.evaluate(button => button.click());
  await button(runEquipmentDialog(page), "Start run").evaluate(button => button.click());
  await expectNextPlacement(3);
  assert.doesNotMatch(await selectedSuggestion.getAttribute("class"), /yard-trace-pair/);
  assert.equal(await pause.isEnabled(), true);
  assert.equal(await delay.isDisabled(), true);
  await page.clock.runFor(999);
  assert.deepEqual(await requestedSteps(), [1, 2]);
  await page.clock.runFor(1);
  await expectNextPlacement(4);

  await pause.evaluate(button => button.click());
  await page.locator(".simulation-delay input:enabled").waitFor();
  await page.clock.runFor(5000);
  assert.deepEqual(await requestedSteps(), [1, 2, 3]);

  await delay.fill("0.25");
  await run.evaluate(button => button.click());
  await button(runEquipmentDialog(page), "Start run").evaluate(button => button.click());
  await expectNextPlacement(5);
  await page.clock.runFor(249);
  assert.deepEqual(await requestedSteps(), [1, 2, 3, 4]);
  await page.clock.runFor(1);
  await feedback(page, "5 of 5 processed Â· 4 placed").waitFor();
  await page.clock.runFor(250);
  await feedback(page, "Simulation complete Â· 4 placed Â· 0 unplaced Â· 1 invalid").waitFor();
  assert.deepEqual(await requestedSteps(), [1, 2, 3, 4, 5]);
});

test("Run to end pauses after the current step and resumes from the next row", async t => {
  const page = await openPreview(t, 3);
  await page.evaluate(() => {
    const step = globalThis.stepStackingSimulation;
    globalThis.requestedSteps = [];
    globalThis.stepStackingSimulation = async request => {
      requestedSteps.push(request.position);
      const result = await step(request);
      if (request.position === 1) {
        await new Promise(resolve => { globalThis.finishFirstStep = resolve; });
      }
      return result;
    };
  });

  const run = button(page, "Run to end");
  const pause = button(page, "Pause");
  const requestedSteps = () => page.evaluate(() => globalThis.requestedSteps);
  await run.click();
  await button(runEquipmentDialog(page), "Start run").click();
  await page.waitForFunction(() => typeof globalThis.finishFirstStep === "function");
  assert.equal(await pause.isEnabled({timeout: 2000}), true);
  assert.equal(await pause.evaluate(control => control === document.activeElement), true);
  await pause.click();
  assert.equal(await pause.isDisabled(), true);
  await page.evaluate(() => globalThis.finishFirstStep());

  await feedback(page, "1 of 3 processed Â· 1 placed").waitFor();
  await page.locator(".simulation-delay input:enabled").waitFor();
  await page.locator('.inbound-card[aria-current="step"]').getByText("NEW02", {exact: true}).waitFor();
  assert.deepEqual(await requestedSteps(), [1]);

  await run.click();
  await button(runEquipmentDialog(page), "Start run").click();
  await feedback(page, "Simulation complete Â· 3 placed Â· 0 unplaced Â· 0 invalid").waitFor();
  assert.deepEqual(await requestedSteps(), [1, 2, 3]);
});

test("automatic runs hold a wake lock while visible and release it when paused or completed", async t => {
  const page = await openPreview(t, 3);
  await page.evaluate(() => {
    globalThis.requestedWakeLocks = [];
    Object.defineProperty(navigator, "wakeLock", {value: {
      async request(type) {
        const lock = {type, released: false, async release() { this.released = true; }};
        requestedWakeLocks.push(lock);
        return lock;
      }
    }});
  });
  const locks = () => page.evaluate(() => requestedWakeLocks.map(({type, released}) => [type, released]));
  const delay = page.getByRole("spinbutton", {name: "Delay (s)", exact: true});
  await delay.fill("60");
  await button(page, "Run").click();
  assert.deepEqual(await locks(), []);
  await button(runEquipmentDialog(page), "Start run").click();
  await feedback(page, "1 of 3 processed Â· 1 placed").waitFor();
  assert.deepEqual(await locks(), [["screen", false]]);

  await page.evaluate(async () => {
    const visibility = state => {
      Object.defineProperty(document, "visibilityState", {configurable: true, value: state});
      document.dispatchEvent(new Event("visibilitychange"));
    };
    await requestedWakeLocks[0].release();
    visibility("hidden");
    visibility("visible");
  });
  assert.deepEqual(await locks(), [["screen", true], ["screen", false]]);
  await button(page, "Pause").click();
  await page.locator(".simulation-delay input:enabled").waitFor();
  assert.deepEqual(await locks(), [["screen", true], ["screen", true]]);

  await button(page, "Run to end").click();
  await button(runEquipmentDialog(page), "Start run").click();
  await feedback(page, "Simulation complete Â· 3 placed Â· 0 unplaced Â· 0 invalid").waitFor();
  assert.deepEqual(await locks(), [["screen", true], ["screen", true], ["screen", true]]);
});

test("a wake lock granted after a run fails is released", async t => {
  const page = await openPreview(t, 2);
  await page.evaluate(() => {
    Object.defineProperty(navigator, "wakeLock", {value: {
      request() {
        return new Promise(resolve => { globalThis.grantWakeLock = resolve; });
      }
    }});
    globalThis.stepStackingSimulation = async () => { throw new Error("Simulation step failed."); };
  });
  await button(page, "Run to end").click();
  await button(runEquipmentDialog(page), "Start run").click();
  await feedback(page, "Simulation step failed.").waitFor();
  assert.equal(await page.evaluate(async () => {
    const lock = {released: false, async release() { this.released = true; }};
    grantWakeLock(lock);
    await Promise.resolve();
    return lock.released;
  }), true);
});

for (const mode of ["Run", "Run to end"]) {
  test(mode + " prompts before using one machine for every assignment", async t => {
    const page = await openPreview(t, 3, undefined, {equipmentChoices: "open"});
    const run = button(page, mode);
    const dialog = runEquipmentDialog(page);
    const equipment = dialog.getByRole("combobox", {name: "Equipment", exact: true});
    const block = page.locator(".yard-block").filter({has: page.getByRole("heading", {name: "Block B", exact: true})});
    const deadSpace = block.locator(".yard-dead-space span");
    const expectedCounts = ["Dead Space (RS) 0", "Dead Space (RTG) 0", "Dead Space (SL) 0"];
    await block.getByText("Equipment: RTG2", {exact: true}).waitFor();
    assert.deepEqual(await deadSpace.allTextContents(), expectedCounts);
    await run.click();
    assert.equal(await equipment.locator("option:checked").textContent(), "Use engine-recommended equipment");
    await equipment.selectOption("RTG2");
    await button(dialog, "Cancel").click();
    await dialog.waitFor({state: "hidden"});
    await feedback(page, "0 of 3 processed Â· 0 placed").waitFor();

    await page.evaluate(() => {
      const step = globalThis.stepStackingSimulation;
      globalThis.batchPlacements = [];
      globalThis.stepStackingSimulation = async request => {
        const outcome = await step(request);
        batchPlacements.push([outcome.forced_equipment_code, outcome.placement?.equipment, outcome.placement?.block]);
        return outcome;
      };
    });
    const delay = page.getByRole("spinbutton", {name: "Delay (s)", exact: true});
    if (mode === "Run") await delay.fill("60");
    await run.click();
    await equipment.selectOption("RTG2");
    await button(dialog, "Start run").click();
    if (mode === "Run") {
      const suggestedEquipment = page.getByRole("combobox", {name: "Suggested assignment equipment", exact: true});
      await suggestedEquipment.locator("option:checked").filter({hasText: /^RTG2$/}).waitFor({state: "attached"});
      assert.deepEqual(await deadSpace.allTextContents(), expectedCounts);
      await button(page, "Pause").click();
      await suggestedEquipment.locator('option:checked[value=""]').waitFor({state: "attached"});
      await delay.fill("0");
      await run.click();
      await equipment.selectOption("RTG2");
      await button(dialog, "Start run").click();
    }
    await feedback(page, "Simulation complete Â· 3 placed Â· 0 unplaced Â· 0 invalid").waitFor();
    assert.deepEqual(await page.evaluate(() => globalThis.batchPlacements),
      Array.from({length: 3}, () => ["RTG2", "RTG2", "B"]));
    assert.deepEqual(await deadSpace.allTextContents(), expectedCounts);
  });
}

test("using the selected 40 ft pair matches selecting its coordinate from the dropdowns", async t => {
  const page = await openPreview(t, 0);
  await button(page, "Add container").click();
  const form = page.locator("#inbound-add-form");
  await form.getByRole("textbox", {name: "Container ID", exact: true}).fill("ALT40");
  await form.getByRole("combobox", {name: "Size", exact: true}).selectOption("40");
  await button(page, "Add to queue").click();
  await feedback(page, "ALT40 added to the inbound queue.").waitFor();
  const status = page.locator(".simulation-outcome [role=status]");
  const recommendation = await status.textContent();

  await page.locator(".yard-trace-candidate.yard-trace-pair:not(.yard-trace-pair-anchor)").first().click();
  const selectedStack = page.locator('.yard-tile[aria-pressed="true"]');
  const selectedLabel = await selectedStack.getAttribute("aria-label");
  await button(page, "Use manual input").click();
  await page.getByRole("heading", {name: "Manual assignment", exact: true}).waitFor();
  assert.equal(await selectedStack.getAttribute("aria-label"), selectedLabel);
  const picker = page.locator("#alternate-location");
  const select = label => picker.getByRole("combobox", {name: label, exact: true});
  const autoTier = picker.getByRole("switch", {name: "Auto-select open tier"});
  const useSelected = button(page, "Use selected stack");
  const placeManual = button(page, "Place using manual input");
  assert.equal(await autoTier.isChecked(), true);
  assert.equal(await select("Tier").isDisabled(), true);
  assert.equal(await placeManual.isDisabled(), true);
  await autoTier.uncheck();
  await useSelected.click();
  await status.filter({hasText: "Alternate selected"}).waitFor();
  assert.equal(await autoTier.isChecked(), false);
  assert.equal(await select("Tier").isEnabled(), true);
  assert.equal(await useSelected.isDisabled(), true);
  assert.equal(await placeManual.isEnabled(), true);
  const preview = await status.textContent();
  assert.match(preview, /Slots \d+â€“\d+ Â· Tier \d+/);
  assert.equal(await page.locator(".yard-trace-winner").count(), 2);
  assert.equal(await page.locator(".yard-trace-winner.yard-trace-pair").count(), 2);
  assert.equal(await page.locator(".yard-trace-winner.yard-trace-pair-anchor").count(), 1);
  const [block, row, slot] = await Promise.all(["Block", "Row", "Slot"].map(label => select(label).inputValue()));
  await page.locator(".yard-trace-candidate.yard-trace-pair-anchor").first().click();
  assert.equal(await status.textContent(), preview);
  assert.deepEqual(await Promise.all(["Block", "Row", "Slot"].map(label => select(label).inputValue())), [block, row, slot]);
  assert.equal(await useSelected.isEnabled(), true);

  await button(page, "Use engine recommendation").click();
  await page.getByRole("heading", {name: "Suggested assignment", exact: true}).waitFor();
  assert.equal(await status.textContent(), recommendation);
  assert.equal(await picker.isVisible(), false);
  assert.equal(await button(page, "Place container").isVisible(), true);
  await button(page, "Use manual input").click();
  await select("Block").selectOption(block);
  await select("Row").selectOption(row);
  assert.equal(await placeManual.isDisabled(), true);
  await select("Slot").selectOption(slot);
  await status.filter({hasText: preview}).waitFor();
  assert.equal(await status.textContent(), preview);
  const coordinate = preview.split("Alternate selected Â· ")[1];
  const tier = await select("Tier").inputValue();
  await autoTier.uncheck();
  assert.equal(await select("Tier").isEnabled(), true);
  await select("Tier").selectOption("");
  assert.equal(await placeManual.isDisabled(), true);
  await select("Tier").selectOption(tier);

  await placeManual.click();
  await status.filter({hasText: "placed at alternate Â· " + coordinate}).waitFor();
  await page.getByText(/Engine recommendation Â· Block/).first().waitFor();
  await page.getByText("Alternate placement Â· " + coordinate, {exact: false}).first().waitFor();
  assert.equal(await picker.isVisible(), false);
  const highlighted = page.locator(".yard-trace-winner");
  assert.equal(await highlighted.count(), 1);
  assert.deepEqual(await highlighted.evaluate(tile => ({
    columns: tile.parentElement.colSpan,
    extension: getComputedStyle(tile, "::after").content,
    outlineColor: getComputedStyle(tile).outlineColor,
  })), {columns: 2, extension: "none", outlineColor: "rgb(99, 54, 176)"});

  await button(page, "Add container").click();
  await form.getByRole("textbox", {name: "Container ID", exact: true}).fill("USE20");
  await form.getByRole("combobox", {name: "Size", exact: true}).selectOption("20");
  await button(page, "Add to queue").click();
  await feedback(page, "USE20 added to the inbound queue.").waitFor();
  const leftSlot = Number(slot) - 1;
  const pair = "Slots " + String(leftSlot).padStart(2, "0") + "â€“" + String(slot).padStart(2, "0");
  const mergedTile = page.getByRole("button", {name: new RegExp("Block " + block + ", row " + row + ", " + pair)});
  await mergedTile.click({position: {x: 5, y: 5}});
  await page.getByText("40 ft stack Â· Selected slot " + String(leftSlot).padStart(2, "0"), {exact: true}).waitFor();
  await button(page, "Use manual input").click();
  await button(page, "Use selected stack").click();
  assert.equal(await select("Slot").inputValue(), String(leftSlot));
  assert.equal(await select("Tier").inputValue(), String(Number(tier) + 1));
});

test("a manual coordinate can replace an occupied tier after confirmation", async t => {
  const page = await openPreview(t, 1);
  await button(page, "Use manual input").click();
  const picker = page.locator("#alternate-location");
  const select = name => picker.getByRole("combobox", {name, exact: true});
  await select("Block").selectOption("A");
  await select("Row").selectOption("1");
  await select("Slot").selectOption("1");
  assert.equal(await select("Tier").inputValue(), "2");
  await picker.getByRole("switch", {name: "Auto-select open tier"}).uncheck();
  await select("Tier").selectOption("1");
  await picker.getByText("This placement would replace OLD.", {exact: true}).waitFor();

  page.once("dialog", dialog => dialog.dismiss());
  await button(page, "Place using manual input").click();
  assert.equal(await page.locator(".inbound-card.inbound-pending").count(), 1);
  page.once("dialog", async dialog => {
    assert.match(dialog.message(), /Replace OLD/);
    await dialog.accept();
  });
  await button(page, "Place using manual input").click();
  await page.getByText("Replaced OLD.", {exact: true}).waitFor();
  const placed = page.locator(".yard-placed");
  assert.match(await placed.getAttribute("aria-label"), /Block A, row 1, Slot 01/i);
  await page.getByText(/placed at alternate.*Tier 1/).waitFor();
});

test("manual override warns above the weight limit and clears the warning for ground placements", async t => {
  const page = await openPreview(t, 1, undefined, {firstWeight: "95"});
  await button(page, "Use manual input").click();
  const picker = page.locator("#alternate-location");
  const select = name => picker.getByRole("combobox", {name, exact: true});
  await select("Block").selectOption("A");
  await select("Row").selectOption("1");
  await select("Slot").selectOption("1");
  const warning = picker.getByText(/Incoming weight exceeds 90%/);
  await warning.waitFor();
  await select("Slot").selectOption("2");
  await warning.waitFor({state: "detached"});
  assert.equal(await select("Tier").inputValue(), "1");
});

test("manual placement warns about a mismatched size anywhere in the footprint", async t => {
  const page = await openPreview(t, 2, undefined, {firstSize: "40"});
  const picker = page.locator("#alternate-location");
  const select = name => picker.getByRole("combobox", {name, exact: true});
  const status = page.locator(".simulation-outcome [role=status]");
  const mismatch = picker.getByText(/Size mismatch/);
  async function selectStack(slot) {
    await button(page, "Use manual input").click();
    await select("Block").selectOption("A");
    await select("Row").selectOption("1");
    await select("Slot").selectOption(slot);
  }

  await selectStack("2");
  await mismatch.filter({hasText: /40 ft placement.*20 ft containers/}).waitFor();
  assert.equal(await select("Tier").inputValue(), "2");
  await select("Slot").selectOption("4");
  await status.filter({hasText: "Slots 3â€“4"}).waitFor();
  assert.equal(await mismatch.count(), 0);
  await select("Slot").selectOption("2");
  await button(page, "Place using manual input").click();
  await status.filter({hasText: "#2 NEW02"}).waitFor();

  await selectStack("2");
  await mismatch.filter({hasText: /20 ft placement.*40 ft containers/}).waitFor();
  await picker.getByRole("switch", {name: "Auto-select open tier"}).uncheck();
  await select("Tier").selectOption("2");
  assert.match(await mismatch.textContent(), /replace NEW01/);
});

test("suggested assignment equipment replans the current container and resets for the next", async t => {
  const page = await openPreview(t, 2, undefined, {equipmentChoices: "open"});
  const heading = page.getByRole("heading", {name: "Suggested assignment", exact: true});
  const equipment = page.getByRole("combobox", {name: "Suggested assignment equipment", exact: true});
  const status = page.locator(".simulation-outcome [role=status]");
  await equipment.waitFor();
  assert.equal(await equipment.evaluate(node => node.previousElementSibling.tagName), "H3");
  await heading.waitFor();
  const recommendation = await equipment.locator("option:checked").textContent();
  assert.match(recommendation, /^RTG[12] \(Recommended\)$/);
  const recommendedCode = recommendation.replace(/ \(Recommended\)$/, "");
  const automaticBlock = recommendedCode === "RTG1" ? "A" : "B";
  const otherRtg = automaticBlock === "A" ? "RTG2" : "RTG1";
  const otherBlock = automaticBlock === "A" ? "B" : "A";
  const proposed = page.getByText(/^Proposed location · Block /);
  assert.doesNotMatch(await proposed.textContent(), /RTG[12]/);

  const forcedOptions = equipment.locator('optgroup[label="Force one machine for this assignment"] option');
  assert.deepEqual(await forcedOptions.allTextContents(), ["RS1", "RTG1", "RTG2", "SL1"]);
  await page.evaluate(() => {
    const suggest = globalThis.suggestStackingAssignment;
    globalThis.suggestStackingAssignment = async request => {
      const suggestion = await suggest(request);
      globalThis.suggestedEquipmentOverride = suggestion.forced_equipment_code;
      return suggestion;
    };
  });
  await equipment.selectOption(recommendedCode);
  await page.waitForFunction(code => globalThis.suggestedEquipmentOverride === code, recommendedCode);
  assert.equal(await equipment.locator("option:checked").textContent(), recommendedCode);

  await equipment.selectOption(otherRtg);
  await status.filter({hasText: "Block " + otherBlock}).waitFor();
  assert.equal(await equipment.inputValue(), otherRtg);
  assert.equal(await equipment.locator('option[value=""]').textContent(), recommendation);
  await equipment.selectOption("");
  await status.filter({hasText: "Block " + automaticBlock}).waitFor();

  await equipment.selectOption(otherRtg);
  await status.filter({hasText: "Block " + otherBlock}).waitFor();
  await button(page, "Place container").click();
  await status.filter({hasText: "#2 NEW02"}).waitFor();
  assert.match(await equipment.locator("option:checked").textContent(), /\(Recommended\)$/);
  await page.getByRole("combobox", {name: "View assignment"}).selectOption("0");
  await status.filter({hasText: "#1 NEW01 placed · Block " + otherBlock}).waitFor();
  assert.equal(await equipment.isVisible(), false);
  const selected = page.getByText(new RegExp("^Selected location · Block " + otherBlock));
  assert.match(await selected.evaluate(node => node.firstChild.textContent), new RegExp(" · " + otherRtg + "$"));
});

test("manual equipment options follow the selected stack and the chosen loader moves", async t => {
  const page = await openPreview(t, 1, undefined, {equipmentChoices: "open"});
  await button(page, "Use manual input").click();
  const picker = page.locator("#alternate-location");
  const select = name => picker.getByRole("combobox", {name, exact: true});
  const equipment = select("Equipment");
  const codes = () => equipment.locator('option[value]:not([value=""])').allTextContents();
  assert.equal(await equipment.isDisabled(), true);
  await select("Block").selectOption("A");
  assert.equal(await equipment.isDisabled(), true);
  await select("Row").selectOption("1");
  await select("Slot").selectOption("1");
  await equipment.locator('option[value="RTG1"]').waitFor({state: "attached"});
  assert.deepEqual(await codes(), ["RTG1", "RS1", "SL1"]);
  await equipment.selectOption("RTG1");
  await select("Block").selectOption("B");
  assert.deepEqual(await codes(), []);
  assert.equal(await equipment.inputValue(), "");
  await select("Row").selectOption("2");
  await select("Slot").selectOption("2");
  await equipment.locator('option[value="RTG2"]').waitFor({state: "attached"});
  assert.deepEqual(await codes(), ["RTG2", "RS1", "SL1"]);
  const place = button(page, "Place using manual input");
  assert.equal(await place.isDisabled(), true);
  assert.equal(await button(page, "Run to end").isDisabled(), true);
  await page.getByRole("button", {name: /^Block B, row 2, Slot 02,/}).click();
  await button(page, "Use selected stack").click();
  await equipment.locator('option[value="RTG2"]:checked').waitFor({state: "attached"});
  assert.equal(await place.isEnabled(), true);
  await equipment.selectOption("SL1");
  assert.equal(await place.isEnabled(), true);
  await place.click();
  await page.getByText(/Alternate placement.*Manual override.*SL1/).waitFor();
  const block = code => page.locator(".yard-block").filter({has: page.getByRole("heading", {name: "Block " + code, exact: true})});
  await block("A").getByText("Equipment: RTG1, RS1", {exact: true}).waitFor();
  await block("B").getByText("Equipment: RTG2, SL1", {exact: true}).waitFor();
});

test("manual equipment refreshes as approaches change and allows a placement without equipment", async t => {
  const page = await openPreview(t, 1, undefined, {
    equipmentChoices: "blocked", configToml: "[feasibility]\nreach_stacker_20ft_side_access = true\n",
  });
  await button(page, "Use manual input").click();
  const picker = page.locator("#alternate-location");
  const select = name => picker.getByRole("combobox", {name, exact: true});
  const equipment = select("Equipment");
  const reachable = equipment.locator('optgroup[label="Can reach this stack"]');
  const blocked = equipment.locator('optgroup[label="Cannot reach this stack"]');
  const option = (group, code) => group.locator('option[value="' + code + '"]');
  await select("Block").selectOption("B");
  await select("Row").selectOption("1");
  await select("Slot").selectOption("2");
  await option(reachable, "RS1").waitFor({state: "attached"});
  assert.equal(await equipment.inputValue(), "RS1");
  assert.equal(await option(blocked, "SL1").evaluate(node => node.matches(":disabled")), true);

  await page.getByRole("button", {name: /^Block B, row 2, Slot 02,/}).click();
  page.once("dialog", dialog => dialog.accept());
  await button(page, "Remove top container").click();
  await option(reachable, "SL1").waitFor({state: "attached"});
  assert.equal(await option(reachable, "SL1").evaluate(node => node.matches(":enabled")), true);
  assert.equal(await equipment.inputValue(), "RS1");
  const block = page.locator(".yard-block").filter({has: page.getByRole("heading", {name: "Block B", exact: true})});
  for (const side of ["Below", "Left"]) {
    await block.getByRole("switch", {name: new RegExp(side + ".*border access", "i")}).click();
  }
  await picker.getByText("Manual override will place this container without equipment.", {exact: true}).waitFor();
  assert.equal(await equipment.isEnabled(), true);
  assert.equal(await equipment.inputValue(), "");
  assert.equal(await reachable.count(), 0);
  assert.equal(await option(blocked, "RS1").evaluate(node => node.matches(":disabled")), true);
  assert.equal(await option(blocked, "SL1").evaluate(node => node.matches(":disabled")), true);
  await button(page, "Place using manual input").click();
  await page.getByText(/Alternate placement.*Manual override.*No equipment/).waitFor();
  await block.getByText("Equipment: None", {exact: true}).waitFor();
});

test("yard edits refresh the recommendation and the selected manual tier", async t => {
  const page = await openPreview(t, 1, undefined, {firstId: "OLD"});
  await button(page, "Skip container").waitFor();
  const stack = page.getByRole("button", {name: /^Block A, row 1, Slot 01,/});
  await stack.click();
  page.once("dialog", dialog => dialog.accept());
  await button(page, "Remove top container").click();
  await button(page, "Place container").waitFor();
  assert.equal(await page.locator(".inbound-card.inbound-pending strong").textContent(), "OLD");

  await button(page, "Use manual input").click();
  await button(page, "Use selected stack").click();
  const picker = page.locator("#alternate-location");
  const tier = picker.getByRole("combobox", {name: "Tier", exact: true});
  assert.equal(await tier.inputValue(), "1");
  await button(page, "Add dummy container").click();
  await page.locator(".yard-stack-actions [role=status]").filter({hasText: "Dummy added"}).waitFor();
  assert.equal(await picker.isVisible(), true);
  assert.equal(await tier.inputValue(), "2");
  assert.match(await stack.getAttribute("aria-description"), /Rank \d+.*Tier 2/);

  page.once("dialog", dialog => dialog.accept());
  await button(page, "Remove top container").click();
  await page.locator(".yard-stack-actions [role=status]").filter({hasText: "Removed dummy container"}).waitFor();
  assert.equal(await picker.isVisible(), true);
  assert.equal(await tier.inputValue(), "1");
  assert.match(await stack.getAttribute("aria-description"), /Rank \d+.*Tier 1/);
  await button(page, "Place using manual input").click();
  await page.getByText(/placed at alternate.*Tier 1/).waitFor();
});

test("an empty slot can be removed during simulation", async t => {
  const page = await openPreview(t, 2);
  const removeSlot = button(page, "Remove slot");
  const addDummy = button(page, "Add dummy container");
  const slot = (row, number) => page.getByRole("button", {name: new RegExp(`^Block A, row ${row}, Slot ${number},`)});
  await button(page, "Place container").click();
  await page.getByText(/1 of 2 processed/).waitFor();

  await slot(1, "01").click();
  assert.equal(await removeSlot.isDisabled(), true);
  const empty = slot(2, "04");
  await empty.click();
  assert.equal(await removeSlot.isEnabled(), true);
  page.once("dialog", dialog => dialog.accept());
  await removeSlot.click();

  await feedback(page, "Slot removed Â· A Â· Row 02 Â· Slot 04").waitFor();
  assert.equal(await empty.textContent(), "x");
  assert.equal(await empty.evaluate(tile => tile.classList.contains("yard-removed")), true);
  assert.equal(await empty.getAttribute("aria-description"), null);
  assert.equal(await empty.getAttribute("aria-pressed"), "true");
  assert.equal(await removeSlot.isDisabled(), true);
  assert.equal(await addDummy.isDisabled(), true);
  await page.getByText(/2 containers Â· 2\/21 tier positions occupied/).waitFor();
  await slot(2, "03").click();
  assert.equal(await removeSlot.isEnabled(), true);
});

test("quick moves update the next assignment and preserve processed rows", async t => {
  const page = await openPreview(t, 4);
  const ids = cardIds(page);
  const front = button(page, "Move to front");
  const end = button(page, "Move to end");
  const suggestion = id => page.locator(".simulation-outcome [role=status]").filter({hasText: id});

  await button(page, "Place container").click();
  await suggestion("#2 NEW02").waitFor();
  const rankOne = page.locator('.yard-trace-winner[aria-pressed="true"] .yard-trace-rank');
  assert.equal(await rankOne.textContent(), "#1");
  assert.equal(await page.locator(".yard-placement-badge").count(), 0);
  const assignment = page.getByRole("combobox", {name: "View assignment"});
  await assignment.selectOption("0");
  assert.equal(await page.locator(".yard-placement-badge").count(), 1);
  await assignment.selectOption("current");
  assert.equal(await rankOne.textContent(), "#1");
  assert.equal(await page.locator(".yard-placement-badge").count(), 0);
  await ids.first().click();
  assert.equal(await front.isDisabled(), true);
  assert.equal(await end.isDisabled(), true);

  await ids.nth(1).click();
  assert.equal(await front.isDisabled(), true);
  await end.click();
  await feedback(page, "NEW02 moved to #4.").waitFor();
  await suggestion("#2 NEW03").waitFor();
  assert.deepEqual(await ids.allTextContents(), ["NEW01", "NEW03", "NEW04", "NEW02"]);
  assert.equal(await end.isDisabled(), true);

  await page.keyboard.press("Enter");
  assert.ok(await front.evaluate(element => element === document.activeElement));
  await page.keyboard.press("Enter");
  await feedback(page, "NEW02 moved to #2.").waitFor();
  await suggestion("#2 NEW02").waitFor();
  assert.deepEqual(await ids.allTextContents(), ["NEW01", "NEW02", "NEW03", "NEW04"]);
  assert.equal(await page.locator(".inbound-card.inbound-placed strong").textContent(), "NEW01");
});

test("dragging scrolls to both queue edges and drops at the updated insertion marker", async t => {
  const page = await openPreview(t, 18);
  const track = page.locator(".inbound-track");
  const ids = cardIds(page);
  const marker = track.locator("[data-drop-edge]");
  const clientScrollLeft = () => track.evaluate(element => element.scrollLeft);

  async function dragToEdge(card, side) {
    await card.scrollIntoViewIfNeeded();
    const source = await card.boundingBox();
    const bounds = await track.boundingBox();
    const y = source.y + source.height / 2;
    const edgeX = side === "right" ? bounds.x + bounds.width - 7 : bounds.x + 7;
    await page.mouse.move(source.x + source.width / 2, y);
    await page.mouse.down();
    await page.mouse.move(edgeX, y, {steps: 15});
    return {edgeX, top: bounds.y};
  }

  await dragToEdge(ids.first(), "right");
  await page.waitForFunction(() => {
    const track = document.querySelector(".inbound-track");
    return track.scrollLeft + track.clientWidth >= track.scrollWidth - 1;
  });
  assert.equal(await marker.getAttribute("data-drop-edge"), "after");
  assert.equal(await marker.locator("strong").textContent(), "NEW18");
  await page.mouse.up();
  await feedback(page, "NEW01 moved to #18.").waitFor();
  assert.equal(await ids.last().textContent(), "NEW01");

  await dragToEdge(ids.last(), "left");
  await page.waitForFunction(() => document.querySelector(".inbound-track").scrollLeft <= 1);
  assert.equal(await marker.getAttribute("data-drop-edge"), "before");
  assert.equal(await marker.locator("strong").textContent(), "NEW02");
  await page.mouse.up();
  await feedback(page, "NEW01 moved to #1.").waitFor();
  assert.equal(await ids.first().textContent(), "NEW01");

  const start = await clientScrollLeft();
  const {edgeX, top} = await dragToEdge(ids.first(), "right");
  await page.waitForFunction(start => document.querySelector(".inbound-track").scrollLeft > start + 100, start);
  await page.mouse.move(edgeX, top - 8, {steps: 3});
  await marker.waitFor({state: "detached"});
  const stopped = await clientScrollLeft();
  await page.mouse.up();
  assert.equal(await clientScrollLeft(), stopped);
  assert.equal(await ids.first().textContent(), "NEW01");
});
