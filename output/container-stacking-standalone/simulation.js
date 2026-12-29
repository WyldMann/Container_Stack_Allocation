"use strict";

function keepSimulatorAwake() {
  const wakeLock = navigator.wakeLock;
  if (!wakeLock) return;

  let active = true;
  let lock;
  async function acquire() {
    if (document.visibilityState !== "visible" || lock?.released === false) return;
    try {
      const requested = await wakeLock.request("screen");
      // A run can end or another request can succeed while this request is pending.
      if (!active || document.visibilityState !== "visible" || lock?.released === false) {
        await requested.release();
      } else {
        lock = requested;
      }
    } catch {
      // The browser or device can deny a wake lock. Continue the simulation.
    }
  }

  document.addEventListener("visibilitychange", acquire);
  void acquire();
  return () => {
    active = false;
    document.removeEventListener("visibilitychange", acquire);
    if (lock?.released === false) void lock.release().catch(() => {});
  };
}

function enableQueueReordering({summary, track, cardAt, firstMovablePosition, focusCard, report}, run, id,
  blockSettingsBusy, onCurrentChange) {
  const hint = el("span", " · Drag to reorder, or use Alt + ← or → on a focused card.");
  summary.append(hint);
  let dragged = null;
  let target = null;
  let dragX = null;
  let scrollSpeed = 0;
  let scrollFrame = null;
  let lastScrollTime = null;

  // A gap is the number of cards to its left, including any processed cards.
  function insertionGap(x) {
    let left = 0;
    let right = run.branch.queue.length;
    while (left < right) {
      const index = Math.floor((left + right) / 2);
      const card = cardAt(index);
      const bounds = card.getBoundingClientRect();
      const center = Math.floor(bounds.left + bounds.width / 2);
      // Directly over the center, dropping takes the hovered card's position.
      if (x < center || (x === center && card.value < dragged.value)) right = index;
      else left = index + 1;
    }
    return left >= firstMovablePosition() - 1 ? left : null;
  }

  function markGap(gap) {
    const end = run.branch.queue.length;
    const card = gap === null ? null : cardAt(Math.min(gap, end - 1));
    if (card !== target) target?.removeAttribute("data-drop-edge");
    target = card;
    if (card) card.dataset.dropEdge = gap === end ? "after" : "before";
  }

  function scrollQueue(time) {
    scrollFrame = null;
    if (!dragged || !scrollSpeed || !track.isConnected) return;
    const elapsed = lastScrollTime === null ? 16 : Math.min(time - lastScrollTime, 32);
    lastScrollTime = time;
    const before = track.scrollLeft;
    const distance = Math.max(1, Math.round(Math.abs(scrollSpeed) * elapsed)) * Math.sign(scrollSpeed);
    track.scrollLeft += distance;
    if (track.scrollLeft !== before) scrollFrame = requestAnimationFrame(scrollQueue);
    else lastScrollTime = null;
  }

  function stopScrolling() {
    if (scrollFrame !== null) cancelAnimationFrame(scrollFrame);
    scrollFrame = lastScrollTime = dragX = null;
    scrollSpeed = 0;
  }

  function endDrag() {
    stopScrolling();
    markGap(null);
    track.classList.remove("inbound-drag-active");
    dragged?.classList.remove("inbound-dragging");
    dragged = null;
  }

  function move(from, to) {
    const {queue} = run.branch;
    const first = firstMovablePosition();
    if (from === to || from < first || to < first || to > queue.length || blockSettingsBusy()) return;
    return action(async () => {
      const reordered = queue.slice();
      const [moved] = reordered.splice(from - 1, 1);
      reordered.splice(to - 1, 0, moved);
      const order = reordered.slice(run.processed).map(row => row.input_position);
      await editPreview(globalThis.reorderStackingQueue({id, branch: run.branch.branch_code, order}));
      run.branch.queue = reordered;
      for (let position = Math.min(from, to); position <= Math.max(from, to); position++) {
        const row = reordered[position - 1];
        row.position = position;
        renderInboundCard(cardAt(position - 1), row);
      }
      focusCard(cardAt(to - 1));
      report((moved.container_id || "Inbound row") + " moved to #" + to + ".");
      if (reordered[run.processed] !== queue[run.processed]) await onCurrentChange();
    }, report);
  }

  track.addEventListener("keydown", event => {
    const card = event.target.closest(".inbound-card");
    if (!card?.draggable || !event.altKey || !["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    event.preventDefault();
    move(card.value, card.value + (event.key === "ArrowLeft" ? -1 : 1));
  });
  track.addEventListener("dragstart", event => {
    const card = event.target.closest(".inbound-card");
    if (!card?.draggable || busy || blockSettingsBusy()) {
      event.preventDefault();
      return;
    }
    dragged = card;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", String(card.value));
    card.classList.add("inbound-dragging");
    track.classList.add("inbound-drag-active");
  });
  track.addEventListener("dragover", event => {
    if (!dragged) return;
    dragX = event.clientX;
    const {left, right, width} = track.getBoundingClientRect();
    const edge = Math.min(64, width / 4);
    const towardLeft = Math.max(0, 1 - (dragX - left) / edge);
    const towardRight = Math.max(0, 1 - (right - dragX) / edge);
    scrollSpeed = 1.2 * (towardRight - towardLeft);
    if (scrollSpeed && scrollFrame === null) {
      lastScrollTime = null;
      scrollFrame = requestAnimationFrame(scrollQueue);
    }
    const gap = insertionGap(dragX);
    markGap(gap);
    if (gap === null) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
  });
  track.addEventListener("dragleave", event => {
    if (track.contains(event.relatedTarget)) return;
    stopScrolling();
    markGap(null);
  });
  track.addEventListener("scroll", () => {
    if (dragX !== null) markGap(insertionGap(dragX));
  });
  track.addEventListener("drop", event => {
    if (!dragged) return;
    event.preventDefault();
    const gap = insertionGap(event.clientX);
    const from = dragged.value;
    endDrag();
    if (gap !== null) move(from, gap < from ? gap + 1 : gap);
  });
  track.addEventListener("dragend", endDrag);

  function refresh() {
    const first = firstMovablePosition();
    const canMove = run.branch.queue.length > first;
    hint.hidden = !canMove;
    for (const [index, row] of run.branch.queue.entries()) {
      cardAt(index).draggable = canMove && !row.shift_move && row.position >= first;
    }
    report("");
  }
  return {move, refresh};
}

function alternateLocationPicker(branch, onSelect, getSelectedStack, getEquipment) {
  const element = el("div", undefined, "simulation-alternate");
  element.id = "alternate-location";
  element.hidden = true;
  element.append(el("p", "Choose coordinates below or select a stack on the map and click Use selected stack."));
  const fields = el("div", undefined, "simulation-alternate-fields");
  const [block, row, slot, tier, equipment] = ["Block", "Row", "Slot", "Tier", "Equipment"].map(name => {
    const label = el("label", name);
    const select = el("select");
    label.append(select);
    fields.append(label);
    return select;
  });
  const autoTier = el("input");
  autoTier.type = "checkbox";
  autoTier.setAttribute("role", "switch");
  const toggle = el("span", undefined, "toml-switch");
  const track = el("span", undefined, "toml-switch-track");
  track.setAttribute("aria-hidden", "true");
  toggle.append(autoTier, track);
  const autoLabel = el("label", undefined, "simulation-auto-tier");
  autoLabel.append(toggle, el("span", "Auto-select open tier"));
  const useSelectedStack = el("button", "Use selected stack", "secondary");
  useSelectedStack.type = "button";
  const tierActions = el("div", undefined, "actions simulation-tier-actions");
  tierActions.append(autoLabel, useSelectedStack);
  fields.append(tierActions);
  const warning = el("p", undefined, "not-ready");
  warning.setAttribute("aria-live", "polite");
  element.append(fields, warning);
  const blocks = new Map(branch.yard_map.blocks.map(item => [item.code, item]));
  const groundEquipmentCodes = branch.yard_map.ground_equipment_codes;
  const hasEquipment = groundEquipmentCodes.length > 0 || [...blocks.values()].some(item => item.rtg_code);
  let containerSize;
  let checkedWeight;
  let supportWeightPercent;
  let equipmentError = "";
  let canPlaceWithoutEquipment = !hasEquipment;
  const numbers = count => Array.from({length: count}, (_, index) => index + 1);
  const currentBlock = () => blocks.get(block.value);
  const footprintSize = () => containerSize === "40" ? 2 : 1;

  function choice(value, label = value) {
    const option = el("option", label);
    option.value = value;
    return option;
  }

  function options(select, prompt, entries) {
    const choices = document.createDocumentFragment();
    choices.append(choice("", prompt));
    for (const entry of entries) choices.append(entry);
    select.replaceChildren(choices);
    select.disabled = entries.length === 0;
    select.dataset.accessLocked = String(select.disabled);
  }

  function openTier(yardBlock, rowNumber, slotNumber) {
    const stacks = footprintStacks(yardBlock, rowNumber, slotNumber, containerSize);
    const occupied = new Set(stacks.flatMap(stack => stack.tiers.map(item => item.tier)));
    let open = 1;
    while (open <= yardBlock.tier_limit && occupied.has(open)) open++;
    return open <= yardBlock.tier_limit ? open : null;
  }

  function syncTierMode() {
    tier.disabled = autoTier.checked || !slot.value;
    tier.dataset.accessLocked = String(tier.disabled);
    if (autoTier.checked && slot.value) {
      tier.value = openTier(currentBlock(), Number(row.value), Number(slot.value)) ?? "";
    }
  }

  function updateTiers() {
    options(tier, "Select tier", slot.value ? numbers(currentBlock().tier_limit).map(value => choice(value)) : []);
    syncTierMode();
  }

  function updateSlots() {
    const size = footprintSize();
    const count = row.value ? Math.floor(currentBlock().slots / size) : 0;
    options(slot, "Select slot", numbers(count).map(index => choice(
      index * size, size === 2 ? (index * size - 1) + "–" + index * size : index
    )));
    updateTiers();
  }

  function updateRows() {
    options(row, "Select row", numbers(currentBlock()?.rows ?? 0).map(value => choice(value)));
    updateSlots();
  }

  function resetEquipment() {
    equipmentError = "";
    canPlaceWithoutEquipment = !hasEquipment;
    options(equipment, slot.value ? "No equipment" : "Select a stack first", []);
  }

  function showEquipmentOptions(reachable) {
    const reachableCodes = new Set(reachable);
    const blocked = groundEquipmentCodes.filter(code => !reachableCodes.has(code));
    const groups = [];
    for (const [label, codes, disabled] of [
      ["Can reach this stack", reachable, false],
      ["Cannot reach this stack", blocked, true]
    ]) {
      if (!codes.length) continue;
      const group = el("optgroup");
      group.label = label;
      for (const code of codes) {
        const option = choice(code);
        option.disabled = disabled;
        group.append(option);
      }
      groups.push(group);
    }
    options(equipment, reachable.length ? "Select equipment" : "No equipment can reach this stack", groups);
  }

  async function refreshEquipment(pickBest = false) {
    if (!slot.value || !hasEquipment) {
      resetEquipment();
      return;
    }
    const previous = equipment.value;
    equipmentError = "";
    canPlaceWithoutEquipment = false;
    options(equipment, "Checking stack access…", []);
    try {
      const codes = await getEquipment({block: block.value, row: Number(row.value), slot: Number(slot.value),
        tier: Number(tier.value) || 1}, pickBest);
      showEquipmentOptions(codes);
      canPlaceWithoutEquipment = codes.length === 0;
      if (pickBest || codes.length === 1) equipment.value = codes[0] ?? "";
      else if (codes.includes(previous)) equipment.value = previous;
    } catch (error) {
      options(equipment, "Equipment check failed", []);
      equipmentError = error.message;
    }
  }

  function coordinate() {
    if (!tier.value) return null;
    return {block: block.value, row: Number(row.value), slot: Number(slot.value), tier: Number(tier.value),
      equipment: equipment.value || null};
  }

  function selectCoordinate() {
    onSelect(coordinate());
  }

  async function selectStack(pickBest = false) {
    if (!slot.value || !hasEquipment) {
      resetEquipment();
      selectCoordinate();
      return;
    }
    const focused = document.activeElement;
    await action(async () => {
      await refreshEquipment(pickBest);
      selectCoordinate();
    });
    if (fields.contains(focused) && !focused.disabled) focused.focus({preventScroll: true});
  }

  function selectedStackCoordinate() {
    const location = getSelectedStack();
    if (!location) return null;
    const yardBlock = blocks.get(location.block);
    const destinationSlot = footprintSize() === 2 ? location.slot + location.slot % 2 : location.slot;
    const fits = destinationSlot <= yardBlock.slots;
    return {...location, slot: fits ? destinationSlot : null,
      tier: fits ? openTier(yardBlock, location.row, destinationSlot) : null};
  }

  function refreshSelectedStack() {
    if (element.hidden) return;
    const location = selectedStackCoordinate();
    const equipmentChosen = equipment.value || canPlaceWithoutEquipment;
    const locked = !location || (!equipmentError && equipmentChosen && block.value === location.block && Number(row.value) === location.row &&
      Number(slot.value) === (location.slot ?? 0) && Number(tier.value) === (location.tier ?? 0));
    if (locked || useSelectedStack.dataset.accessLocked === "true") useSelectedStack.disabled = locked;
    useSelectedStack.dataset.accessLocked = String(locked);
  }

  useSelectedStack.addEventListener("click", async () => {
    if (busy) return;
    const location = selectedStackCoordinate();
    if (!location) return;
    block.value = location.block;
    updateRows();
    if (block.value) row.value = location.row;
    updateSlots();
    slot.value = location.slot ?? "";
    updateTiers();
    tier.value = location.tier ?? "";
    await selectStack(true);
    if (!location.slot) warning.textContent = "The selected stack has no complete 40 ft slot pair.";
    else if (!location.tier && !autoTier.checked) warning.textContent = "This footprint has no open tier. Choose a tier manually.";
  });
  block.addEventListener("change", () => { updateRows(); selectStack(); });
  row.addEventListener("change", () => { updateSlots(); selectStack(); });
  slot.addEventListener("change", () => { updateTiers(); selectStack(); });
  tier.addEventListener("change", selectCoordinate);
  equipment.addEventListener("change", selectCoordinate);
  autoTier.addEventListener("change", () => { syncTierMode(); selectCoordinate(); });
  return {
    element,
    open(suggestion) {
      containerSize = suggestion.row.size;
      checkedWeight = suggestion.calculation?.reject_heavier_on_lighter ? suggestion.row.weight : null;
      supportWeightPercent = suggestion.calculation?.max_support_weight_percent;
      autoTier.checked = true;
      options(block, "Select block", [...blocks.values()].filter(item => item.slots >= footprintSize())
        .map(item => choice(item.code)));
      updateRows();
      resetEquipment();
      element.hidden = false;
      block.focus();
    },
    warn(displaced) {
      const locationWarning = autoTier.checked && slot.value && !tier.value ?
        "This footprint has no open tier. Turn off Auto-select open tier to choose a tier." :
        displaced.length ? "This placement would replace " + displaced.join(", ") + "." : "";
      const otherSize = containerSize === "40" ? "20" : "40";
      const stacks = slot.value ? footprintStacks(currentBlock(), Number(row.value), Number(slot.value), containerSize) : [];
      const sizeMismatch = stacks.some(stack => stack.tiers.some(item => (item.size ?? "20") === otherSize));
      const exceedsWeightLimit = Number.isFinite(checkedWeight) && Number(tier.value) > 1 && stacks.some(stack =>
        stack.tiers.some(item => item.tier === Number(tier.value) - 1 && Number.isFinite(item.weight) &&
          checkedWeight > (item.weight * supportWeightPercent) / 100));
      const weightWarning = exceedsWeightLimit ?
        `Incoming weight exceeds ${supportWeightPercent}% of the supporting container's weight.` : "";
      const sizeWarning = sizeMismatch ? "Size mismatch. This " + containerSize +
        " ft placement overlaps a stack with " + otherSize + " ft containers." : "";
      const equipmentWarning = equipmentError || (hasEquipment && canPlaceWithoutEquipment && tier.value ?
        "Manual override will place this container without equipment." : "");
      warning.textContent = [sizeWarning, weightWarning, locationWarning, equipmentWarning].filter(Boolean).join(" ");
    },
    async refreshCoordinate() {
      syncTierMode();
      await refreshEquipment();
      return coordinate();
    },
    equipmentReady: () => canPlaceWithoutEquipment || Boolean(equipment.value),
    refreshSelectedStack
  };
}

function footprintStacks(block, row, slot, size) {
  const anchor = (row - 1) * block.slots + slot - 1;
  return size === "40" ? block.stacks.slice(anchor - 1, anchor + 1) : [block.stacks[anchor]];
}

function simulationAction(label, widestLabel, className) {
  const button = el("button", undefined, className);
  button.type = "button";
  button.dataset.widestLabel = widestLabel;
  const text = el("span", label);
  button.append(text);
  return {button, text};
}

async function simulationView(run, branches, simulation, onStart, stackOptions) {
  const {branch} = run;
  const {id} = simulation;
  const root = el("div");
  const canReorder = typeof globalThis.reorderStackingQueue === "function";
  const queue = inboundQueue(branch, {
    firstPendingPosition: () => run.processed + 1,
    onMove: canReorder ? (from, to) => reorder.move(from, to) : null,
    onSkip: focusControls,
    onDelete: typeof globalThis.deleteStackingQueueRow === "function" ? deleteContainer : null,
    onAdd: typeof globalThis.addStackingQueueRow === "function" ? addContainer : null,
    onEdit: typeof globalThis.editStackingQueueRow === "function" ? editContainer : null
  });
  const {panel: queuePanel, track, cardAt, refreshDetails} = queue;
  const placedTracePositions = new Map();
  const mapOptions = {
    editable: run.processed === 0 && typeof globalThis.updateStackingBlockAccess === "function",
    ...stackOptions,
    onStageShiftPlan: typeof globalThis.stageStackingContainerShiftPlan === "function" ? stageShiftPlan : null,
    hasPendingShift: () => Boolean(branch.queue[run.processed]?.shift_move),
    traceAction(containerId) {
      const position = placedTracePositions.get(containerId);
      return position === undefined ? null : () => openTrace(position);
    },
    onStackEdit: async queuedRow => {
      clearComparison();
      if (queuedRow) {
        queue.insertCard(queuedRow);
        run.suggestion = null;
        run.equipmentChoice = null;
        await update({preserveSelection: true});
      } else if (finished()) showTrace(true);
      else await loadSuggestion({yardEdited: true});
    },
    onChange: async (block, side, value) => {
      const result = await editPreview(globalThis.updateStackingBlockAccess({
        id, branch: branch.branch_code, policies: [{block_id: block.id, ...block.border_access, [side]: value}]
      }));
      await loadSuggestion({yardEdited: true});
      return result;
    },
    onStackingStart: globalThis.updateStackingBlockStart ? async (block, preference) => {
      const result = await editPreview(globalThis.updateStackingBlockStart({id, branch: branch.branch_code, block_id: block.id, preference}));
      if (!finished() && (result.effective[preference.axis] || block.stacking_start.effective[preference.axis])) {
        await loadSuggestion({yardEdited: true});
      }
      return result;
    } : null,
    onPriorityMultiplier: globalThis.updateStackingBlockPriorityMultiplier ? async (block, multiplier) => {
      const result = await editPreview(globalThis.updateStackingBlockPriorityMultiplier({id, branch: branch.branch_code,
        block_id: block.id, block_priority_multiplier: multiplier}));
      if (!finished()) await loadSuggestion({yardEdited: true});
      return result;
    } : null,
    onSave: globalThis.saveStackingBlockSettings ? block =>
      savePreviewBlockSettings({id, branch: branch.branch_code, block_id: block.id}) : null,
    onSelectionChange: () => {
      if (!busy) picker.refreshSelectedStack();
    }
  };
  let map = createYardMap(branch, branches, mapOptions);
  const reorder = canReorder ?
    enableQueueReordering(queue, run, id, () => map.blockSettingsBusy(), loadSuggestion) : null;
  const controls = el("div", undefined, "simulation-controls actions");
  controls.setAttribute("role", "group");
  controls.setAttribute("aria-label", "Simulation controls");
  const progress = el("strong");
  progress.tabIndex = -1;
  progress.setAttribute("aria-live", "polite");
  const progressControls = el("div", undefined, "simulation-progress actions");
  const relocate = el("button", "Relocate equipment", "secondary");
  relocate.type = "button";
  relocate.setAttribute("aria-haspopup", "dialog");
  relocate.hidden = typeof globalThis.relocateStackingEquipment !== "function";
  const equipmentStatus = el("output", undefined, "simulation-equipment-status");
  const lockEquipment = el("input");
  lockEquipment.type = "checkbox";
  lockEquipment.checked = simulation.equipment_scope === "block";
  const lockLabel = el("label", undefined, "simulation-equipment-lock");
  lockLabel.append(lockEquipment, "Lock equipment to assigned blocks");
  progressControls.append(progress, relocate);
  if (stackOptions.updateEquipmentScope) progressControls.append(lockLabel);
  progressControls.append(equipmentStatus);
  const placeManualLabel = "Place using manual input";
  const useEngineLabel = "Use engine recommendation";
  const runToEndLabel = "Run to end";
  const skip = el("button", "Skip container", "secondary");
  skip.type = "button";
  const {button: next, text: nextText} = simulationAction("", placeManualLabel);
  const {button: chooseAlternate, text: alternateText} = simulationAction("Use manual input", useEngineLabel, "secondary");
  chooseAlternate.setAttribute("aria-controls", "alternate-location");
  const picker = alternateLocationPicker(branch, selectAlternate, () => map.selectedLocation(), (destination, pickBest) =>
    globalThis.getStackingManualEquipment({id, branch: branch.branch_code,
      suggestion_id: run.suggestion.suggestion_id, destination, preferred_first: pickBest}));
  const {button: runToEnd, text: runToEndText} = simulationAction(runToEndLabel, runToEndLabel, "secondary");
  const viewTrace = el("button", "View trace", "secondary");
  viewTrace.type = "button";
  const {button: runButton, text: runText} = simulationAction("Run", "Pause", "secondary");
  const delay = el("input");
  delay.type = "number";
  delay.required = true;
  delay.min = "0";
  delay.max = String(2147483647 / 1000); // Browser timers use a signed 32-bit millisecond delay.
  delay.step = "any";
  delay.value = run.delaySeconds ?? 1;
  delay.addEventListener("change", () => {
    if (delay.validity.valid) run.delaySeconds = delay.valueAsNumber;
  });
  const delayLabel = el("label", "Delay (s)", "simulation-delay");
  delayLabel.append(delay);
  const runControls = el("div", undefined, "simulation-run-controls actions");
  runControls.append(runButton, delayLabel);
  const compare = el("button", "Compare yard", "secondary");
  compare.type = "button";
  const snapshotPicker = el("input");
  snapshotPicker.type = "file";
  snapshotPicker.accept = ".csv";
  snapshotPicker.hidden = true;
  const buttons = el("div", undefined, "simulation-actions actions");
  const more = el("button", "⋯", "simulation-more secondary");
  more.type = "button";
  more.setAttribute("aria-label", "More actions");
  more.title = "More actions";
  more.setAttribute("aria-controls", "simulation-more-actions");
  more.setAttribute("aria-expanded", "false");
  const additional = el("div", undefined, "simulation-more-actions actions");
  additional.id = "simulation-more-actions";
  additional.append(chooseAlternate, viewTrace, runControls, runToEnd, compare);
  buttons.append(skip, next, more, additional);
  controls.append(progressControls, buttons);
  const outcome = el("div", undefined, "simulation-outcome");
  const traceLabel = el("label", undefined, "simulation-trace-picker");
  const tracePicker = el("select");
  const currentOption = el("option", "Current container");
  currentOption.value = "current";
  tracePicker.append(currentOption);
  traceLabel.append(el("strong", "View assignment"), tracePicker);
  const assignmentHeading = el("div", undefined, "simulation-assignment-heading");
  const heading = el("h3");
  const equipmentPicker = el("select");
  equipmentPicker.setAttribute("aria-label", "Suggested assignment equipment");
  equipmentPicker.hidden = true;
  const equipmentCodes = [...new Set([
    ...branch.yard_map.ground_equipment_codes,
    ...branch.yard_map.blocks.flatMap(block => block.equipment_codes ?? [])
  ])].sort();
  relocate.disabled = !equipmentCodes.length;
  assignmentHeading.append(heading, equipmentPicker);
  const status = el("p");
  status.setAttribute("role", "status");
  const details = el("div");
  outcome.append(assignmentHeading, traceLabel, picker.element, status, details);
  const comparison = el("div", undefined, "yard-comparison");
  const comparisonStatus = el("p");
  comparisonStatus.setAttribute("role", "status");
  const comparisonResult = el("div");
  comparison.append(el("h3", "Yard comparison"), comparisonStatus, comparisonResult);
  comparison.hidden = !run.comparison;
  if (run.comparison) comparisonResult.append(yardComparisonResults(run.comparison));
  root.append(queuePanel, controls, outcome, snapshotPicker, comparison, map.element);

  function focusControls() {
    const available = [next, skip].find(button => !button.hidden && !button.disabled);
    (available ?? progress).focus();
  }

  function toggleMore(expanded) {
    more.setAttribute("aria-expanded", String(expanded));
  }

  more.addEventListener("click", () => toggleMore(more.getAttribute("aria-expanded") === "false"));
  controls.addEventListener("keydown", event => {
    if (event.key !== "Escape" || more.getAttribute("aria-expanded") !== "true" || !more.getClientRects().length) return;
    event.preventDefault();
    toggleMore(false);
    more.focus();
  });
  root.addEventListener("pointerdown", event => {
    if (!controls.contains(event.target)) toggleMore(false);
  });
  root.addEventListener("focusin", event => {
    const target = event.target;
    if (controls.contains(target) || target.closest("dialog[open]")) return;
    toggleMore(false);
    requestAnimationFrame(() => {
      if (target !== document.activeElement) return;
      const bar = controls.getBoundingClientRect();
      const focused = target.getBoundingClientRect();
      if (focused.bottom > bar.top && focused.top < bar.bottom) {
        window.scrollBy(0, focused.top - bar.bottom - 8);
      }
    });
  });

  function scrollBelowControls(panel) {
    panel.style.scrollMarginTop = Math.max(92, controls.offsetHeight + 8) + "px";
    panel.scrollIntoView({block: "start"});
  }

  function reportComparison(text, error = false) {
    comparison.hidden = false;
    comparisonStatus.textContent = text;
    comparisonStatus.classList.toggle("not-ready", error);
  }

  compare.addEventListener("click", () => snapshotPicker.click());
  onFile(snapshotPicker, async file => {
    reportComparison("Comparing yards…");
    scrollBelowControls(comparison);
    const result = await globalThis.compareStackingYard({
      id, branch: branch.branch_code, name: file.name, text: await readText(file)
    });
    run.comparison = result;
    comparisonResult.replaceChildren(yardComparisonResults(result));
    reportComparison("");
  }, reportComparison);

  const finished = () => run.processed === branch.queue.length;

  function appendTraceOption({row, calculation}) {
    const option = el("option", "#" + row.position + " " + (row.container_id || "Missing container ID"));
    option.value = String(row.position - 1);
    tracePicker.append(option);
    if (row.status === "placed" && !row.dummy && calculation) {
      placedTracePositions.set(row.container_id, option.value);
    }
  }
  run.traces.forEach(appendTraceOption);

  let suggestionError = "";
  let choosingAlternate = false;
  let manualDestination = null;
  let pauseRun = null;
  async function loadSuggestion({yardEdited = false, preserveSelection = yardEdited, batchEquipmentCode} = {}) {
    const keepManual = yardEdited && choosingAlternate;
    if (run.equipmentChoice?.inputPosition !== branch.queue[run.processed]?.input_position) {
      run.equipmentChoice = null;
    }
    run.suggestion = null;
    manualDestination = null;
    choosingAlternate = false;
    suggestionError = "";
    tracePicker.value = "current";
    if (!pauseRun) showTrace(preserveSelection);
    try {
      const equipmentCode = batchEquipmentCode === undefined ? run.equipmentChoice?.code ?? null : batchEquipmentCode;
      run.suggestion = await globalThis.suggestStackingAssignment({id, branch: branch.branch_code,
        forced_equipment_code: equipmentCode});
    } catch (error) {
      suggestionError = error.message;
    }
    if (run.suggestion?.calculation) {
      const row = branch.queue[run.processed];
      if (row.status === "invalid") {
        const pending = {...row, status: "pending", reason: null};
        branch.queue[run.processed] = pending;
        renderInboundCard(cardAt(run.processed), pending);
        refreshDetails();
      }
      if (keepManual) {
        manualDestination = await picker.refreshCoordinate();
        choosingAlternate = true;
      }
    }
    showTrace(preserveSelection);
  }

  equipmentPicker.addEventListener("change", async () => {
    if (busy || map.blockSettingsBusy() || (!run.suggestion?.calculation && !run.suggestion?.row.shift_move?.deferred)) {
      equipmentPicker.value = run.suggestion?.forced_equipment_code ?? "";
      return;
    }
    const code = equipmentPicker.value;
    run.equipmentChoice = code ? {inputPosition: run.suggestion.row.input_position, code} : null;
    const restoreFocus = document.activeElement === equipmentPicker;
    await action(loadSuggestion);
    if (restoreFocus && !equipmentPicker.hidden) equipmentPicker.focus({preventScroll: true});
  });

  function selectAlternate(destination) {
    manualDestination = destination;
    showTrace();
  }

  function displacedContainers() {
    if (!manualDestination) return [];
    const {block, row, slot, tier} = manualDestination;
    const yardBlock = branch.yard_map.blocks.find(item => item.code === block);
    const ids = footprintStacks(yardBlock, row, slot, run.suggestion.row.size)
      .flatMap(stack => stack.tiers.filter(item => item.tier === tier && item.container_id).map(item => item.container_id));
    return [...new Set(ids)];
  }

  chooseAlternate.addEventListener("click", () => {
    if (busy || map.blockSettingsBusy()) return;
    choosingAlternate = !choosingAlternate;
    if (choosingAlternate) picker.open(run.suggestion);
    else manualDestination = null;
    showTrace();
  });

  function suggestedLocation(suggestion) {
    const move = suggestion?.row.shift_move;
    if (move && suggestion.row.status !== "suggested") return null;
    if (move?.lift_on && move.equipment) return move.source;
    return move?.destination ?? suggestion?.calculation?.candidates.find(candidate => candidate.selected);
  }

  function setEquipmentOptions(select, automaticLabel, forcedLabel, {allowUnassigned = false} = {}) {
    const automatic = el("option", automaticLabel);
    automatic.value = "";
    select.replaceChildren(automatic);
    if (equipmentCodes.length) {
      const assigned = !allowUnassigned && simulation.equipment_scope === "block" ?
        new Set(branch.yard_map.blocks.flatMap(block => block.equipment_codes ?? [])) : null;
      const forced = el("optgroup");
      forced.label = forcedLabel;
      for (const code of equipmentCodes) {
        const option = el("option", code);
        option.disabled = assigned !== null && !assigned.has(code);
        forced.append(option);
      }
      select.append(forced);
    }
  }

  lockEquipment.addEventListener("change", async () => {
    if (!busy && !map.blockSettingsBusy() && !stackOptions.hasStagedShift()) {
      equipmentStatus.textContent = "";
      equipmentStatus.classList.remove("not-ready");
      await action(async () => {
        await stackOptions.updateEquipmentScope(lockEquipment.checked ? "block" : "yard");
        map.refreshEquipmentScope();
        if (!finished()) await loadSuggestion({yardEdited: true});
      }, text => {
        equipmentStatus.textContent = text;
        equipmentStatus.classList.add("not-ready");
      });
    }
    lockEquipment.checked = simulation.equipment_scope === "block";
  });

  relocate.addEventListener("click", () => {
    if (busy || map.blockSettingsBusy()) return;
    const title = "Relocate equipment";
    const dialog = el("dialog", undefined, "simulation-run-dialog equipment-relocation-dialog");
    dialog.setAttribute("aria-label", title);
    const form = el("form");
    const machine = el("select");
    machine.required = true;
    setEquipmentOptions(machine, "Select equipment", "Registered equipment", {allowUnassigned: true});
    machine.firstElementChild.disabled = true;
    const machineLabel = el("label", "Equipment");
    machineLabel.append(machine);
    const currentLocation = el("p", undefined, "equipment-current-location");
    currentLocation.id = "equipment-current-location";
    currentLocation.setAttribute("role", "status");
    machine.setAttribute("aria-describedby", currentLocation.id);
    const block = el("select");
    block.required = true;
    const prompt = el("option", "Select destination block");
    prompt.value = "";
    prompt.disabled = true;
    block.append(prompt);
    for (const yardBlock of branch.yard_map.blocks) {
      const option = el("option", yardBlock.code);
      option.value = yardBlock.id;
      block.append(option);
    }
    const row = el("input");
    const slot = el("input");
    const limits = el("p", undefined, "equipment-relocation-limits");
    limits.id = "equipment-relocation-limits";
    for (const coordinate of [row, slot]) {
      coordinate.type = "number";
      coordinate.required = true;
      coordinate.min = "1";
      coordinate.step = "1";
      coordinate.setAttribute("aria-describedby", limits.id);
    }
    const fields = el("div", undefined, "equipment-relocation-fields");
    for (const [label, field] of [["Destination block", block], ["Row", row], ["Slot", slot]]) {
      const wrapper = el("label", label);
      wrapper.append(field);
      fields.append(wrapper);
    }
    const feedback = el("p", undefined, "not-ready equipment-relocation-error");
    feedback.setAttribute("role", "alert");
    const submit = el("button", "Relocate");
    submit.type = "submit";
    const cancel = el("button", "Cancel", "secondary");
    cancel.type = "button";
    const actions = el("div", undefined, "actions");
    actions.append(submit, cancel);
    form.append(machineLabel, currentLocation, fields, limits, feedback, actions);
    dialog.append(el("h4", title), form);

    function updateDestinationLimits() {
      const destination = branch.yard_map.blocks.find(yardBlock => yardBlock.id === block.value);
      row.max = destination?.rows ?? "";
      slot.max = destination?.slots ?? "";
      limits.textContent = destination ? `Rows 1–${destination.rows} · Slots 1–${destination.slots}` : "";
      for (const control of [row, slot, submit]) control.disabled = !destination;
    }

    block.disabled = true;
    updateDestinationLimits();
    block.addEventListener("change", () => {
      feedback.textContent = "";
      updateDestinationLimits();
    });
    let locationRequest = 0;
    machine.addEventListener("change", async () => {
      const requestNumber = ++locationRequest;
      const isCurrent = () => dialog.open && requestNumber === locationRequest;
      block.disabled = true;
      block.value = row.value = slot.value = "";
      updateDestinationLimits();
      feedback.textContent = "";
      currentLocation.textContent = "Loading current location…";
      try {
        const location = await globalThis.getStackingEquipmentLocation({id, branch: branch.branch_code, equipment: machine.value});
        if (!isCurrent()) return;
        if (location) {
          block.value = location.block_id;
          row.value = location.row;
          slot.value = location.slot;
          currentLocation.textContent = `Currently at block ${location.block}, row ${location.row}, slot ${location.slot}.`;
        } else {
          currentLocation.textContent = "No current location set. Enter a destination.";
        }
      } catch {
        if (isCurrent()) currentLocation.textContent = "Could not load the current location. Enter a destination.";
      } finally {
        if (isCurrent()) {
          block.disabled = false;
          updateDestinationLimits();
        }
      }
    });

    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
    dialog.addEventListener("close", () => dialog.remove());
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (submit.disabled) return;
      const rowNumber = row.valueAsNumber;
      const slotNumber = slot.valueAsNumber;
      if (!Number.isSafeInteger(rowNumber) || !Number.isSafeInteger(slotNumber)) {
        feedback.textContent = "Enter whole numbers for row and slot.";
        return;
      }
      feedback.textContent = "";
      await action(async () => {
        const result = await editPreview(globalThis.relocateStackingEquipment({id, branch: branch.branch_code,
          equipment: machine.value, block_id: block.value, row: rowNumber, slot: slotNumber}));
        map.applyEquipmentRelocation(result.blocks);
        clearComparison();
        equipmentStatus.classList.remove("not-ready");
        equipmentStatus.textContent = `${result.equipment} moved to block ${block.selectedOptions[0].textContent}, row ${rowNumber}, slot ${slotNumber}.`;
        dialog.close();
        if (!finished()) await loadSuggestion({yardEdited: true});
      }, text => { feedback.textContent = text; });
      if (!dialog.open) relocate.focus({preventScroll: true});
    });
    root.append(dialog);
    dialog.showModal();
    machine.focus();
  });

  function showTrace(preserveSelection = false) {
    const current = tracePicker.value === "current";
    const trace = current ? run.suggestion : run.traces[Number(tracePicker.value)];
    const winner = current ? suggestedLocation(trace) : null;
    const move = trace?.row.shift_move;
    const liftOn = move?.lift_on;
    const manual = current ? manualDestination : trace?.manual_destination;
    const alternate = manual ?? trace?.calculation?.candidates.find(candidate => candidate.candidate_rank === trace.alternate_rank);
    const canChoose = current && !move && Boolean(trace?.calculation);
    const manualMode = canChoose && choosingAlternate;
    chooseAlternate.hidden = !canChoose;
    alternateText.textContent = !choosingAlternate ? "Use manual input" : winner ? useEngineLabel : "Cancel manual placement";
    chooseAlternate.setAttribute("aria-expanded", String(manualMode));
    picker.element.hidden = !manualMode;
    picker.warn(displacedContainers());
    heading.textContent = manualMode ? "Manual assignment" : current ? "Suggested assignment" : "Assignment trace";
    const showEquipmentPicker = !manualMode && (canChoose || (current && move?.deferred));
    equipmentPicker.hidden = !showEquipmentPicker;
    if (showEquipmentPicker) {
      const recommendation = trace.recommended_equipment;
      const automaticLabel = (recommendation ?? (equipmentCodes.length ? "Automatic" : "No equipment")) + " (Recommended)";
      setEquipmentOptions(equipmentPicker, automaticLabel, "Force one machine for this assignment");
      equipmentPicker.value = trace.forced_equipment_code ?? "";
    }
    skip.hidden = !current || !trace || Boolean(move);
    next.hidden = !current || (trace ? !(move || manualMode || winner) : !suggestionError);
    const manualIncomplete = manualMode && (!manual || !picker.equipmentReady());
    for (const button of [next, runButton, runToEnd]) {
      const awaitingMove = move?.deferred || move?.return_after_lift_on;
      const locked = manualIncomplete || (button === next && current && awaitingMove && !winner);
      if (locked || button.dataset.accessLocked === "true") button.disabled = locked;
      button.dataset.accessLocked = String(locked);
    }
    runControls.hidden = runToEnd.hidden = !pauseRun && (!current || !trace);
    if (!trace) {
      nextText.textContent = "Retry suggestion";
      status.classList.toggle("not-ready", Boolean(suggestionError));
      status.textContent = suggestionError || "Calculating the suggested assignment…";
      details.replaceChildren();
      map.showTrace(null);
      return;
    }
    const {row, location, calculation} = trace;
    const shifts = manual ? [] : trace.inbound_shifts ?? [];
    const returns = trace.shift_returns ?? [];
    const label = "#" + row.position + " " + (row.container_id || "Missing container ID");
    status.classList.remove("not-ready");
    if (current) {
      nextText.textContent = liftOn ? "Lift on / delete container" : move ? "Execute move order" : manualMode ? placeManualLabel :
        shifts.length ? "Shift and place" : "Place container";
      status.textContent = move ? label + " · " + (winner ? move.equipment + " · " + placementLocation(move.source, row.size) +
        (liftOn ? "" : " → " + placementLocation(move.destination, row.size)) : row.reason) :
        manual || winner ? label + (alternate ? " · Alternate selected · " : " · ") +
        placementLocation(alternate ?? winner, row.size) :
        label + " · " + row.reason;
    } else {
      status.textContent = liftOn ? label + " removed · " + placementLocation(move.source, row.size) + " · " + move.equipment :
        location ? label + (alternate ? " placed at alternate · " : " placed · ") + location :
        label + (row.status === "invalid" ? " skipped · " : " unplaced · ") + row.reason;
    }
    details.replaceChildren();
    if (move?.temporary) {
      details.append(el("p", move.destination.buffer ? "Temporary buffer. This container returns after lift-on." :
        "Temporary staging with pyramid and weight checks relaxed. This container returns after lift-on."));
    }
    function renderMoves(label, orders) {
      const moves = table(["Container", "From", "To", "Equipment"], orders.map(shift => [
        shift.container_id, placementLocation(shift.source, shift.size), placementLocation(shift.destination, shift.size),
        shift.equipment
      ]));
      moves.querySelector("table").setAttribute("aria-label", label);
      details.append(el("h4", label), moves);
    }
    if (shifts.length) renderMoves(current ? "Shifts before placement" : "Shifts completed before placement", shifts);
    if (liftOn && returns.length) renderMoves(current ? "Returns after lift-on" : "Planned returns after lift-on", returns);
    if (calculation) {
      details.append(placementTrace(calculation, row.status, row.size, alternate, manual, trace.displaced, !showEquipmentPicker));
    }
    const historical = !current && row.position !== run.processed;
    map.showTrace(current ? {...trace, manual_destination: manualDestination} : trace, {
      historical,
      placed: !current && !historical ? run.last?.placement : null,
      moveSource: current ? move?.source ?? move?.initial_source : null,
      preserveSelection: manualMode || preserveSelection
    });
    picker.refreshSelectedStack();
  }
  function openTrace(position) {
    if (busy) return;
    if (position !== undefined) {
      tracePicker.value = position;
      showTrace(true);
    }
    scrollBelowControls(outcome);
    tracePicker.focus({preventScroll: true});
  }
  tracePicker.addEventListener("change", () => showTrace());
  viewTrace.addEventListener("click", () => openTrace());

  function updateProgress() {
    const unplaced = run.processed - run.placed - run.removed - run.invalid;
    const completed = run.placed + " placed" + (run.removed ? " · " + run.removed + " removed" : "");
    progress.textContent = !branch.queue.length ? "No containers to process." : finished() && !pauseRun ?
      "Simulation complete · " + completed + " · " + unplaced + " unplaced · " + run.invalid + " invalid" :
      run.processed + " of " + branch.queue.length + " processed · " + completed;
  }

  function revealQueuePosition() {
    const done = finished();
    const card = cardAt(done ? run.processed - 1 : run.processed);
    track.querySelector('[aria-current="step"]')?.removeAttribute("aria-current");
    if (card) {
      if (!done) card.setAttribute("aria-current", "step");
      const revealCurrent = () => {
        const item = card.matches(".inbound-shift-cards > :first-child") ? card.closest(".inbound-shift-group") : card;
        track.scrollLeft += (item.getBoundingClientRect().left - track.getBoundingClientRect().left) / pageScale -
          parseFloat(getComputedStyle(track).paddingLeft);
      };
      if (track.isConnected) revealCurrent();
      else requestAnimationFrame(revealCurrent);
    }
  }

  async function update({preserveSelection = false} = {}) {
    reorder?.refresh();
    refreshDetails();
    map.setBlockSettingsEditable(run.processed === 0 && typeof globalThis.updateStackingBlockAccess === "function");
    const done = finished();
    updateProgress();
    const scopeLocked = stackOptions.hasStagedShift();
    lockEquipment.dataset.accessLocked = String(scopeLocked);
    lockEquipment.disabled = scopeLocked;
    lockLabel.title = scopeLocked ? "Finish staged shifts before changing equipment scope." :
      "Applies to container operations across all branches. Relocate equipment to change its assigned block.";
    compare.hidden = !done || !run.last || typeof globalThis.compareStackingYard !== "function";
    map.element.querySelector("h3").textContent = done && run.last ? "Final yard map" : "Yard map";
    revealQueuePosition();
    viewTrace.hidden = traceLabel.hidden = !run.last;
    outcome.hidden = done && !run.last;
    if (outcome.hidden) {
      skip.hidden = next.hidden = chooseAlternate.hidden = runControls.hidden = runToEnd.hidden = true;
      map.showTrace(null);
      return;
    }
    currentOption.hidden = done;
    tracePicker.value = done ? String(run.processed - 1) : "current";
    if (!done && !run.suggestion) await loadSuggestion({preserveSelection});
    else showTrace(preserveSelection);
  }

  function clearComparison() {
    if (run.comparison) {
      run.comparison = null;
      comparison.hidden = true;
      comparisonResult.replaceChildren();
    }
  }

  async function stageShiftPlan(planId) {
    if (busy || map.blockSettingsBusy()) throw new Error("Wait for the current yard operation to finish.");
    let failure;
    await action(async () => {
      const staged = await editPreview(globalThis.stageStackingContainerShiftPlan({
        id, branch: branch.branch_code, plan_id: planId, deferred: true
      }));
      queue.replacePending(staged.pending_queue, run.processed);
      run.suggestion = null;
      run.equipmentChoice = null;
      clearComparison();
      await update();
      queue.report("Shift plan staged in the inbound queue.");
      queue.focusCard(cardAt(run.processed));
    }, text => { failure = new Error(text); });
    if (failure) throw failure;
  }

  async function addContainer(fields) {
    if (map.blockSettingsBusy()) throw new Error("Wait for the block settings change to finish.");
    const row = await editPreview(globalThis.addStackingQueueRow({id, branch: branch.branch_code, ...fields}));
    queue.insertCard(row);
    clearComparison();
    await update();
    return row;
  }

  async function editContainer(fields) {
    if (map.blockSettingsBusy()) throw new Error("Wait for the block settings change to finish.");
    const row = await editPreview(globalThis.editStackingQueueRow({id, branch: branch.branch_code, ...fields}));
    branch.queue[row.position - 1] = row;
    if (row.position === run.processed + 1) await loadSuggestion();
    return row;
  }

  function deleteContainer(row) {
    if (busy || map.blockSettingsBusy() || row.position <= run.processed || row.shift_move) return;
    const {position, input_position, container_id} = row;
    const label = container_id ? "container " + container_id : "row #" + position;
    if (!window.confirm("Delete " + label + " from the inbound queue?")) return;
    return action(async () => {
      await editPreview(globalThis.deleteStackingQueueRow({id, branch: branch.branch_code, input_position}));
      queue.removeCard(position);
      if (position === run.processed + 1) run.suggestion = null;
      await update();
      queue.focusAfterRemoval(position);
      queue.report((container_id || "Row #" + position) + " deleted from the inbound queue.");
    }, queue.report);
  }

  async function stepForward(batchEquipmentCode, skipping) {
    const move = branch.queue[run.processed].shift_move;
    const chooseEquipment = batchEquipmentCode !== undefined && !manualDestination && (!move || move.deferred) &&
      run.suggestion?.forced_equipment_code !== batchEquipmentCode;
    const request = {id, branch: branch.branch_code, position: run.processed + 1};
    if (skipping) {
      request.skip = true;
      request.suggestion_id = run.suggestion?.suggestion_id;
    } else {
      request.manual_destination = manualDestination;
      if (chooseEquipment) request.forced_equipment_code = batchEquipmentCode;
      else request.suggestion_id = run.suggestion?.suggestion_id;
    }
    let step;
    try {
      step = await editPreview(globalThis.stepStackingSimulation(request));
    } catch (error) {
      if (chooseEquipment || manualDestination !== null) run.suggestion = null;
      throw error;
    }
    const card = cardAt(run.processed);
    card.removeAttribute("aria-current");
    renderInboundCard(card, step.row);
    branch.queue[run.processed] = step.row;
    run.suggestion = null;
    run.equipmentChoice = null;
    choosingAlternate = false;
    manualDestination = null;
    run.processed++;
    if (step.pending_queue) queue.replacePending(step.pending_queue, run.processed);
    if (run.processed === 1) {
      map.setBlockSettingsEditable(false);
      onStart();
    }
    run.placed += Number(step.row.status === "placed");
    run.removed += Number(step.row.status === "removed");
    run.invalid += Number(step.row.status === "invalid");
    run.last = step;
    const trace = {row: step.row, calculation: step.calculation, alternate_rank: step.alternate_rank,
      inbound_shifts: step.inbound_shifts, shift_returns: step.shift_returns,
      manual_destination: step.manual_destination, displaced: step.placement?.displaced,
      location: step.placement && placementLocation(step.placement)};
    run.traces.push(trace);
    appendTraceOption(trace);
    if (step.source_placement) map.applyPlacement(step.source_placement);
    for (const placement of step.shift_placements ?? []) map.applyPlacement(placement);
    if (step.placement) {
      map.applyPlacement(step.placement, step.row);
      if (step.placement.manual) {
        const previousMap = map.element;
        map = createYardMap(branch, branches, {...mapOptions, editable: false});
        previousMap.replaceWith(map.element);
      }
    }
  }

  function promptRun(mode) {
    if (busy || map.blockSettingsBusy() || finished()) return;
    if (mode === "timed" && !delay.reportValidity()) return;
    const title = "Equipment for this run";
    const dialog = el("dialog", undefined, "simulation-run-dialog");
    dialog.setAttribute("aria-label", title);
    const form = el("form");
    const select = el("select");
    setEquipmentOptions(select, "Use engine-recommended equipment", "Force one machine for the run");
    const equipmentLabel = el("label", "Equipment");
    equipmentLabel.append(select);
    form.append(equipmentLabel);
    if (manualDestination) form.append(el("p", "The current manual placement will use its selected equipment."));
    const start = el("button", "Start run");
    start.type = "submit";
    const cancel = el("button", "Cancel", "secondary");
    cancel.type = "button";
    const actions = el("div", undefined, "actions");
    actions.append(start, cancel);
    form.append(actions);
    dialog.append(el("h4", title), form);

    cancel.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => dialog.remove());
    form.addEventListener("submit", event => {
      event.preventDefault();
      dialog.close();
      advance(mode, select.value || null);
    });
    root.append(dialog);
    dialog.showModal();
    select.focus();
  }

  function advance(mode, batchEquipmentCode) {
    if (busy || map.blockSettingsBusy()) return;
    const timed = mode === "timed";
    const toEnd = mode === "toEnd";
    const skipping = mode === "skip";
    const automatic = timed || toEnd;
    const delayMs = delay.valueAsNumber * 1000;
    const displaced = skipping ? [] : displacedContainers();
    if (displaced.length && !window.confirm("Replace " + displaced.join(", ") + " in this simulation?")) return;
    return action(async () => {
      let paused = false;
      let endDelay = null;
      let delayPending = false;
      track.inert = true;
      if (automatic) {
        pauseRun = () => {
          paused = true;
          runButton.disabled = true;
          endDelay?.();
        };
        runText.textContent = "Pause";
        runButton.focus({preventScroll: true});
      }
      if (toEnd) runToEndText.textContent = "Running…";
      const releaseWakeLock = automatic ? keepSimulatorAwake() : undefined;
      try {
        if (toEnd) map.showTrace(null);
        while (!paused && !finished()) {
          await stepForward(batchEquipmentCode, skipping);
          if (!automatic) break;
          updateProgress();
          if (!timed) continue;

          revealQueuePosition();
          viewTrace.hidden = traceLabel.hidden = false;
          const done = finished();
          if (done) {
            tracePicker.value = String(run.processed - 1);
            showTrace();
          } else {
            await loadSuggestion({batchEquipmentCode});
            if (!run.suggestion) throw new Error(suggestionError || "The next assignment is unavailable.");
          }

          delayPending ||= Boolean(run.last.placement) || run.last.row.status === "removed";
          // Rows with no yard operation can advance while finding the next one to display.
          if (paused || !delayPending || (!done && !suggestedLocation(run.suggestion))) continue;
          await new Promise(resolve => {
            const timer = setTimeout(resolve, delayMs);
            endDelay = () => {
              clearTimeout(timer);
              resolve();
            };
          });
          endDelay = null;
          delayPending = false;
        }
      } finally {
        releaseWakeLock?.();
        track.inert = false;
        runToEndText.textContent = runToEndLabel;
        if (automatic) {
          pauseRun = null;
          runButton.disabled = true;
          runText.textContent = "Run";
        }
        if (timed && run.suggestion && run.suggestion.forced_equipment_code !== (run.equipmentChoice?.code ?? null)) {
          run.suggestion = null;
        }
        await update();
      }
    }, (text, error) => {
      outcome.hidden = false;
      status.textContent = text;
      status.classList.toggle("not-ready", error);
    }, {keepEnabled: automatic ? runButton : null});
  }

  next.addEventListener("click", () => run.suggestion ? advance("single") : action(loadSuggestion));
  skip.addEventListener("click", async () => {
    await advance("skip");
    if (skip.hidden && document.activeElement === document.body) focusControls();
  });
  runButton.addEventListener("click", () => pauseRun ? pauseRun() : promptRun("timed"));
  runToEnd.addEventListener("click", () => promptRun("toEnd"));
  await update();
  return root;
}

const comparisonStatuses = {
  moved: "Different placement",
  simulated_only: "Simulation only",
  reference_only: "CSV only"
};
const comparisonPercent = new Intl.NumberFormat(undefined, {style: "percent", maximumFractionDigits: 1});
const comparisonDelta = new Intl.NumberFormat(undefined, {signDisplay: "exceptZero", maximumFractionDigits: 1});
const comparisonMetrics = [
  ["Containers", "containers"],
  ["Occupied tier positions", "occupied_tiers"],
  ["Tier capacity", "tier_capacity"],
  ["Occupancy rate", "occupancy_rate", true],
  ["Parameter compliance", "parameter_compliance", true],
  ["Stack slots with tier gaps", "anomalous_stacks"],
  ["Dummy tier positions", "dummy_tiers"]
];

function comparisonValue(value, isPercent) {
  if (value == null) return "—";
  return isPercent ? comparisonPercent.format(value) : value.toLocaleString();
}

function comparisonRate(value, side) {
  if (value == null) return comparisonValue(value, true);
  const rate = el("div", undefined, "comparison-rate comparison-rate-" + side);
  const meter = el("meter");
  meter.min = 0;
  meter.max = 1;
  meter.value = value;
  meter.setAttribute("aria-hidden", "true");
  rate.append(meter, el("span", comparisonValue(value, true)));
  return rate;
}

function comparisonPlacement(location) {
  if (!location) return "—";
  const slots = location.size === "40" ? (location.slot - 1) + "–" + location.slot : location.slot;
  return "Block " + location.block + " · Row " + location.row + " · Slot " + slots +
    " · Tier " + location.tier + " · " + location.size + " ft";
}

function comparisonOccupancy(metrics) {
  return comparisonValue(metrics.occupied_tiers) + " / " + comparisonValue(metrics.tier_capacity) +
    " · " + comparisonValue(metrics.occupancy_rate, true);
}

function placementDifferences(differences) {
  const panel = el("div");
  if (!differences.length) {
    panel.append(el("p", "All container placements match."));
    return panel;
  }
  const filters = el("div", undefined, "actions comparison-filters");
  const search = el("input");
  search.type = "search";
  search.placeholder = "Find a container ID";
  search.setAttribute("aria-label", "Find a container ID");
  const status = el("select");
  status.setAttribute("aria-label", "Placement difference type");
  for (const [value, text] of [["", "All differences"], ...Object.entries(comparisonStatuses)]) {
    const option = el("option", text);
    option.value = value;
    status.append(option);
  }
  filters.append(search, status);
  const results = el("div");
  const pages = el("div", undefined, "actions comparison-pages");
  const previous = el("button", "Previous", "secondary");
  const next = el("button", "Next", "secondary");
  previous.type = next.type = "button";
  const position = el("span");
  position.setAttribute("role", "status");
  pages.append(previous, position, next);
  panel.append(filters, results, pages);

  const pageSize = 100;
  let offset = 0;
  function render() {
    const query = search.value.trim().toUpperCase();
    const matches = differences.filter(item => (!status.value || item.status === status.value) &&
      item.container.includes(query));
    results.replaceChildren(matches.length ?
      table(["Container", "Difference", "Simulation placement", "CSV placement"],
        matches.slice(offset, offset + pageSize).map(item => [
          item.container, comparisonStatuses[item.status], comparisonPlacement(item.simulated),
          comparisonPlacement(item.reference)
        ])) : el("p", "No matching placement differences."));
    pages.hidden = matches.length <= pageSize;
    position.textContent = (offset + 1) + "–" + Math.min(offset + pageSize, matches.length) + " of " + matches.length;
    previous.disabled = offset === 0;
    next.disabled = offset + pageSize >= matches.length;
  }
  function filter() {
    offset = 0;
    render();
  }
  search.addEventListener("input", filter);
  status.addEventListener("change", filter);
  previous.addEventListener("click", () => { offset -= pageSize; render(); });
  next.addEventListener("click", () => { offset += pageSize; render(); });
  render();
  return panel;
}

function yardComparisonResults(result) {
  const panel = el("div");
  panel.append(el("p", result.branch + " · " + result.file));
  if (result.excluded) panel.append(el("p", "CSV rows outside the selected branch: " + result.excluded, "note"));
  if (result.issues.length) {
    const details = el("details");
    details.append(el("summary", "Skipped CSV records (" + result.issues.length + ")"),
      table(["CSV line", "Container", "Reason"], result.issues.map(item => [
        item.line, item.container || "—", item.message
      ])));
    panel.append(details);
  }
  panel.append(el("h4", "Yard overview"),
    table(["Metric", "Simulation", "Imported CSV", "Simulation − CSV"],
      comparisonMetrics.map(([label, key, percent]) => {
        const actual = result.simulated[key];
        const reference = result.reference[key];
        const delta = actual == null || reference == null ? "—" :
          comparisonDelta.format((actual - reference) * (percent ? 100 : 1)) + (percent ? " pp" : "");
        return [label,
          percent ? comparisonRate(actual, "simulated") : comparisonValue(actual),
          percent ? comparisonRate(reference, "reference") : comparisonValue(reference),
          delta];
      })));
  if (result.simulated.dummy_tiers) {
    panel.append(el("p", "Simulation occupancy includes temporary dummy tiers. CSV occupancy counts the imported containers.", "note"));
  }
  const blocks = el("details");
  blocks.append(el("summary", "Overview by block"),
    table(["Block", "Simulation containers", "CSV containers", "Simulation occupancy", "CSV occupancy",
      "Simulation compliance", "CSV compliance"], result.blocks.map(({block, simulated, reference}) => [
      block, simulated.containers, reference.containers,
      comparisonOccupancy(simulated), comparisonOccupancy(reference),
      comparisonValue(simulated.parameter_compliance, true), comparisonValue(reference.parameter_compliance, true)
    ])));
  panel.append(blocks, yardComparisonMap(result.blocks), el("h4", "Container placements"),
    el("p", result.counts.same + " matching · " + result.counts.moved + " different · " +
      result.counts.simulated_only + " simulation only · " + result.counts.reference_only + " CSV only"),
    placementDifferences(result.differences));
  return panel;
}

function placementLocation(placement, size = placement.size) {
  const slot = placement.stacks?.length === 2 || size === "40" ? "Slots " + (placement.slot - 1) + "–" + placement.slot :
    "Slot " + placement.slot;
  const row = placement.buffer ? "Temporary buffer" : "Row " + placement.row;
  return "Block " + placement.block + " · " + row + " · " + slot + " · Tier " + placement.tier;
}

const traceNumberFormat = new Intl.NumberFormat(undefined, {maximumSignificantDigits: 6});
const traceNumber = value => value == null ? "—" : traceNumberFormat.format(value);
const multiplierLabels = {
  mass_multiplier: "Mass multiplier",
  heavy_container_multiplier: "Heavy container multiplier",
  slot_adjacency_multiplier: "Slot adjacency multiplier",
  distance_multiplier: "Equipment distance multiplier",
  cluster_multiplier: "Size cluster multiplier",
  destination_access_multiplier: "Destination reachability multiplier",
  occupied_access_multiplier: "Occupied access preservation multiplier",
  future_access_multiplier: "Future access preservation multiplier",
  stacking_safety_multiplier: "Pyramid stacking multiplier",
  stacking_start_row_multiplier: "Start row multiplier",
  stacking_start_slot_multiplier: "Start slot multiplier",
  block_priority_multiplier: "Block priority multiplier",
  capacity_multiplier: "Stack capacity multiplier"
};

const equipmentAccessLabels = ["Equipment can reach the destination", "Occupied stacks losing access",
  "Future receiving options losing access"];

function equipmentAccessValues(candidate) {
  const destination = candidate.destination_accessible;
  return [
    destination == null ? "—" : destination ? "Yes" : "No",
    traceNumber(candidate.isolated_occupied_locations),
    traceNumber(candidate.isolated_future_locations)
  ];
}

function heuristicRows(candidate, multipliers = Object.keys(multiplierLabels)) {
  const start = candidate.stacking_start;
  return [
    ...(!hasEquipmentAccessDetails(candidate) ? [] :
      equipmentAccessValues(candidate).map((value, i) => [equipmentAccessLabels[i], value])),
    ...(candidate.overcapacity_tiers ? [["Tiers above capacity", candidate.overcapacity_tiers]] : []),
    ...stackingStartAxes.flatMap(axis => {
      if (!start || !multipliers.includes("stacking_start_" + axis + "_multiplier")) return [];
      const preference = start[axis];
      return [["Start stacking " + axis, preference ? stackingStartLabel(preference) +
        " · Half score at " + traceNumber(preference.half_distance) : "Off"]];
    }),
    ...multipliers.map(key => [multiplierLabels[key], traceNumber(candidate[key])]),
    ["Heuristic score", traceNumber(candidate.score)]
  ];
}

function hasEquipmentAccessDetails(candidate) {
  return candidate.destination_accessible != null || candidate.isolated_occupied_locations != null ||
    candidate.isolated_future_locations != null;
}

function heuristicTable(rows) {
  const breakdown = table(["Component", "Value"], rows);
  breakdown.classList.add("heuristic-breakdown");
  return breakdown;
}

function placementTrace(calculation, status, size, alternate, manual, displaced = [], showEquipment = true) {
  const number = traceNumber;
  const multipliers = calculation.enabled_multipliers ?? Object.keys(multiplierLabels);
  const reasons = {
    no_available_equipment: "No equipment can serve the block",
    unsupported_size: "Unsupported container size",
    invalid_location: "Invalid location",
    stack_unavailable: "Stack full or removed",
    size_conflict: "Stack serves a different container size",
    invalid_forty_foot_anchor: "Invalid 40 ft anchor slot",
    partner_size_conflict: "Partner slot incompatible",
    partner_tier_mismatch: "Partner slot has no matching tier",
    anomalous_stack: "Tier gap in the footprint",
    slot_adjacency_required: "Gap to the nearest occupied stack or closed row border",
    unsafe_stacking: "Stacking safety limit",
    heavier_than_support: `Incoming weight is above ${calculation.max_support_weight_percent}% of the supporting container's weight`,
    heavy_container_requires_new_stack: "Heavy container requires a new stack",
    destination_inaccessible: "Equipment cannot reach the destination",
    occupied_access_blocked: "Placement would block access to existing containers",
    future_access_blocked: "Placement would block access to future receiving locations"
  };
  const rejections = Object.entries(calculation.rejections).sort((a, b) => b[1] - a[1]);
  const rejected = rejections.reduce((total, [, count]) => total + count, 0);
  const feasible = calculation.checked - rejected;
  const winning = calculation.candidates.find(candidate => candidate.selected);
  const trace = el("div");
  const stages = el("ol", undefined, "simulation-trace-stages");
  for (const {score, status} of calculation.parameter_shift_attempts ?? []) {
    const group = score ? "Parameter group with score " + number(score) : "Unassigned stacks";
    const outcome = status === "plan_found" ? "Relocations made a placement possible." :
      status === "work_limit" ? "Relocation search reached its work limit." : "No relocation plan found.";
    stages.append(el("li", group + " had no direct placement. " + outcome));
  }
  stages.append(el("li", "Feasibility · " + number(feasible) + " of " + number(calculation.checked) +
    " locations passed" + (rejected ? " · " + number(rejected) + " rejected" : "")));
  if (feasible) {
    const rule = calculation.max_parameter_score > 0 ?
      "highest feasible parameter score " + number(calculation.max_parameter_score) :
      "no positive match, so only stacks without assigned parameters qualify";
    stages.append(el("li", "Parameter selection · " + rule + " · " +
      number(calculation.candidate_count) + " of " + number(feasible) + " advanced"));
  }
  if (winning) {
    const label = alternate ? "Engine recommendation" : status === "placed" ? "Selected location" : "Proposed location";
    const equipment = showEquipment ? " · " + (winning.equipment ?? "No equipment") : "";
    const decision = el("li", label + " · " + placementLocation(winning, size) + equipment);
    decision.append(heuristicTable(heuristicRows(winning, multipliers)));
    stages.append(decision);
    if (calculation.winning_score_ties > 1) {
      stages.append(el("li", "Tie-break · " + number(calculation.winning_score_ties) +
        " candidates tied for first. The engine ranked the first in yard scan order highest."));
    }
  }
  if (alternate) {
    const label = status === "placed" ? "Alternate placement" : "Alternate selected";
    const equipment = alternate.equipment ?? (status === "placed" || !manual ? "No equipment" : null);
    const decision = el("li", label + " · " + placementLocation(alternate, size) +
      (manual ? " · Manual override" : "") + (equipment ? " · " + equipment : ""));
    if (manual && displaced.length) decision.append(el("p", "Replaced " + displaced.join(", ") + "."));
    if (!manual) decision.append(heuristicTable(heuristicRows(alternate, multipliers)));
    stages.append(decision);
  }
  trace.append(stages);

  const details = el("details");
  details.append(el("summary", "Show calculation details"));
  if (rejected) {
    details.append(table(["First rule that rejected the location", "Locations"], rejections.map(([reason, count]) =>
      [reasons[reason] ?? reason, number(count)])));
  }
  if (calculation.parameter_scores.length) {
    details.append(table(["Parameter", "Match score"], calculation.parameter_scores.map(parameter => [
      "P" + parameter.id + (parameter.name ? " · " + parameter.name : ""), number(parameter.score)
    ])));
  }
  if (calculation.candidates.length) {
    const showEquipmentAccess = calculation.candidates.some(hasEquipmentAccessDetails);
    details.append(el("p", "Locations that passed parameter selection, in yard order."));
    if (calculation.prioritize_current_access) {
      details.append(el("p", calculation.prioritize_destination_access ?
        "Ranking prefers accessible destinations, then fewer occupied stacks losing access, then a higher heuristic score." :
        "Ranking prefers fewer occupied stacks losing access, then a higher heuristic score."));
    }
    if (multipliers.length) {
      details.append(el("p", "Heuristic score = " + multipliers.map(key => multiplierLabels[key].toLowerCase()).join(" × ")));
    }
    details.append(el("p", "Mass difference is the supporting container's weight minus the inbound weight."));
    function showCandidates() {
      if (!details.open) return;
      details.removeEventListener("toggle", showCandidates);
      details.append(table(["Location", "Selection", "Parameters", "Equipment", "Distance", "Mass difference",
        ...(showEquipmentAccess ? equipmentAccessLabels : []),
        ...multipliers.map(key => multiplierLabels[key]), "Heuristic score"],
      calculation.candidates.map(candidate => [
        placementLocation(candidate, size),
        candidate === alternate ? (status === "placed" ? "Alternate placed" : "Alternate selected") :
          candidate.selected ? (alternate ? "Engine recommendation" : status === "placed" ? "Selected" : "Proposed") : "Alternative",
        candidate.parameters.map(parameter => "P" + parameter).join(", ") || "—", candidate.equipment ?? "No equipment",
        candidate.equipment_outside_block ? "Outside block" : number(candidate.distance),
        number(candidate.mass_difference), ...(showEquipmentAccess ? equipmentAccessValues(candidate) : []),
        ...multipliers.map(key => number(candidate[key])), number(candidate.score)
      ])));
    }
    details.addEventListener("toggle", showCandidates);
  }
  trace.append(details);
  return trace;
}
