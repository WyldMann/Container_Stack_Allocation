"use strict";

const {spawn} = require("node:child_process");
const {createInterface} = require("node:readline");

function startWorker(python) {
  const worker = spawn(python, ["-X", "utf8", "-B", "-m", "stacking_ui", "--simulation-stdin"], {
    windowsHide: true
  });
  let pending;
  let queue = Promise.resolve();
  let stopped;
  let errors = "";
  function stop(error) {
    stopped ??= error;
    pending?.reject(stopped);
    pending = undefined;
  }
  worker.stderr.setEncoding("utf8");
  worker.stderr.on("data", chunk => errors = (errors + chunk).slice(-2000));
  worker.on("error", stop);
  worker.stdin.on("error", stop);
  worker.on("close", () => stop(new Error(
    "The local stacking worker stopped. Reopen the setup window to start again." + (errors ? "\n" + errors.trim() : "")
  )));
  createInterface({input: worker.stdout}).on("line", line => {
    if (!pending) return;
    try {
      const response = JSON.parse(line);
      if (response.error) pending.reject(new Error(response.error));
      else pending.resolve(response.result);
      pending = undefined;
    } catch (error) {
      stop(new Error("Python returned an unreadable simulation response.", {cause: error}));
    }
  });
  return {
    request(input) {
      const response = queue.then(() => {
        if (stopped) throw stopped;
        return new Promise((resolve, reject) => {
          const line = JSON.stringify(input) + "\n";
          pending = {resolve, reject};
          worker.stdin.write(line, "utf8");
        });
      });
      queue = response.catch(() => {});
      return response;
    },
    close() {
      stop(new Error("The local stacking worker was closed."));
      worker.stdin.end();
    }
  };
}

async function openSetup(python, pageUrl) {
  let chromium;
  try {
    ({chromium} = require("playwright-core"));
  } catch (error) {
    if (error.code !== "MODULE_NOT_FOUND") throw error;
    throw new Error("The setup launcher requires the local playwright-core package.");
  }
  const browser = await chromium.launch({channel: "msedge", headless: false, chromiumSandbox: true});
  let worker;
  try {
    const context = await browser.newContext({offline: true});
    const page = await context.newPage();
    const closed = new Promise(resolve => page.once("close", resolve));
    function request(frame, input) {
      if (frame !== page.mainFrame() || frame.url() !== pageUrl) {
        throw new Error("Open the setup page to use the stacking worker.");
      }
      worker ??= startWorker(python);
      return worker.request(input);
    }
    await page.exposeBinding("readStackingTomls", ({frame}) => request(frame, {op: "project_tomls"}));
    await page.exposeBinding("saveStackingToml", ({frame}, document) => request(frame, {...document, op: "save_project_toml"}));
    await page.exposeBinding("saveStackingYard", ({frame}) => request(frame, {op: "save_yard_csv"}));
    await page.exposeBinding("generateStackingPreview", ({frame}, draft) => request(frame, {op: "preview", draft}));
    await page.exposeBinding("suggestStackingAssignment", ({frame}, input) => request(frame, {...input, op: "suggest"}));
    await page.exposeBinding("getStackingManualEquipment", ({frame}, input) => request(frame, {...input, op: "manual_equipment"}));
    await page.exposeBinding("getStackingEquipmentLocation", ({frame}, input) => request(frame, {...input, op: "equipment_location"}));
    await page.exposeBinding("updateStackingEquipmentScope", ({frame}, input) => request(frame, {...input, op: "update_equipment_scope"}));
    await page.exposeBinding("relocateStackingEquipment", ({frame}, input) => request(frame, {...input, op: "relocate_equipment"}));
    await page.exposeBinding("getStackingContainerPickupAccess", ({frame}, input) =>
      request(frame, {...input, op: "container_pickup_access"}));
    await page.exposeBinding("getStackingContainerShiftPlan", ({frame}, input) =>
      request(frame, {...input, op: "container_shift_plan"}));
    await page.exposeBinding("getStackingContainerShiftClearance", ({frame}, input) =>
      request(frame, {...input, op: "container_shift_clearance"}));
    await page.exposeBinding("stageStackingContainerShiftPlan", ({frame}, input) =>
      request(frame, {...input, op: "stage_container_shift_plan"}));
    await page.exposeBinding("stepStackingSimulation", ({frame}, step) => request(frame, {...step, op: "step"}));
    await page.exposeBinding("reorderStackingQueue", ({frame}, edit) => request(frame, {...edit, op: "reorder_queue"}));
    await page.exposeBinding("addStackingQueueRow", ({frame}, edit) => request(frame, {...edit, op: "add_queue_row"}));
    await page.exposeBinding("editStackingQueueRow", ({frame}, edit) => request(frame, {...edit, op: "edit_queue_row"}));
    await page.exposeBinding("deleteStackingQueueRow", ({frame}, edit) => request(frame, {...edit, op: "delete_queue_row"}));
    await page.exposeBinding("repairStackingTierGaps", ({frame}, repair) => request(frame, {...repair, op: "repair_tier_gaps"}));
    await page.exposeBinding("addStackingDummy", ({frame}, placement) => request(frame, {...placement, op: "add_stack_dummy"}));
    await page.exposeBinding("removeStackingTop", ({frame}, removal) => request(frame, {...removal, op: "remove_stack_top"}));
    await page.exposeBinding("queueStackingContainerMove", ({frame}, move) => request(frame, {...move, op: "queue_container_move"}));
    await page.exposeBinding("removeStackingSlot", ({frame}, location) => request(frame, {...location, op: "remove_stack_slot"}));
    await page.exposeBinding("updateStackingBlockAccess", ({frame}, access) => request(frame, {...access, op: "update_block_access"}));
    await page.exposeBinding("updateStackingBlockStart", ({frame}, preference) => request(frame, {...preference, op: "update_block_stacking_start"}));
    await page.exposeBinding("updateStackingBlockPriorityMultiplier", ({frame}, settings) =>
      request(frame, {...settings, op: "update_block_priority_multiplier"}));
    await page.exposeBinding("saveStackingBlockSettings", ({frame}, settings) => request(frame, {...settings, op: "save_block_settings"}));
    await page.exposeBinding("compareStackingYard", ({frame}, comparison) => request(frame, {...comparison, op: "compare_yard"}));
    await page.goto(pageUrl);
    await closed;
  } finally {
    worker?.close();
    await browser.close();
  }
}

module.exports = {startWorker};

if (require.main === module) {
  openSetup(process.argv[2], process.argv[3]).catch(error => {
    process.stderr.write(error.message + "\n");
    process.exitCode = 1;
  });
}
