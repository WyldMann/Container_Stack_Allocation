"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const {test} = require("node:test");
const vm = require("node:vm");

const source = readFileSync(path.join(__dirname, "../stacking_ui/static/app.js"), "utf8");
const helper = source.slice(source.indexOf("async function savePreviewBlockSettings("), source.indexOf("\nfunction el("));

function setup({folder = false, input, fail = false} = {}) {
  const calls = [];
  let rendered = 0;
  const context = {
    files: input ? {block_settings: input} : {},
    $: () => ({checked: folder}),
    editedToml: document => document.text,
    tomlDocuments: {mapping: {text: "mapping"}},
    showDatasets: () => rendered++,
    saveStackingBlockSettings: async request => {
      calls.push(request);
      if (fail) throw new Error("Save failed");
      return {input_csv: "updated CSV"};
    }
  };
  vm.runInNewContext(helper, context);
  return {context, calls, rendered: () => rendered};
}

test("saving replaces the uploaded input used by reset and keeps its filename", async () => {
  const {context, calls, rendered} = setup({input: {name: "selected.csv", content: "original CSV"}});
  await context.savePreviewBlockSettings({id: "run", branch: "JKT74", block_id: "10"});
  assert.equal(calls[0].input_csv, "original CSV");
  assert.equal(calls[0].mapping_toml, "mapping");
  assert.equal(context.files.block_settings.content, "updated CSV");
  assert.equal(context.files.block_settings.name, "selected.csv");
  assert.equal(context.files.block_settings.saved, false);
  assert.equal(rendered(), 1);
});

test("saving adds an active CSV when the input was absent or explicitly empty", async () => {
  for (const input of [undefined, {name: "empty.csv", empty: true}]) {
    const {context, calls} = setup({input});
    await context.savePreviewBlockSettings({block_id: "10"});
    assert.equal(calls[0].input_csv, "");
    assert.equal(context.files.block_settings.content, "updated CSV");
    assert.equal(context.files.block_settings.empty, undefined);
  }
});

test("folder and bundled defaults continue to read their saved CSV", async () => {
  const input = {name: "inactive.csv", content: "inactive CSV"};
  const {context, calls, rendered} = setup({folder: true, input});
  await context.savePreviewBlockSettings({block_id: "10"});
  assert.equal("input_csv" in calls[0], false);
  assert.equal(context.files.block_settings, input);
  assert.equal(rendered(), 0);
});

test("a failed save leaves the active CSV intact", async () => {
  const input = {name: "selected.csv", content: "original CSV"};
  const {context, rendered} = setup({input, fail: true});
  await assert.rejects(context.savePreviewBlockSettings({block_id: "10"}), /Save failed/);
  assert.equal(context.files.block_settings, input);
  assert.equal(rendered(), 0);
});

test("explicitly empty folder inputs retain the saved replacement across subsequent saves", async () => {
  const {context, calls} = setup({folder: true, input: {empty: true}});
  await context.savePreviewBlockSettings({block_id: "10"});
  assert.equal(calls[0].input_csv, "");
  assert.equal(context.files.block_settings.saved, true);
  await context.savePreviewBlockSettings({block_id: "11"});
  assert.equal(calls[1].input_csv, "updated CSV");
});
