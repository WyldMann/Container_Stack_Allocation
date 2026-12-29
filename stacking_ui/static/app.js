"use strict";

const $ = id => document.getElementById(id);
// Pointer coordinates and element bounds are scaled, while element scroll offsets use layout pixels.
const pageScale = Number(getComputedStyle(document.body).zoom) || 1;
const descriptions = {
  terminal_branches: ["Terminal branches", "Branch codes, IDs, and display names."],
  yard_blocks: ["Yard blocks", "Dimensions, tier limits, and block positions."],
  block_settings: ["Block settings", "Set border access, starting positions, and the priority multiplier for each block."],
  existing_containers: ["Current containers", "The current yard snapshot."],
  inbound_containers: ["Inbound containers", "CSV rows set the initial queue order."],
  removed_slots: ["Removed slots", "Locations unavailable for stacking."],
  parameters: ["Parameters", "Matching criteria and their scores."],
  yard_planning: ["Yard planning", "Parameters assigned to yard locations."],
  master_equipment: ["Master equipment", "Equipment codes, types, and yard assignments from BRANCH."],
  equipment_history: ["Equipment locations", "Movement history used to select latest locations."]
};
const tomlEditors = {
  config: "config_toml",
  input: "input_toml",
  mapping: "mapping_toml"
};
const tomlDocuments = {};
const scanOrderPath = "heuristic.scan_order";
const reachStackerSideAccessPath = "feasibility.reach_stacker_20ft_side_access";
const slotAdjacencyPath = "feasibility.slot_adjacency_mode";
const legacyAdjacencyPath = "feasibility.require_slot_adjacency";
const slotAdjacencyHalfPath = "heuristic.hl_slot_adjacency";
const rejectHeavierPath = "feasibility.reject_heavier_on_lighter";
const supportWeightPercentPath = "feasibility.max_support_weight_percent";
const inboundMaxShiftsPath = "feasibility.inbound_max_shifts";
const weightScoringPath = "heuristic.enable_delta_container_mass";
const heavierFallbackPath = "heuristic.heavier_container_fallback_score";
const feasibilitySwitchDefaults = new Map([
  [reachStackerSideAccessPath, false], [rejectHeavierPath, true]
]);
const reachStackerHeightSettings = {
  intervening: {path: "feasibility.reach_stacker_jump_max_intervening_height", minimum: 0n, defaultValue: "3"},
  target: {path: "feasibility.reach_stacker_jump_max_target_height", minimum: 1n, defaultValue: "5"},
  offset: {path: "feasibility.reach_stacker_jump_placement_offset", maximum: 0n, defaultValue: "-1"}
};
const integerFeasibilitySettings = [
  ...Object.values(reachStackerHeightSettings),
  {path: inboundMaxShiftsPath, minimum: 0n, defaultValue: "0"}
];
const tomlInteger = /^[+-]?(?:0|[1-9](?:_?\d)*)$|^0x[\da-fA-F](?:_?[\da-fA-F])*$|^0o[0-7](?:_?[0-7])*$|^0b[01](?:_?[01])*$/;
const ruleModeChoices = [["off", "Off"], ["heuristic", "Reduce score"], ["feasibility", "Reject"]];
const heavyContainerModePath = "feasibility.heavy_container_start_mode";
const heavyContainerThresholds = {
  "feasibility.heavy_container_20ft_threshold": "24000",
  "feasibility.heavy_container_40ft_threshold": "28000"
};
const heavyContainerScoringOption = {key: "heavy_container_penalty_multiplier", defaultValue: "0.5",
  label: "Heavy container penalty multiplier",
  description: "Multiply the score by this value (0–1) for placing a heavy container above ground."};
const heavyContainerPenaltyPath = "heuristic." + heavyContainerScoringOption.key;
const containerWeightPaths = new Set([
  heavyContainerModePath, heavyContainerPenaltyPath, ...Object.keys(heavyContainerThresholds), supportWeightPercentPath
]);
const accessModeKeys = ["destination_access_mode", "preserve_occupied_access_mode", "preserve_future_access_mode"];
const ruleModeKeys = ["stacking_safety_mode", "stack_capacity_mode", ...accessModeKeys];
// Match the aliases accepted by config/application/config_loader.py.
const accessOptionAliases = new Map([
  ["feasibility.loader_access", "equipment_access"],
  ["feasibility.loader_access_mode", "equipment_access_mode"],
  ["feasibility.loader_destination_access_mode", "destination_access_mode"],
  ["feasibility.preserve_occupied_loader_access_mode", "preserve_occupied_access_mode"],
  ["feasibility.preserve_future_loader_access", "preserve_future_access"],
  ["feasibility.preserve_future_loader_access_mode", "preserve_future_access_mode"],
  ["feasibility.ignore_full_stacks_for_loader_access", "ignore_stacks_without_legal_next_tier"],
  ["heuristic.loader_inaccessible_destination_multiplier", "unreachable_destination_multiplier"],
  ["heuristic.loader_occupied_access_loss_weight", "occupied_access_loss_weight"],
  ["heuristic.loader_future_access_loss_weight", "future_access_loss_weight"]
]);
const stackingScoringOption = {key: "stacking_safety_limit_multiplier", mode: "stacking", defaultValue: "0.25",
  label: "Score at maximum difference",
  description: "The score declines linearly to this multiplier (0–1) at the maximum difference. Enable the bound to reject larger differences."};
const capacityScoringOption = {key: "overcapacity_tier_multiplier", mode: "capacity", defaultValue: "0.01",
  label: "Per extra tier multiplier",
  description: "Apply this multiplier (0–1) once per tier above nominal capacity. One removes the penalty."};
const boundedRuleWeights = [stackingScoringOption, capacityScoringOption];
const fallbackScoreKeys = ["equipment_outside_block_fallback_score"];
const accessScoringOptions = [
  {key: "unreachable_destination_multiplier", mode: "destination", defaultValue: "0.25",
    label: "Unreachable destination multiplier",
    description: "Multiply the placement score by this value (0–1) when the equipment cannot reach the destination."},
  {key: "occupied_access_loss_weight", mode: "occupied", defaultValue: "1.0",
    label: "Occupied access loss weight",
    description: "Higher values penalize cutting off occupied stacks more. Zero removes this score penalty."},
  {key: "future_access_loss_weight", mode: "future", defaultValue: "1.0",
    label: "Future access loss weight",
    description: "Higher values penalize cutting off future receiving options more. Zero removes this score penalty."}
];
const stackingNeighborDefaults = {up: true, down: true, left: false, right: false};
const stackingNeighborPaths = Object.keys(stackingNeighborDefaults).map(direction => "feasibility.stacking_safety_neighbor_" + direction);
const clusterTerms = ["reward", "penalty"];
const clusterSearch = clusterTerms.flatMap(term => ["row", "slot"].map(axis => ({
  term, axis,
  toggle: `heuristic.enable_size_cluster_${term}_${axis}`,
  half: `heuristic.hl_size_cluster_${term}_${axis}_distance`,
  bias: `heuristic.size_cluster_${term}_${axis}_bias`,
  prior: `heuristic.size_cluster_${term}_${axis}_prior`,
  distance: "heuristic.size_cluster_" + term + "_" + axis + "_distance",
  cutoff: "heuristic.enable_size_cluster_" + term + "_" + axis + "_cutoff",
})));
function clusterSearchPaths(term) {
  return clusterSearch.filter(setting => setting.term === term)
    .flatMap(({toggle, cutoff, distance, half, bias, prior}) => [toggle, cutoff, distance, half, bias, prior]);
}
const clusterSizeMultipliers = Object.entries(clusterSizeMultiplierDefaults).map(([size, defaultValue]) =>
  ({size, defaultValue, path: `heuristic.size_cluster_${size}ft_multiplier`}));
const weightScoreSettings = [
  {path: weightScoringPath, boolean: true, defaultValue: "true"},
  {path: "heuristic.w_delta_container_mass", defaultValue: "10.0"},
  {path: "heuristic.hl_delta_container_mass", defaultValue: "5000.0"},
  {path: "heuristic.no_delta_container_mass_value", defaultValue: "0.1"},
  {path: heavierFallbackPath}
];
const scoreControlPaths = new Set([
  slotAdjacencyHalfPath,
  ...weightScoreSettings.map(setting => setting.path),
  ...clusterSizeMultipliers.map(setting => setting.path),
  ...clusterTerms.flatMap(clusterSearchPaths),
]);
const placementGroups = [
  {title: "Candidate selection", options: {
    [scanOrderPath]: ["Scan order",
      "Break placement ties by visiting all slots in each row, or all rows at each slot."],
    [inboundMaxShiftsPath]: ["Maximum shifts for a blocked arrival (WIP)",
      "If no direct placement qualifies, try moving yard containers to free a legal position. Enter 0 to turn this off."]
  }},
  {title: "Slot adjacency", graph: "adjacency", options: {
    [slotAdjacencyPath]: ["Gaps between stacks",
      "Reduce the score or reject a new stack with a gap to the nearest occupied stack in the same slot or closed Above or Below border. An empty slot with both row borders open can start anywhere. For 40 ft containers, use the larger gap across the two slots."],
    [slotAdjacencyHalfPath]: ["Half-influence (rows)",
      "How many intervening rows halve the score. Enter a positive value. Stacking on or beside an occupied stack, or beside a closed Above or Below border, keeps the full score."]
  }},
  {title: "Stack capacity", graph: "capacity", advanced: true, options: {
    "feasibility.stack_capacity_mode": ["Placements above the stack height limit",
      "Off allows placements above the limit without a capacity penalty. Reduce score allows them with a penalty per extra tier. Reject prevents placements above the limit."],
    "heuristic.overcapacity_tier_multiplier": [capacityScoringOption.label, capacityScoringOption.description]
  }},
  {title: "Stacking safety", graph: "pyramid", neighborSwitches: true,
    basicOptions: ["feasibility.stacking_safety_mode", "feasibility.stacking_safety_maxima"],
    description: "The tier gap is the number of tiers the stack would stand above its tallest considered neighbor after placement. If there’s no neighbor support, measure from ground level.",
    options: {
    "feasibility.stacking_safety_mode": ["Reject placements above the tier gap limit",
      "Reject a placement if its tier gap exceeds the configured limit. A gap equal to the limit is allowed."],
    "feasibility.stacking_safety_maxima": ["Maximum tier difference",
      "Set the tier gap limit, measured above the tallest considered neighbor or from ground level when there is no support. Minimum 1."],
    "pyramid.reduce_score": ["Reduce score as the tier gap grows",
      "Keep the full score through the penalty start. As the gap grows, reduce the score until it reaches the configured multiplier at the tier gap limit."],
    "feasibility.stacking_safety_penalty_start": ["Start reducing score",
      "Full score up to this tier difference after placement. Enter a whole number from 0 to one below the maximum difference."],
    ...Object.fromEntries(Object.keys(stackingNeighborDefaults).map(direction =>
      ["feasibility.stacking_safety_neighbor_" + direction, [direction[0].toUpperCase() + direction.slice(1),
        "Consider the " + direction + " side of the stack footprint for pyramid support."]])),
    "heuristic.stacking_safety_limit_multiplier": [stackingScoringOption.label, stackingScoringOption.description]
  }},
  {title: "Equipment access", description:
    "Check whether equipment can reach the proposed placement and whether placing the container would cut off access to occupied stacks or future receiving locations. " +
    "Loaders and reach stackers (RS) use open borders and reachable working space. " +
    "When the block’s RTG serves the placement, the ground-access checks are skipped. " +
    "Off skips the rule. Reduce score lowers the placement score when the rule is not met. Reject prevents placements that fail the rule.",
  diagram: equipmentReachDiagram,
  optionRows: [
    {graph: "destination", advanced: true,
      paths: ["feasibility.destination_access_mode", "heuristic.unreachable_destination_multiplier"]},
    {graph: "occupied",
      paths: ["feasibility.preserve_occupied_access_mode", "heuristic.occupied_access_loss_weight",
        "feasibility.ignore_stacks_without_legal_next_tier"]},
    {graph: "future", advanced: true,
      paths: ["feasibility.preserve_future_access_mode", "heuristic.future_access_loss_weight"]}
  ],
  options: {
    [reachStackerSideAccessPath]: ["Allow reach stackers to access 20 ft containers from the side",
      "Allow left and right approaches when reachable working space is available. Turn off to require an approach from above or below."],
    [reachStackerHeightSettings.intervening.path]: ["Maximum intervening height (x)", "Whole number from 0 to y - 1. Zero disables reaching over stacks."],
    [reachStackerHeightSettings.target.path]: ["Maximum target tier (y)", "Highest target tier, counted from ground tier 1. Must be greater than x."],
    [reachStackerHeightSettings.offset.path]: ["Placement offset (z)", "Whole number from -x to 0. A value of -1 permits placement at the intervening stack's top tier. Pickup must remain above it."],
    "feasibility.destination_access_mode": ["Unreachable destinations",
      "Check whether equipment can reach the destination before placement."],
    "feasibility.preserve_occupied_access_mode": ["Loss of access to occupied stacks",
      "Check whether the placement would cut off pickup access or access to the next tier of an occupied stack."],
    "feasibility.preserve_future_access_mode": ["Loss of access to future receiving locations",
      "Check whether the placement would cut off access to locations that can receive another container."],
    "feasibility.ignore_stacks_without_legal_next_tier": ["Ignore Pickup Accessibility",
      "Protect access to the next legal placement on other occupied stacks. Turn off to protect pickup access."],
    ...Object.fromEntries(accessScoringOptions.map(({key, label, description}) =>
      ["heuristic." + key, [label, description]]))
  }},
  {title: "Container Weight", sideBySide: true, options: {
    [heavyContainerModePath]: ["Heavy containers start new stack",
      "Off skips the rule. Reduce score penalizes placements above ground. Reject allows heavy containers only on the ground tier."],
    "feasibility.heavy_container_20ft_threshold": ["Heavy weight threshold for 20 ft containers",
      "At or above this weight, a 20 ft container is heavy. Uses the CSV weight units."],
    "feasibility.heavy_container_40ft_threshold": ["Heavy weight threshold for 40 ft containers",
      "At or above this weight, a 40 ft container is heavy. Uses the CSV weight units."],
    [heavyContainerPenaltyPath]: [heavyContainerScoringOption.label, heavyContainerScoringOption.description]
  }, subsection: {title: "Container weight difference", graph: "weight", toggle: weightScoringPath, options: {
    [rejectHeavierPath]: ["Enforce supporting weight limit",
      "Compare with the container directly below. Skip this check on the ground or when either weight is unknown."],
    [supportWeightPercentPath]: ["Supporting weight limit (%)",
      "Incoming weight must be at or below this percentage. At 110%, a 20,000 kg support allows up to 22,000 kg."],
    [weightScoringPath]: ["Score container weight difference",
      "Rank eligible placements by weight difference. Smaller differences score higher for incoming containers at or below the supporting weight."],
    "heuristic.w_delta_container_mass": ["Maximum weight score",
      "Score for placing a container on one of the same weight."],
    "heuristic.hl_delta_container_mass": ["Weight difference for half score",
      "The score halves when the supporting container is heavier by this amount. Uses the CSV weight units."],
    "heuristic.no_delta_container_mass_value": ["Unknown weight score",
      "Use this score on the ground or when either weight is unknown."],
    [heavierFallbackPath]: ["Heavier incoming container score",
      "Applies only when scoring is on and heavier containers are allowed."]
  }}},
  {title: "Equipment distance", graph: "equipment", advanced: true, sideBySide: true, toggle: "heuristic.enable_equipment_distance", options: {
    "heuristic.enable_equipment_distance": ["Score equipment distance",
      "Use the distance from the serving equipment to rank placements."],
    "heuristic.w_equipment_distance": ["Maximum distance score",
      "Score when the equipment is already at the placement location."],
    "heuristic.hl_equipment_distance": ["Distance for half score",
      "The distance score halves at this distance, measured in yard grid units."],
    "heuristic.equipment_outside_block_fallback_score": ["Equipment outside block score",
      "Use this score when the serving equipment is outside the block."]
  }},
  {title: "Container size clustering", graph: "cluster",
  description: "Set the strength for each incoming size. Use 0 to turn clustering off, 1 for standard strength, or positive values below or above 1 for weaker or stronger clustering.",
  formulaText: "Clustering multiplier = (same-size reward × different-size penalty) raised to the size multiplier",
  sections: [
    {title: "Same-size reward", style: "reward",
      description: "Diagonal neighbors earn a reward when both reward directions are enabled. Matching support is shared equally between rows and slots.",
      paths: clusterSearchPaths("reward")},
    {title: "Different-size penalty", style: "penalty",
      description: "Diagonal neighbors incur a penalty when both penalty directions are enabled. A stack spanning two slots counts once.",
      paths: clusterSearchPaths("penalty")}
  ], options: {
    ...Object.fromEntries(clusterSizeMultipliers.map(({size, path}) => [path, [`${size} ft multiplier`]])),
    ...Object.fromEntries(clusterSearch.flatMap(({term, axis, toggle, cutoff, distance, half, bias, prior}) => {
      const name = axis === "row" ? "Row" : "Slot";
      return [
        [toggle, [`Enable ${axis} ${term}`]],
        [cutoff, ["Limit " + axis + "s", "Off allows all " + axis + "s in this block."]],
        [distance, [name + " distance", axis === "row" ? "Zero means the same row." : "Zero requires overlapping slots."]],
        [half, [name + " half-influence"]],
        [bias, [name + " strength"]],
        [prior, [name + " smoothing"]],
      ];
    })),
  }}
];
const placementOptions = Object.assign({}, ...placementGroups.map(group => ({...group.options, ...group.subsection?.options})));
const standalone = globalThis.stackingStandalone === true;
const canReadProjectTomls = typeof globalThis.readStackingTomls === "function";
const bundledTomls = typeof TOML_DEFAULTS === "undefined" ? {} : TOML_DEFAULTS;
let projectTomls = {...bundledTomls};
const browserDefaults = {};
let projectTomlsLive = false;
const tomlKey = /(?:[A-Za-z0-9_-]+|"(?:\\.|[^"\\])*"|'[^']*')/.source;
const tomlPath = tomlKey + "(?:[ \\t]*\\.[ \\t]*" + tomlKey + ")*";
const tomlAssignment = new RegExp("^([ \\t]*(" + tomlPath + ")[ \\t]*=[ \\t]*)");
const tomlTable = new RegExp("^\\[\\[?[ \\t]*(" + tomlPath + ")[ \\t]*\\]\\]?[ \\t]*(?:#.*)?$");
const tomlPathParts = new RegExp(tomlKey, "g");
let files = {existing_containers: {name: "existing_containers.csv", empty: true}};
let busy = false;
const previewButton = $("generate-preview");
let previewEdited = false;

async function editPreview(request) {
  const result = await request;
  previewEdited = true;
  return result;
}

async function savePreviewBlockSettings(settings) {
  const input = files.block_settings;
  const useUpload = !$("source-folder").checked || input?.empty === true || input?.saved === true;
  const saved = await globalThis.saveStackingBlockSettings({...settings, ...(useUpload ? {
    input_csv: input?.empty ? "" : input?.content ?? "",
    mapping_toml: editedToml(tomlDocuments.mapping)
  } : {})});
  if (useUpload && typeof saved?.input_csv === "string") {
    files.block_settings = {name: input?.name ?? "block_settings.csv", content: saved.input_csv,
      saved: $("source-folder").checked};
    showDatasets();
  }
  return saved;
}

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function message(text = "", error = false) {
  $("message").textContent = text;
  $("message").className = error ? "error" : "";
}

function changed() {
  previewButton.textContent = "Generate preview";
  $("preview-request-status").textContent = "";
  $("save-yard").hidden = true;
  previewStatus("");
  $("results").replaceChildren(el("div", "Inputs changed. Generate a new preview to review them.", "empty"));
}

async function action(task, report = message, {keepEnabled} = {}) {
  if (busy) return;
  busy = true;
  const focused = document.activeElement;
  const controls = document.querySelectorAll("button:enabled:not(.simulation-more),input:enabled,textarea:enabled,select:enabled");
  controls.forEach(node => {
    if (node !== keepEnabled) node.disabled = true;
  });
  try {
    await task();
  } catch (error) {
    report(error.message, true);
  } finally {
    busy = false;
    controls.forEach(node => node.disabled = node.dataset.accessLocked === "true");
    const {ruleControls, placementRows} = tomlDocuments.config;
    updateRuleControls(ruleControls, placementRows);
    updatePlacementDependencies(placementRows);
    Object.keys(tomlEditors).forEach(updateTomlSave);
    if (document.activeElement === document.body && focused?.isConnected && focused.matches(":enabled")) {
      focused.focus({preventScroll: true});
    }
  }
}

async function readText(file) {
  return new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
}

function onFile(input, handler, report) {
  input.addEventListener("change", () => action(async () => {
    const file = input.files[0];
    if (!file) return;
    input.value = "";
    await handler(file);
  }, report));
}

function tomlValueEnd(source, start, stopAtComma = false) {
  // Find the next comment or newline outside strings, arrays, and inline tables.
  let quote = "";
  let depth = 0;
  for (let index = start; index < source.length; index++) {
    const character = source[index];
    if (quote) {
      if (character === "\\" && quote.startsWith('"')) {
        index++;
      } else if (source.startsWith(quote, index)) {
        index += quote.length - 1;
        if (quote.length === 3) {
          // Multiline strings can end in one or two literal quote characters.
          for (let extra = 0; extra < 2 && source[index + 1] === quote[0]; extra++) index++;
        }
        quote = "";
      }
    } else if (character === '"' || character === "'") {
      const triple = character.repeat(3);
      quote = source.startsWith(triple, index) ? triple : character;
      index += quote.length - 1;
    } else if (character === "[" || character === "{") {
      depth++;
    } else if (character === "]" || character === "}") {
      depth = Math.max(0, depth - 1);
    } else if (character === "#") {
      if (!depth) return index;
      const newline = source.indexOf("\n", index);
      if (newline === -1) return source.length;
      index = newline;
    } else if (!depth && (character === "\n" || (stopAtComma && character === ","))) {
      return index;
    }
  }
  return source.length;
}

function tomlParts(path) {
  return (path.match(tomlPathParts) ?? []).map(part => part.replace(/^["']|["']$/g, ""));
}

function omittedTomlPath(kind, [root, key]) {
  return root === "sql" || (kind === "input" && (
    (root === "input" && key === "sources") ||
    (root === "csv" && key === "mapping_file") ||
    root === "output"
  ));
}

function addPlacementOption(rows, path, row, control) {
  const [label, description] = placementOptions[path];
  const options = rows.get(path) ?? [];
  row.firstElementChild.textContent = label;
  const option = el("div", undefined, "placement-option");
  option.append(row);
  if (description) {
    const help = el("p", description, "placement-help");
    help.id = "placement-" + path.replace(".", "-") + "-" + options.length;
    control.setAttribute("aria-describedby", help.id);
    option.append(help);
  }
  options.push(option);
  rows.set(path, options);
  return option;
}

function updateAdvancedSettings() {
  const visible = $("advanced-settings").checked;
  for (const item of $("config-toml").querySelectorAll(".placement-advanced")) item.hidden = !visible;
}

function showPlacementGroups(editor, rows, graphs) {
  const groups = el("div", undefined, "placement-groups");
  const weightAndDistance = el("div", undefined, "placement-weight-distance");
  for (const {title, description, formulaText, options, optionRows, sideBySide, toggle, graph,
    sections, subsection, neighborSwitches, diagram, advanced, basicOptions} of placementGroups) {
    const sectionPaths = new Set(sections?.flatMap(section => section.paths));
    if (neighborSwitches) for (const path of stackingNeighborPaths) sectionPaths.add(path);
    const group = el("fieldset", undefined, "placement-group");
    if (advanced) group.classList.add("placement-advanced");
    group.append(el("legend", title));
    if (description) {
      const help = el("p", description, "placement-help");
      if (basicOptions) help.classList.add("placement-advanced");
      group.append(help);
    }
    if (formulaText) group.append(el("p", formulaText, "cluster-formula"));
    if (diagram) group.append(diagram(rows));
    if (optionRows) {
      for (const {paths, graph: rowGraph, advanced} of optionRows) {
        const list = el("div", undefined, "placement-options placement-related-options");
        if (advanced) list.classList.add("placement-advanced");
        list.append(...paths.flatMap(path => rows.get(path) ?? []), graphs[rowGraph].element);
        group.append(list);
      }
    } else {
      const list = el("div", undefined, "placement-options");
      for (const path of Object.keys(options)) {
        if (sectionPaths.has(path)) continue;
        for (const option of rows.get(path) ?? []) {
          if (basicOptions && !basicOptions.includes(path)) option.classList.add("placement-advanced");
          if (sideBySide && path === toggle) option.classList.add("placement-option-wide");
          list.append(option);
        }
      }
      if (neighborSwitches) {
        const neighbors = pyramidNeighborSwitches(rows);
        if (basicOptions) neighbors.classList.add("placement-advanced");
        list.append(neighbors);
      }
      group.append(list);
    }
    if (subsection) {
      const term = el("fieldset", undefined, "placement-subsection");
      const list = el("div", undefined, "placement-options");
      for (const path of Object.keys(subsection.options)) {
        for (const option of rows.get(path) ?? []) {
          if (path === subsection.toggle || path === rejectHeavierPath) option.classList.add("placement-option-wide");
          list.append(option);
        }
      }
      term.append(el("legend", subsection.title), list, graphs[subsection.graph].element);
      group.append(term);
    }
    if (sections) {
      const terms = el("div", undefined, "cluster-terms");
      for (const section of sections) {
        const term = el("section", undefined, "cluster-term " + section.style);
        const heading = el("h4", section.title);
        heading.id = "cluster-" + section.style + "-heading";
        term.setAttribute("aria-labelledby", heading.id);
        const controls = el("div", undefined, "placement-options");
        const axes = el("div", undefined, "cluster-search-settings");
        for (const {term, toggle, cutoff, distance, half, bias, prior} of clusterSearch) {
          if (term !== section.style) continue;
          const column = el("div", undefined, "cluster-axis");
          for (const path of [toggle, cutoff, distance, half, bias, prior]) column.append(...rows.get(path));
          axes.append(column);
        }
        controls.append(axes);
        const reward = section.style === "reward";
        const formula = el("p", (reward ? "Reward" : "Penalty") + " = 2", "cluster-formula");
        const exponent = "bᵣR / (R + S + pᵣ) + bₛS / (R + S + pₛ)";
        formula.append(el("sup", reward ? exponent : "−(" + exponent + ")"));
        term.append(heading, el("p", section.description, "placement-help"), controls, formula);
        terms.append(term);
      }
      const help = el("p", "Turning off a direction disables its score and limit but keeps its settings. " +
        "Half-influence is the center distance that halves a stack's contribution. " +
        "Strength (b) sets the effect, with zero turning that direction off. Higher smoothing (p) slows the buildup. " +
        "Row (R) and slot (S) totals share each diagonal stack in proportion to its gaps.",
        "placement-help");
      group.append(help, terms);
    }
    if (graph) {
      const chart = graphs[graph].element;
      if (basicOptions) chart.classList.add("placement-advanced");
      group.append(chart);
    }
    if (sideBySide) {
      if (!weightAndDistance.parentNode) groups.append(weightAndDistance);
      weightAndDistance.append(group);
    } else {
      groups.append(group);
    }
  }
  editor.replaceChildren(groups);
  updateAdvancedSettings();
}

function equipmentReachDiagram(rows) {
  const [option] = rows.get(reachStackerSideAccessPath);
  const input = option.querySelector("input");
  const diagram = $("equipment-reach-diagram").content.cloneNode(true);
  const reachStacker = diagram.querySelector("[data-reach-stacker-20ft]");
  const sideApproaches = reachStacker.querySelectorAll("[data-side-approach]");
  function update() {
    for (const approach of sideApproaches) {
      approach.setAttribute("display", input.checked ? "inline" : "none");
    }
    reachStacker.setAttribute("aria-label", "A reach stacker can approach a 20 ft container " +
      (input.checked ? "from the adjacent row above or below, or the adjacent slot on the left or right."
        : "from the adjacent row above or below.") +
      " The examples show all sides open, just the left and right slots open, and all sides blocked.");
  }
  input.addEventListener("input", update);
  update();
  diagram.querySelector(".reach-stacker-side-setting").append(option);
  const heightInputs = Object.values(reachStackerHeightSettings).map(({path}) => {
    const [option] = rows.get(path);
    diagram.querySelector(".reach-height-settings").append(option);
    return option.querySelector("input");
  });
  const placement = diagram.querySelector('[data-reach-height="placement"]');
  const pickup = diagram.querySelector('[data-reach-height="pickup"]');
  const abbreviated = diagram.querySelector("[data-reach-height-abbreviated]");
  pickup.append(placement.querySelector("[data-reach-height-drawing]").cloneNode(true));
  function updateHeight() {
    syncReachHeightRanges(heightInputs);
    const [x, y, z] = heightInputs.map(input => BigInt(input.dataset.currentValue));
    abbreviated.hidden = x <= 10n && y <= 10n && z >= -10n;
    drawReachHeight(placement, {x, y, z});
    drawReachHeight(pickup, {x, y, z: 0n});
  }
  for (const input of heightInputs) input.addEventListener("input", updateHeight);
  updateHeight();
  return diagram;
}

function syncReachHeightRanges([intervening, target, offset]) {
  const y = BigInt(target.dataset.currentValue);
  const x = BigInt(intervening.dataset.currentValue) < y ? BigInt(intervening.dataset.currentValue) : y - 1n;
  intervening.max = String(y - 1n);
  target.min = String(x + 1n);
  offset.min = String(-x);
  if (BigInt(intervening.dataset.currentValue) !== x) intervening.commitIntegerValue(x);
  if (BigInt(offset.dataset.currentValue) < -x) offset.commitIntegerValue(-x);
  for (const input of [intervening, target, offset]) input.validateInteger();
}

function drawReachHeight(svg, {x, y, z}) {
  const ground = 121;
  const drawnX = Number(x > 10n ? 10n : x);
  const drawnY = Number(y > 10n ? 10n : y);
  const tierHeight = Math.min(18, 90 / Math.max(1, drawnX, drawnY));
  const targetRoof = ground - drawnY * tierHeight;
  const interveningRoof = ground - drawnX * tierHeight;
  const lowestSupport = x + z > 0n ? x + z : 0n;
  const offsetFloor = ground - Number(lowestSupport > 10n ? 10n : lowestSupport) * tierHeight;
  const pickingUp = svg.dataset.reachHeight === "pickup";
  const minimumTier = lowestSupport + 1n;
  const hasAccess = x > 0n && minimumTier <= y;
  const edgeFraction = (190 - 85) / (251 - 85);
  const tip = Math.min(18, (interveningRoof - 4 - 84 * edgeFraction) / (1 - edgeFraction));
  const viewTop = Math.min(0, Math.floor(tip) - 8);
  svg.setAttribute("viewBox", "0 " + viewTop + " 308 " + (170 - viewTop));
  svg.querySelector("title").textContent = (pickingUp ? "Pickup" : "Placement") +
    " over an intervening stack of " + x + " tiers. " +
    (hasAccess ? "Accessible target tiers " + minimumTier + " through " + y + "." : "No target tiers accessible.") +
    " Shaded tiers are accessible. Target limit y = " + y + "; offset z = " + z + ".";
  for (const [stack, left, count] of [["target", 54, drawnY], ["intervening", 128, drawnX]]) {
    const tiers = [];
    for (let tier = 1; tier <= count; tier++) {
      const container = document.createElementNS(svg.namespaceURI, "use");
      container.setAttribute("href", "#reach-height-tier");
      container.classList.add("reach-height-tier");
      if (stack === "target" && hasAccess && BigInt(tier) >= minimumTier) container.classList.add("reach-height-target");
      container.setAttribute("transform", "translate(" + left + " " + (ground - tier * tierHeight) + ") scale(1 " + (tierHeight / 15) + ")");
      tiers.push(container);
    }
    svg.querySelector('[data-reach-stack="' + stack + '"]').replaceChildren(...tiers);
  }
  svg.querySelector(".reach-height-boom").setAttribute("d", "M251 84 85 " + tip);
  svg.querySelector(".reach-arrow").setAttribute("d", "M85 " + tip + "v8m-12 0h24");
  svg.querySelector(".reach-height-motion").setAttribute("d", "");
  for (const [dimension, left, roof] of [["target", 38, targetRoof], ["intervening", 202, interveningRoof]]) {
    svg.querySelector('[data-reach-dimension="' + dimension + '"]').setAttribute("d",
      "M" + left + " " + roof + "h8m-4 0V121m-4 0h8");
  }
  svg.querySelector('[data-reach-dimension="offset"]').setAttribute("d",
    "M119 " + interveningRoof + "h7m-3.5 0V" + offsetFloor + "m-3.5 0h7");
  svg.querySelector('[data-reach-limit="target"]').textContent = "y = " + y;
  svg.querySelector('[data-reach-limit="target"]').setAttribute("y", (targetRoof + ground) / 2 + 4);
  svg.querySelector('[data-reach-limit="intervening"]').textContent = "x = " + x;
  svg.querySelector('[data-reach-limit="intervening"]').setAttribute("y", 128);
  svg.querySelector('[data-reach-limit="offset"]').textContent = "z = " + z;
}

function updateEquipmentReachOutcomes(outcome) {
  const [sideAccess] = tomlDocuments.config.placementRows.get(reachStackerSideAccessPath);
  const sideAccessEnabled = sideAccess.querySelector("input").checked;
  const exact = outcome ? outcome.multiplier + "×" : "—";
  const rejected = outcome?.rejected ?? false;
  const value = rejected ? "" : exact.length > 7 ? outcome.formatted : exact;
  const blockedDescription = !outcome ? "has an unavailable multiplier." :
    rejected ? "is rejected." : "uses a " + exact + " multiplier.";
  for (const svg of $("equipment-reach-title").parentElement.querySelectorAll("svg[aria-describedby]")) {
    const reachableName = svg.hasAttribute("data-reach-stacker-20ft") ? "The destination with all sides open" : "The left destination";
    const descriptions = [reachableName + " uses a 1× multiplier."];
    for (const footprint of svg.querySelectorAll("[data-destination-access]")) {
      const reachableFromSide = sideAccessEnabled && footprint.dataset.destinationAccess === "sides";
      const footprintValue = reachableFromSide ? "1×" : value;
      footprint.classList.toggle("is-rejected", rejected && !reachableFromSide);
      const label = footprint.querySelector("text");
      label.textContent = footprintValue;
      if (footprintValue.length > 5 && label.hasAttribute("data-compact-label")) label.setAttribute("textLength", "28");
      else label.removeAttribute("textLength");
      const name = footprint.dataset.destinationName ?? "The right destination";
      const status = reachableFromSide ? "is reachable from either side and uses a 1× multiplier." : blockedDescription;
      descriptions.push(name + " " + status);
    }
    svg.querySelector("desc").textContent = outcome?.current === "off" ?
      "All destinations use a 1× multiplier." : descriptions.join(" ");
  }
}

function pyramidNeighborSwitches(rows) {
  const panel = el("div", undefined, "pyramid-neighbor-editor");
  const title = el("h4", "Considered neighbors");
  title.id = "pyramid-neighbor-label";
  const diagram = el("div", undefined, "pyramid-neighbor-grid");
  diagram.setAttribute("role", "group");
  diagram.setAttribute("aria-labelledby", title.id);
  const stack = el("div", "Stack", "pyramid-neighbor-stack");
  stack.setAttribute("aria-hidden", "true");
  diagram.append(stack);
  for (const direction of Object.keys(stackingNeighborDefaults)) {
    for (const option of rows.get("feasibility.stacking_safety_neighbor_" + direction) ?? []) {
      option.classList.add("pyramid-neighbor", "pyramid-neighbor-" + direction);
      option.querySelector("input").setAttribute("aria-label", "Consider " + direction + " neighbor");
      diagram.append(option);
    }
  }
  panel.append(title, el("p", "Any enabled side can provide support. With all sides off, measure height above the ground.", "placement-help"), diagram);
  return panel;
}

function readInlinePlacementOptions(options, section, literal, offset, onValue) {
  if (!literal.startsWith("{") || !literal.endsWith("}")) return;
  const body = literal.slice(1, -1);
  for (let cursor = 0; cursor < body.length;) {
    const match = tomlAssignment.exec(body.slice(cursor));
    if (!match) break;
    const start = cursor + match[1].length;
    const end = tomlValueEnd(body, start, true);
    const sourceKey = tomlParts(match[2]).join(".");
    const key = accessOptionAliases.get(section + "." + sourceKey) ?? sourceKey;
    const path = section + "." + key;
    const value = body.slice(start, end).trimEnd();
    options.set(path, value);
    onValue(path, {start: offset + 1 + start, end: offset + 1 + start + value.length, value}, match[1]);
    cursor = end + 1;
  }
}

function placementGraphValue(rows, inline, path) {
  const option = rows.get(path)?.[0];
  if (!option) return inline.get(path);
  if (path === "feasibility.stacking_safety_mode" && tomlDocuments.config.ruleControls.stacking_safety_mode?.switches) {
    return JSON.stringify(tomlDocuments.config.ruleControls.stacking_safety_mode.mode);
  }
  const selectedMode = option.querySelector("input[type=radio]:checked");
  if (selectedMode) return JSON.stringify(selectedMode.value);
  const number = option.querySelector("input[type=number]");
  if (number?.dataset.currentValue !== undefined) return number.dataset.currentValue;
  if (number) return number.getAttribute("aria-invalid") === "true" ? "" : number.value;
  const input = option.querySelector("input, textarea");
  return input ? tomlFieldValue(input) : undefined;
}

function setPlacementInactive(option, inactive) {
  option.classList.toggle("is-inactive", inactive);
  for (const input of option.querySelectorAll("input, textarea")) input.disabled = busy || inactive;
}

function addCandidateChoice(rows, path, value, choices) {
  const input = el("textarea");
  input.value = value;
  const initial = value.match(/^("{1,3}|'{1,3})([a-z_]+)\1$/)?.[2];
  const key = path.split(".")[1];
  const row = el("div", undefined, "toml-setting");
  const label = el("span");
  label.id = key.replaceAll("_", "-") + "-label";
  const group = el("div", undefined, "toml-segments");
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-labelledby", label.id);
  if (!choices.some(([mode]) => mode === initial)) group.setAttribute("aria-invalid", "true");
  for (const [mode, title] of choices) {
    const choice = el("input");
    choice.type = "radio";
    choice.name = key;
    choice.value = mode;
    choice.checked = mode === initial;
    choice.addEventListener("change", () => {
      input.value = mode === initial ? value : JSON.stringify(mode);
      group.removeAttribute("aria-invalid");
      updatePlacementDependencies(rows);
      updateTomlSave("config");
      changed();
    });
    const option = el("label");
    option.append(choice, el("span", title));
    group.append(option);
  }
  row.append(label, group);
  addPlacementOption(rows, path, row, group).classList.add("placement-option-wide");
  return input;
}

function addChoiceSetting(rows, fields, path, choices, defaultValue, source, {start, prefix, suffix, qualified}) {
  const input = addCandidateChoice(rows, path, source?.value ?? defaultValue, choices);
  if (source) {
    fields.push({...source, input});
  } else {
    const key = qualified ? path : path.split(".")[1];
    fields.push({start, end: start, input, joinInline: suffix === "",
      format: value => value === defaultValue ? "" : prefix + key + " = " + value + suffix});
  }
}

function adjacencySource(path, range, prefix) {
  if (path !== legacyAdjacencyPath) return range;
  // Preserve a saved boolean until the user chooses a different mode.
  prefix = prefix.trimStart();
  const legacy = range.value;
  const initial = legacy === "true" ? '"feasibility"' : legacy === "false" ? '"off"' : legacy;
  const updated = prefix.replace("require_slot_adjacency", "slot_adjacency_mode");
  return {...range, start: range.start - prefix.length, value: initial,
    format: value => value === initial ? prefix + legacy : updated + value};
}

function stackingStartLabel(preference) {
  if (preference.axis === "off") return "Off";
  return (preference.axis === "row" ? "Row " : "Slot ") + preference.position;
}

function updatePlacementDependencies(rows) {
  const inline = tomlDocuments.config.inlinePlacement;
  const isOff = (path, fallback) => (placementGraphValue(rows, inline, path) ?? fallback) === "false";
  const enforceWeightLimit = !isOff(rejectHeavierPath);
  const allowsHeavier = !enforceWeightLimit || Number(placementGraphValue(rows, inline, supportWeightPercentPath)) > 100;
  for (const option of rows.get(supportWeightPercentPath) ?? []) setPlacementInactive(option, !enforceWeightLimit);
  for (const group of placementGroups) {
    const {toggle, options} = group.subsection ?? group;
    if (!toggle) continue;
    const inactive = isOff(toggle);
    for (const path of Object.keys(options)) {
      if (path === toggle || path === rejectHeavierPath || path === supportWeightPercentPath) continue;
      const disabled = inactive || (path === heavierFallbackPath && !allowsHeavier);
      for (const option of rows.get(path) ?? []) setPlacementInactive(option, disabled);
    }
  }
  for (const {toggle, cutoff, distance, half, bias, prior} of clusterSearch) {
    const inactive = isOff(toggle);
    for (const path of [cutoff, distance, half, bias, prior]) {
      const disabled = inactive || (path === distance && isOff(cutoff));
      for (const option of rows.get(path) ?? []) setPlacementInactive(option, disabled);
    }
  }
  const adjacencyMode = placementGraphValue(rows, inline, slotAdjacencyPath);
  for (const option of rows.get(slotAdjacencyHalfPath) ?? []) {
    setPlacementInactive(option, adjacencyMode !== '"heuristic"');
  }
  const heavyMode = placementGraphValue(rows, inline, heavyContainerModePath);
  for (const path of Object.keys(heavyContainerThresholds)) {
    for (const option of rows.get(path) ?? []) setPlacementInactive(option, heavyMode === '"off"');
  }
  for (const option of rows.get(heavyContainerPenaltyPath) ?? []) {
    setPlacementInactive(option, heavyMode !== '"heuristic"');
  }
}

function ruleModeSwitch(controls, rows, key, prefix, value, fallback = "feasibility") {
  const legacy = !key.endsWith("_mode");
  const modeKey = legacy ? key + "_mode" : key;
  if (key.startsWith("preserve_future_")) fallback = null;
  const original = value === null ? "" : prefix + value;
  const initial = value === null || (legacy && value === "true") ? fallback :
    legacy ? "off" : value.match(/^["']{1,3}(off|heuristic|feasibility|combined)["']{1,3}$/)?.[1];
  if (initial === undefined || (legacy && value !== "true" && value !== "false")) return null;
  if (initial === "combined" && modeKey !== "stacking_safety_mode") return null;

  const modePrefix = legacy ? prefix.replace(/(["']?)([ \t]*=[ \t]*)$/, "_mode$1$2") : prefix;
  const input = el("input");
  input.type = "hidden";
  input.value = original;
  const control = {input, mode: initial, choices: []};
  control.select = (mode, explicit = false) => {
    control.mode = mode;
    input.value = mode === initial && !explicit ? original :
      modePrefix + JSON.stringify(mode) + (value === null ? "\n" : "");
  };
  if (modeKey === "stacking_safety_mode") {
    control.switches = {};
    for (const [feature, path] of [["bound", "feasibility.stacking_safety_mode"], ["decay", "pyramid.reduce_score"]]) {
      const choice = el("input");
      choice.type = "checkbox";
      choice.setAttribute("role", "switch");
      const row = el("label", undefined, "toml-setting");
      const toggle = el("span", undefined, "toml-switch");
      const track = el("span", undefined, "toml-switch-track");
      track.setAttribute("aria-hidden", "true");
      toggle.append(choice, track);
      row.append(el("span"), toggle);
      addPlacementOption(rows, path, row, choice);
      control.switches[feature] = choice;
      choice.addEventListener("change", () => {
        const {decay, bound} = control.switches;
        control.select(decay.checked ? (bound.checked ? "combined" : "heuristic") : (bound.checked ? "feasibility" : "off"));
        updateRuleControls(controls, rows);
        updateTomlSave("config");
        changed();
      });
    }
  } else {
    const row = el("div", undefined, "toml-setting");
    const label = el("span");
    label.id = modeKey + "-label";
    const group = el("div", undefined, "toml-segments");
    group.setAttribute("role", "radiogroup");
    group.setAttribute("aria-labelledby", label.id);
    for (const [mode, title] of ruleModeChoices) {
      const choice = el("input");
      choice.type = "radio";
      choice.name = modeKey;
      choice.value = mode;
      const option = el("label");
      option.append(choice, el("span", title));
      group.append(option);
      control.choices.push(choice);
      choice.addEventListener("change", () => {
        control.select(mode, modeKey === "preserve_occupied_access_mode" && value === null);
        if (modeKey === "preserve_future_access_mode" && !controls.preserve_occupied_access_mode?.input.value) {
          controls.preserve_occupied_access_mode?.select(controls.preserve_occupied_access_mode.mode, true);
        }
        updateRuleControls(controls, rows);
        updateTomlSave("config");
        changed();
      });
    }
    row.append(label, group);
    addPlacementOption(rows, "feasibility." + modeKey, row, group);
  }
  controls[modeKey] = control;
  return control;
}

function updateRuleControls(controls, rows) {
  const stacking = controls.stacking_safety_mode;
  const capacity = controls.stack_capacity_mode;
  const destination = controls.destination_access_mode;
  const occupied = controls.preserve_occupied_access_mode;
  const future = controls.preserve_future_access_mode;
  const occupiedMode = occupied?.mode ?? "feasibility";
  for (const control of [stacking, capacity, destination, occupied, future]) {
    for (const choice of control?.choices ?? []) {
      choice.checked = choice.value === (control.mode ?? occupiedMode);
      choice.disabled = busy;
    }
  }
  for (const [feature, choice] of Object.entries(stacking?.switches ?? {})) {
    choice.checked = feature === "decay" ?
      ["heuristic", "combined"].includes(stacking.mode) : ["feasibility", "combined"].includes(stacking.mode);
    choice.disabled = busy;
  }
  if (controls.ignoreFull) setPlacementInactive(controls.ignoreFull, occupiedMode === "off");
  for (const path of ["feasibility.stacking_safety_maxima", ...stackingNeighborPaths]) {
    for (const option of rows.get(path) ?? []) setPlacementInactive(option, stacking?.mode === "off");
  }
  for (const option of rows.get("feasibility.stacking_safety_penalty_start") ?? []) {
    setPlacementInactive(option, !["heuristic", "combined"].includes(stacking?.mode));
  }
  const effectiveModes = {stacking: stacking?.mode, capacity: capacity?.mode, destination: destination?.mode,
    occupied: occupiedMode, future: future?.mode ?? occupiedMode};
  for (const {key, mode: scoringMode} of [...boundedRuleWeights, ...accessScoringOptions]) {
    for (const option of rows.get("heuristic." + key) ?? []) {
      setPlacementInactive(option, effectiveModes[scoringMode] !== "heuristic" &&
        !(scoringMode === "stacking" && effectiveModes.stacking === "combined"));
    }
  }
}

function addBoundedRuleWeight(rows, fields, start, end, value, {key, defaultValue, label, previousValue}, prefix = "", suffix = "\n") {
  const slider = el("input");
  slider.type = "range";
  slider.min = "0";
  slider.max = "1";
  slider.setAttribute("aria-label", label);
  const number = el("input");
  number.type = "number";
  number.min = slider.min;
  number.max = slider.max;
  number.step = "any";
  number.setAttribute("aria-label", label);

  function syncValue(next) {
    slider.step = Number(next.toFixed(2)) === next ? "0.01" : "any";
    slider.value = String(next);
    number.value = slider.value;
  }

  const literal = value ?? defaultValue;
  const initial = Number(literal.replaceAll("_", ""));
  const numeric = /^[+-]?(?:0|[1-9](?:_?\d)*)(?:\.\d(?:_?\d)*)?(?:e[+-]?\d(?:_?\d)*)?$/i.test(literal);
  const valid = numeric && initial >= 0 && initial <= 1;
  const pyramid = key === "stacking_safety_limit_multiplier";
  const fallback = Number(previousValue ?? defaultValue);
  const repaired = numeric && Number.isFinite(initial) ? Math.max(0, Math.min(1, initial)) :
    Number.isFinite(fallback) ? Math.max(0, Math.min(1, fallback)) : 0.25;
  syncValue(valid ? initial : pyramid ? repaired : Number(defaultValue));

  const control = el("span", undefined, "toml-range");
  control.append(slider, number);
  const row = el("div", undefined, "toml-setting");
  row.append(el("span"), control);
  const option = addPlacementOption(rows, "heuristic." + key, row, slider);
  number.setAttribute("aria-describedby", slider.getAttribute("aria-describedby"));
  const warning = el("p", "The TOML value must be a number from 0 to 1. Use either control to replace it.", "placement-help");
  warning.hidden = valid || pyramid;
  if (!valid && !pyramid) number.setAttribute("aria-invalid", "true");
  option.append(warning);

  let edited = pyramid && !valid;
  function applyValue(next) {
    syncValue(next);
    edited = true;
    warning.hidden = true;
    number.removeAttribute("aria-invalid");
    updateTomlSave("config");
    changed();
  }

  slider.addEventListener("input", () => applyValue(slider.valueAsNumber));
  number.addEventListener("input", () => {
    number.removeAttribute("aria-invalid");
    refreshPlacementVisuals();
  });
  function commitNumber() {
    if (!Number.isFinite(number.valueAsNumber)) {
      number.value = slider.value;
      if (!warning.hidden) number.setAttribute("aria-invalid", "true");
      refreshPlacementVisuals();
      return;
    }
    const capped = Math.max(0, Math.min(1, number.valueAsNumber));
    if (capped !== slider.valueAsNumber || !warning.hidden) applyValue(capped);
    else {
      number.value = slider.value;
      refreshPlacementVisuals();
    }
  }
  number.addEventListener("blur", commitNumber);
  number.addEventListener("keydown", event => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    commitNumber();
  });
  fields.push({start, end, input: slider, joinInline: value === null && suffix === "", format: current => {
    if (!edited) return value ?? "";
    if (value !== null) return current;
    return current === defaultValue ? "" : prefix + current + suffix;
  }});
}

function addContainerWeightSettings(rows, fields, sources, feasibility, heuristic) {
  const modeDefault = '"heuristic"';
  const modeSource = sources.get(heavyContainerModePath);
  const mode = addCandidateChoice(rows, heavyContainerModePath, modeSource?.value ?? modeDefault, ruleModeChoices);
  const {start, prefix, suffix, qualified} = feasibility;
  const addFeasibilityField = (path, input, defaultValue, formatValue = value => value) => {
    const source = sources.get(path);
    const key = qualified ? path : path.split(".")[1];
    if (source) fields.push({...source, input, format: formatValue});
    else fields.push({start, end: start, input, joinInline: suffix === "", format: value => {
      const literal = formatValue(value);
      return literal === defaultValue ? "" : prefix + key + " = " + literal + suffix;
    }});
  };
  addFeasibilityField(heavyContainerModePath, mode, modeDefault);

  for (const [path, defaultValue] of Object.entries({...heavyContainerThresholds, [supportWeightPercentPath]: "100.0"})) {
    const percent = path === supportWeightPercentPath;
    const literal = sources.get(path)?.value ?? defaultValue;
    const parsed = Number(literal.replaceAll("_", ""));
    const input = el("input");
    input.type = "number";
    input.inputMode = "decimal";
    input.min = "0";
    input.step = "any";
    input.required = true;
    input.value = Number.isFinite(parsed) ? String(parsed) : "";
    const row = el("label", undefined, "toml-setting");
    row.append(el("span"), input);
    const option = addPlacementOption(rows, path, row, input);
    const warning = el("p", percent ? "Enter a percentage greater than zero." :
      "Enter a finite weight of zero or greater.", "placement-help error");
    warning.id = input.getAttribute("aria-describedby") + "-error";
    warning.setAttribute("aria-live", "polite");
    input.setAttribute("aria-describedby", input.getAttribute("aria-describedby") + " " + warning.id);
    option.append(warning);

    let edited = false;
    function validate() {
      const valid = Number.isFinite(input.valueAsNumber) && input.valueAsNumber >= 0 &&
        (!percent || input.valueAsNumber > 0);
      input.setAttribute("aria-invalid", String(!valid));
      warning.hidden = valid;
    }
    validate();
    input.addEventListener("input", () => {
      edited = true;
      validate();
      if (percent) updatePlacementDependencies(rows);
      updateTomlSave("config");
      changed();
    });
    addFeasibilityField(path, input, defaultValue, value => {
      if (!edited) return literal;
      return Number.isFinite(input.valueAsNumber) ? String(input.valueAsNumber) : value;
    });
  }

  const penalty = sources.get(heavyContainerPenaltyPath);
  const penaltyKey = heuristic.qualified ? heavyContainerPenaltyPath : heavyContainerScoringOption.key;
  addBoundedRuleWeight(rows, fields, penalty?.start ?? heuristic.start, penalty?.end ?? heuristic.start,
    penalty?.value ?? null, heavyContainerScoringOption, heuristic.prefix + penaltyKey + " = ", heuristic.suffix);
}

function addMissingHeuristicScores(rows, fields, source, offset, legacyFallbackScore, inline) {
  const separator = offset && source[offset - 1] !== "\n" ? "\n" : "";
  const fallbacks = fallbackScoreKeys.map(key => ({key, defaultValue: legacyFallbackScore}));
  for (const setting of [...boundedRuleWeights, ...accessScoringOptions, ...fallbacks]) {
    const {key, defaultValue} = setting;
    const path = "heuristic." + key;
    if (rows.has(path)) continue;
    const prefix = separator + (offset ? key : path) + " = ";
    if (boundedRuleWeights.includes(setting)) {
      const fallbackSetting = setting === stackingScoringOption ?
        {...setting, defaultValue: inline.get("heuristic.unsafe_stacking_multiplier") ?? defaultValue} : setting;
      addBoundedRuleWeight(rows, fields, offset, offset, null, fallbackSetting, prefix);
      continue;
    }
    const input = el("input");
    input.type = "text";
    input.inputMode = "decimal";
    input.value = defaultValue;
    input.spellcheck = false;
    input.addEventListener("input", () => {
      updateTomlSave("config");
      changed();
    });
    const row = el("label", undefined, "toml-setting");
    row.append(el("span"), input);
    addPlacementOption(rows, path, row, input);
    fields.push({start: offset, end: offset, input,
      format: value => value === defaultValue ? "" : prefix + value + "\n"});
  }
}

function addStackingSafetyMaxima(rows, fields, start, end, value, prefix = "", previousValue = "2", key = "stacking_safety_maxima") {
  const path = "feasibility." + key;
  const soft = key === "stacking_safety_penalty_start";
  const minimum = soft ? 0n : 1n;
  const defaultValue = soft ? "0" : "2";
  const input = el("input");
  input.type = "number";
  input.min = String(minimum);
  input.step = "1";
  input.required = true;
  input.inputMode = "numeric";
  const literal = value ?? defaultValue;
  input.value = tomlInteger.test(literal) ? BigInt(literal.replaceAll("_", "")).toString() : literal;
  function normalizedValue() {
    if (input.value !== "" && input.valueAsNumber < Number(minimum)) return String(minimum);
    return /^\d+$/.test(input.value) && BigInt(input.value) >= minimum ? BigInt(input.value).toString() : null;
  }
  let currentValue = normalizedValue() ?? previousValue;
  let edited = !tomlInteger.test(literal) || BigInt(literal.replaceAll("_", "")) < minimum;
  input.value = currentValue;
  input.dataset.currentValue = currentValue;
  input.spellcheck = false;
  const row = el("label", undefined, "toml-setting");
  row.append(el("span"), input);
  const option = addPlacementOption(rows, path, row, input);
  const warning = el("p", "Enter a whole number of " + minimum + " or greater.", "placement-help error");
  warning.id = input.getAttribute("aria-describedby") + "-error";
  input.setAttribute("aria-describedby", input.getAttribute("aria-describedby") + " " + warning.id);
  warning.setAttribute("aria-live", "polite");
  option.append(warning);
  function validate() {
    const valid = /^\d+$/.test(input.value) && BigInt(input.value) >= minimum;
    input.setCustomValidity(valid ? "" : warning.textContent);
    input.setAttribute("aria-invalid", String(!valid));
    warning.hidden = valid;
  }
  validate();
  input.commitPyramidValue = next => {
    currentValue = next;
    input.dataset.currentValue = next;
    input.value = next;
    edited = true;
    validate();
  };
  input.addEventListener("input", () => {
    const next = normalizedValue();
    if (next !== null && next !== currentValue) {
      currentValue = next;
      input.dataset.currentValue = currentValue;
      edited = true;
    }
    validate();
    updateTomlSave("config");
    changed();
  });
  function commitNumber() {
    input.value = currentValue;
    validate();
  }
  input.addEventListener("blur", commitNumber);
  input.addEventListener("keydown", event => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    commitNumber();
  });
  fields.push({start, end, input, format: () => {
    if (!edited) return value ?? "";
    if (value !== null) return currentValue;
    return currentValue === defaultValue ? "" : prefix + currentValue + "\n";
  }});
}

function addMissingStackingSafetyMaxima(rows, fields, source, offset) {
  const separator = offset && source[offset - 1] !== "\n" ? "\n" : "";
  for (const key of ["stacking_safety_maxima", "stacking_safety_penalty_start"]) {
    if (rows.has("feasibility." + key)) continue;
    const prefix = separator + (offset ? key : "feasibility." + key) + " = ";
    addStackingSafetyMaxima(rows, fields, offset, offset, null, prefix, key.endsWith("penalty_start") ? "0" : "2", key);
  }
}

function syncPyramidThresholds(rows) {
  const hard = rows.get("feasibility.stacking_safety_maxima")?.[0]?.querySelector("input");
  const soft = rows.get("feasibility.stacking_safety_penalty_start")?.[0]?.querySelector("input");
  if (!hard || !soft) return;
  const maximum = BigInt(hard.dataset.currentValue) - 1n;
  soft.max = String(maximum);
  if (BigInt(soft.dataset.currentValue) > maximum) soft.commitPyramidValue(String(maximum));
}

function addPlacementSwitch(rows, path, checked) {
  const input = el("input");
  input.type = "checkbox";
  input.checked = checked;
  input.setAttribute("role", "switch");
  input.addEventListener("input", () => {
    input.removeAttribute("aria-invalid");
    updateTomlSave("config");
    changed();
  });
  const row = el("label", undefined, "toml-setting");
  const toggle = el("span", undefined, "toml-switch");
  const track = el("span", undefined, "toml-switch-track");
  track.setAttribute("aria-hidden", "true");
  toggle.append(input, track);
  row.append(el("span"), toggle);
  addPlacementOption(rows, path, row, input);
  return input;
}

function addFeasibilitySwitch(rows, fields, path, source, {start, prefix, suffix, qualified}) {
  const defaultValue = feasibilitySwitchDefaults.get(path);
  const input = addPlacementSwitch(rows, path, source ? source.value === "true" : defaultValue);
  if (path === rejectHeavierPath) input.addEventListener("input", () => updatePlacementDependencies(rows));
  if (source) {
    if (!["true", "false"].includes(source.value)) input.setAttribute("aria-invalid", "true");
    fields.push({...source, input, format: value => input.hasAttribute("aria-invalid") ? source.value : value});
    return;
  }
  const key = qualified ? path : path.split(".")[1];
  fields.push({start, end: start, input, joinInline: suffix === "",
    format: value => value === String(defaultValue) ? "" : prefix + key + " = " + value + suffix});
}

function addIntegerFeasibilitySettings(rows, fields, sources, {start, prefix, suffix, qualified}) {
  for (const {path, minimum, maximum, defaultValue} of integerFeasibilitySettings) {
    const source = sources.get(path);
    const literal = source?.value ?? defaultValue;
    const parsed = tomlInteger.test(literal) ? BigInt(literal.replaceAll("_", "")) : null;
    const input = el("input");
    input.type = "number";
    if (minimum !== undefined) input.min = String(minimum);
    if (maximum !== undefined) input.max = String(maximum);
    input.step = "1";
    input.required = true;
    input.inputMode = "numeric";
    const inRange = value => (!input.min || value >= BigInt(input.min)) && (!input.max || value <= BigInt(input.max));
    const bounded = value => {
      if (input.min && value < BigInt(input.min)) value = BigInt(input.min);
      if (input.max && value > BigInt(input.max)) value = BigInt(input.max);
      return value;
    };
    input.dataset.currentValue = parsed === null ? defaultValue : String(bounded(parsed));
    input.value = parsed === null ? literal : input.dataset.currentValue;
    const row = el("label", undefined, "toml-setting");
    row.append(el("span"), input);
    const option = addPlacementOption(rows, path, row, input);
    const warning = el("p", minimum === undefined ? "Enter a whole number of " + maximum + " or less." :
      "Enter a whole number of " + minimum + " or greater.", "placement-help error");
    warning.id = input.getAttribute("aria-describedby") + "-error";
    input.setAttribute("aria-describedby", input.getAttribute("aria-describedby") + " " + warning.id);
    warning.setAttribute("aria-live", "polite");
    option.append(warning);
    let edited = parsed !== null && !inRange(parsed);
    function validate() {
      warning.textContent = input.min && input.max ? "Enter a whole number from " + input.min + " to " + input.max + "." :
        input.min ? "Enter a whole number of " + input.min + " or greater." : "Enter a whole number of " + input.max + " or less.";
      const valid = /^-?\d+$/.test(input.value) && inRange(BigInt(input.value));
      input.setAttribute("aria-invalid", String(!valid));
      input.setCustomValidity(valid ? "" : warning.textContent);
      warning.hidden = valid;
      return valid;
    }
    input.validateInteger = validate;
    input.commitIntegerValue = next => {
      input.value = input.dataset.currentValue = String(bounded(BigInt(next)));
      edited = true;
      validate();
    };
    function commitNumber() {
      const next = /^-?\d+$/.test(input.value) ? BigInt(input.value) : BigInt(input.dataset.currentValue);
      input.commitIntegerValue(next);
      input.dispatchEvent(new Event("input", {bubbles: true}));
    }
    input.addEventListener("blur", commitNumber);
    input.addEventListener("change", commitNumber);
    input.addEventListener("keydown", event => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      commitNumber();
    });
    validate();
    input.addEventListener("input", () => {
      if (validate()) {
        input.dataset.currentValue = BigInt(input.value).toString();
        edited = true;
        updateTomlSave("config");
        changed();
      }
    });
    const fieldValue = () => input.dataset.currentValue;
    if (source) {
      fields.push({...source, input, format: () => edited ? fieldValue() : source.value});
    } else {
      const key = qualified ? path : path.split(".")[1];
      fields.push({start, end: start, input, joinInline: suffix === "",
        format: () => fieldValue() === defaultValue ? "" : prefix + key + " = " + fieldValue() + suffix});
    }
  }
}

function addScoreSettings(rows, fields, sources, inline, {start, prefix, suffix, qualified}, fallback) {
  const settings = [
    {path: slotAdjacencyHalfPath, defaultValue: "1.0", inputMode: "decimal"},
    ...weightScoreSettings.map(setting => ({inputMode: "decimal", defaultValue: fallback, ...setting})),
    ...clusterSizeMultipliers.map(({path, defaultValue}) => ({path, defaultValue, inputMode: "decimal"})),
    ...clusterSearch.flatMap(({term, toggle, distance, cutoff, half, bias, prior}) => [
      {path: toggle, boolean: true, defaultValue: inline.get(`heuristic.enable_size_cluster_${term}`) ??
        inline.get("heuristic.enable_size_cluster") ?? "true"},
      {path: distance, inputMode: term === "reward" ? "decimal" : "numeric",
        defaultValue: inline.get("heuristic.size_cluster_" + term + "_radius") ?? inline.get("heuristic.size_cluster_radius") ?? "3"},
      {path: cutoff, boolean: true, defaultValue: inline.get("heuristic.enable_size_cluster_" + term + "_cutoff") ?? "true"},
      {path: half, inputMode: "decimal", defaultValue: inline.get(`heuristic.hl_size_cluster_${term}_distance`) ??
        inline.get("heuristic.hl_size_cluster_distance") ?? "1.5"},
      {path: bias, inputMode: "decimal", defaultValue: inline.get(`heuristic.size_cluster_${term}_bias`) ??
        inline.get("heuristic.size_cluster_bias") ?? "1.0"},
      {path: prior, inputMode: "decimal", defaultValue: inline.get(`heuristic.size_cluster_${term}_prior`) ??
        inline.get("heuristic.size_cluster_prior") ?? "2.0"},
    ])
  ];
  for (const {path, defaultValue, boolean, inputMode} of settings) {
    if (rows.has(path)) continue;
    const source = sources.get(path);
    const value = source?.value ?? defaultValue;
    let input;
    if (boolean) {
      input = addPlacementSwitch(rows, path, value === "true");
      if (!["true", "false"].includes(value)) input.setAttribute("aria-invalid", "true");
      input.addEventListener("input", () => updatePlacementDependencies(rows));
    } else {
      input = el("input");
      input.type = "text";
      input.inputMode = inputMode;
      input.value = value;
      input.addEventListener("input", () => {
        updateTomlSave("config");
        changed();
      });
      const row = el("label", undefined, "toml-setting");
      row.append(el("span"), input);
      addPlacementOption(rows, path, row, input);
    }
    if (source) {
      fields.push({...source, input, format: current => input.hasAttribute("aria-invalid") ? value : current});
    } else {
      const key = qualified ? path : path.split(".")[1];
      fields.push({start, end: start, input, joinInline: suffix === "",
        format: current => current === defaultValue ? "" : prefix + key + " = " + current + suffix});
    }
  }
}

function addMissingStackingNeighbors(rows, fields, source, offset) {
  const separator = offset && source[offset - 1] !== "\n" ? "\n" : "";
  for (const [direction, enabled] of Object.entries(stackingNeighborDefaults)) {
    const key = "stacking_safety_neighbor_" + direction;
    const path = "feasibility." + key;
    if (rows.has(path)) continue;
    const input = addPlacementSwitch(rows, path, enabled);
    const prefix = separator + (offset ? key : path) + " = ";
    fields.push({start: offset, end: offset, input,
      format: value => value === String(enabled) ? "" : prefix + value + "\n"});
  }
}

// Upgrade saved two-variable TOMLs into x < y and -x <= z <= 0.
function migrateLegacyReachToml(source) {
  const oldKey = "reach_stacker_jump_max_height_difference";
  const targetPath = reachStackerHeightSettings.target.path;
  const ranges = new Map();
  let section = "";
  for (let offset = 0; offset < source.length;) {
    let end = source.indexOf("\n", offset);
    if (end < 0) end = source.length;
    const line = source.slice(offset, end);
    const table = tomlTable.exec(line.trim());
    if (table) section = table[1];
    const match = tomlAssignment.exec(line);
    if (match) {
      const start = offset + match[1].length;
      const boundary = tomlValueEnd(source, start);
      const parts = tomlParts([section, match[2]].filter(Boolean).join("."));
      const literal = source.slice(start, boundary).trimEnd();
      if (parts.length === 2 && parts[0] === "feasibility") {
        ranges.set(parts.join("."), {start, end: start + literal.length, value: literal,
          prefix: match[1], inline: false});
      } else if (parts.join(".") === "feasibility") {
        readInlinePlacementOptions(new Map(), "feasibility", literal, start, (path, range, prefix) =>
          ranges.set(path, {...range, prefix, inline: true}));
      }
      end = source.indexOf("\n", boundary);
      if (end < 0) end = source.length;
    }
    offset = end + 1;
  }
  const old = ranges.get("feasibility." + oldKey);
  if (!old || ranges.has(reachStackerHeightSettings.intervening.path) || ranges.has(reachStackerHeightSettings.offset.path)) return source;
  const target = ranges.get(targetPath);
  const extra = tomlInteger.test(old.value) ? BigInt(old.value.replaceAll("_", "")) : -1n;
  const support = !target ? 4n : tomlInteger.test(target.value) ? BigInt(target.value.replaceAll("_", "")) : -1n;
  if (extra < 0n || support < 0n) return source;
  const prefix = key => old.prefix.replace(oldKey, key);
  const separator = old.inline ? ", " : "\n";
  let replacement = prefix("reach_stacker_jump_max_intervening_height") + support + separator +
    prefix("reach_stacker_jump_placement_offset") + (- (extra < support ? extra : support));
  if (!target) replacement += separator + prefix("reach_stacker_jump_max_target_height") + (support + 1n);
  const edits = [{start: old.start - old.prefix.length, end: old.end, value: replacement}];
  if (target) edits.push({...target, value: String(support + 1n)});
  for (const edit of edits.sort((a, b) => b.start - a.start)) {
    source = source.slice(0, edit.start) + edit.value + source.slice(edit.end);
  }
  return source;
}

function showToml(kind, text, loadedFrom) {
  const previousMaxima = tomlDocuments.config?.placementRows.get("feasibility.stacking_safety_maxima")?.[0]
    .querySelector("input")?.dataset.currentValue ?? "2";
  const previousPenaltyStart = tomlDocuments.config?.placementRows.get("feasibility.stacking_safety_penalty_start")?.[0]
    .querySelector("input")?.dataset.currentValue ?? "0";
  const previousLimitMultiplier = tomlDocuments.config?.placementRows.get("heuristic.stacking_safety_limit_multiplier")?.[0]
    .querySelector('input[type="range"]')?.value ?? "0.25";
  const normalized = text.replace(/\r\n?/g, "\n");
  const source = kind === "config" ? migrateLegacyReachToml(normalized) : normalized;
  const fields = [];
  const csvPaths = new Map();
  const ruleControls = {};
  const placementRows = new Map();
  const inlinePlacement = new Map();
  const editor = $(kind + "-toml");
  if (kind === "config") {
    for (const graph of Object.values(tomlDocuments.config?.graphs ?? {})) graph.disconnect();
  }
  editor.replaceChildren();
  tomlDocuments[kind] = {
    source, fields, csvPaths, ruleControls, placementRows, inlinePlacement,
    usesProject: loadedFrom == null, projectText: projectTomls[tomlEditors[kind]]
  };

  let section = "";
  let statementStart = 0;
  let feasibilityStart = 0;
  let heuristicStart = 0;
  let scanOrderSource;
  let slotAdjacencySource;
  const inlineInsertions = new Map();
  const scoreSources = new Map();
  const containerWeightSources = new Map();
  const feasibilitySwitchSources = new Map();
  const integerFeasibilitySources = new Map();
  const integerFeasibilityPaths = integerFeasibilitySettings.map(({path}) => path);
  let inlineFeasibility = false;
  let inlineHeuristic = false;
  let sharedAccessMode = "feasibility";
  let legacyFallbackScore = "0.001";
  const seenModes = new Set();
  const comments = [];
  for (let offset = 0; offset < source.length;) {
    let lineEnd = source.indexOf("\n", offset);
    if (lineEnd === -1) lineEnd = source.length;
    const line = source.slice(offset, lineEnd);
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) {
      if (trimmed) comments.push(trimmed);
      offset = lineEnd + 1;
      continue;
    }

    const table = tomlTable.exec(trimmed);
    if (table) section = table[1];
    const match = tomlAssignment.exec(line);
    const path = match ? [section, match[2]].filter(Boolean).join(".") : section;
    const parts = tomlParts(path);
    const [root, sourceKey, datasetKey] = parts;
    const dataset = datasetKey === "block_accessibility" ? "block_settings" : datasetKey;
    const key = kind === "config" && parts.length === 2
      ? accessOptionAliases.get(root + "." + sourceKey) ?? sourceKey : sourceKey;
    const modeKey = kind === "config" && root === "feasibility" && parts.length === 2 &&
      ruleModeKeys.find(mode => mode === key || mode === key + "_mode");
    const optionPath = [root, modeKey || key].join(".");
    const knownOption = kind === "config" && parts.length === 2 &&
      (Object.hasOwn(placementOptions, optionPath) || optionPath === legacyAdjacencyPath);
    const sharedAccessOption = kind === "config" && root === "feasibility" && parts.length === 2 &&
      (key === "equipment_access" || key === "equipment_access_mode");
    const legacyFallbackOption = kind === "config" && parts.length === 2 && optionPath === "heuristic.min_value";
    const legacyStackingOption = kind === "config" && parts.length === 2 && optionPath === "heuristic.unsafe_stacking_multiplier";
    const legacyClusterOption = kind === "config" && root === "heuristic" && parts.length === 2 &&
      ["enable_size_cluster", "enable_size_cluster_reward", "enable_size_cluster_penalty",
        "size_cluster_radius", "hl_size_cluster_distance", "size_cluster_prior", "size_cluster_bias",
        "size_cluster_reward_radius", "size_cluster_penalty_radius",
        "hl_size_cluster_reward_distance", "hl_size_cluster_penalty_distance",
        "size_cluster_reward_bias", "size_cluster_penalty_bias", "size_cluster_reward_prior", "size_cluster_penalty_prior",
        "enable_size_cluster_reward_cutoff", "enable_size_cluster_penalty_cutoff"].includes(key);
    if (kind === "config" && root === "feasibility" && parts.length === 1) {
      if (table) feasibilityStart = Math.min(lineEnd + 1, source.length);
      else if (match) inlineFeasibility = true;
    }
    if (kind === "config" && root === "heuristic" && parts.length === 1) {
      if (table) heuristicStart = Math.min(lineEnd + 1, source.length);
      else if (match) inlineHeuristic = true;
    }
    const omitted = omittedTomlPath(kind, parts);
    const inFileCards = kind === "input" && root === "csv" && key === "files";
    const isCsvPath = inFileCards && match && parts.length === 3 && Object.hasOwn(descriptions, dataset);
    const visible = !omitted && !inFileCards &&
      !(kind === "input" && table && root === "csv" && parts.length === 1);
    if (visible && kind !== "config") {
      for (const comment of comments) editor.append(el("p", comment, "toml-comment"));
    }
    comments.length = 0;

    if (match) {
      const start = offset + match[1].length;
      const boundary = tomlValueEnd(source, start);
      lineEnd = source.indexOf("\n", boundary);
      if (lineEnd === -1) lineEnd = source.length;
      if ((visible && (kind !== "config" || knownOption || sharedAccessOption || legacyFallbackOption || legacyClusterOption || legacyStackingOption)) || isCsvPath) {
        const value = source.slice(start, boundary).trimEnd();
        if (legacyFallbackOption || legacyClusterOption || legacyStackingOption) {
          if (legacyFallbackOption) legacyFallbackScore = value;
          inlinePlacement.set(optionPath, value);
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (sharedAccessOption) {
          inlinePlacement.set(optionPath, value);
          const legacy = key === "equipment_access" ?
            (value === "true" ? "feasibility" : value === "false" ? "off" : null) :
            value.match(/^["']{1,3}(off|heuristic|feasibility)["']{1,3}$/)?.[1];
          if (legacy) {
            sharedAccessMode = legacy;
          }
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (knownOption && (optionPath === slotAdjacencyPath || optionPath === legacyAdjacencyPath)) {
          slotAdjacencySource = adjacencySource(optionPath, {start, end: start + value.length, value}, match[1]);
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (knownOption && optionPath === scanOrderPath) {
          scanOrderSource = {start, end: start + value.length, value};
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (knownOption && containerWeightPaths.has(optionPath)) {
          containerWeightSources.set(optionPath, {start, end: start + value.length, value});
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (knownOption && scoreControlPaths.has(optionPath)) {
          scoreSources.set(optionPath, {start, end: start + value.length, value});
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (knownOption && feasibilitySwitchDefaults.has(optionPath)) {
          feasibilitySwitchSources.set(optionPath, {start, end: start + value.length, value});
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (knownOption && integerFeasibilityPaths.includes(optionPath)) {
          integerFeasibilitySources.set(optionPath, {start, end: start + value.length, value});
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (knownOption && ["feasibility.stacking_safety_maxima", "feasibility.stacking_safety_penalty_start"].includes(optionPath)) {
          addStackingSafetyMaxima(placementRows, fields, start, start + value.length, value, "",
            key === "stacking_safety_maxima" ? previousMaxima : previousPenaltyStart, key);
          offset = statementStart = lineEnd + 1;
          continue;
        }
        const boundedWeight = knownOption && root === "heuristic" &&
          boundedRuleWeights.find(setting => setting.key === key);
        if (boundedWeight) {
          addBoundedRuleWeight(placementRows, fields, start, start + value.length, value,
            boundedWeight === stackingScoringOption ? {...boundedWeight, previousValue: previousLimitMultiplier} : boundedWeight);
          offset = statementStart = lineEnd + 1;
          continue;
        }
        if (modeKey) {
          seenModes.add(modeKey);
          const control = ruleModeSwitch(ruleControls, placementRows, key, match[1], value);
          if (control) {
            fields.push({start: offset, end: start + value.length, input: control.input});
            offset = statementStart = lineEnd + 1;
            continue;
          }
        }
        const multiline = value.includes("\n");
        const boolean = !isCsvPath && (value === "true" || value === "false");
        const input = el(multiline ? "textarea" : "input");
        if (multiline) {
          input.rows = Math.min(8, value.split("\n").length);
        } else if (boolean) {
          input.type = "checkbox";
          input.checked = value === "true";
          input.setAttribute("role", "switch");
        } else {
          input.type = "text";
        }
        input.spellcheck = false;
        if (!boolean) input.value = value;
        input.addEventListener("input", () => {
          if (knownOption && boolean) updatePlacementDependencies(placementRows);
          updateTomlSave(kind);
          changed();
        });
        if (isCsvPath) {
          if (datasetKey === dataset || !csvPaths.has(dataset)) csvPaths.set(dataset, input);
        } else {
          const comment = source.slice(boundary, lineEnd);
          if (comment && !knownOption) editor.append(el("p", comment, "toml-comment"));
          const label = el("label", undefined, "toml-setting");
          label.append(el("span", match[2] + ":"));
          if (boolean) {
            const toggle = el("span", undefined, "toml-switch");
            const track = el("span", undefined, "toml-switch-track");
            track.setAttribute("aria-hidden", "true");
            toggle.append(input, track);
            label.append(toggle);
          } else {
            label.append(input);
          }
          if (knownOption) {
            const option = addPlacementOption(placementRows, optionPath, label, input);
            if (optionPath === "feasibility.ignore_stacks_without_legal_next_tier" && boolean) {
              ruleControls.ignoreFull = option;
            }
          } else {
            editor.append(label);
          }
        }
        fields.push({start, end: start + value.length, input});
      } else if (kind === "config" && parts.length === 1 && (root === "heuristic" || root === "feasibility")) {
        const literal = source.slice(start, boundary).trimEnd();
        if (literal.startsWith("{") && literal.endsWith("}")) {
          const body = literal.slice(1, -1);
          inlineInsertions.set(root, {start: start + 1 + body.length - body.trimStart().length,
            prefix: "", suffix: body.trim() ? ", " : "", qualified: false});
        }
        readInlinePlacementOptions(inlinePlacement, root, literal, start, (path, range, prefix) => {
          if (path === slotAdjacencyPath || path === legacyAdjacencyPath) {
            slotAdjacencySource = adjacencySource(path, range, prefix);
          }
          if (path === scanOrderPath) scanOrderSource = range;
          if (containerWeightPaths.has(path)) containerWeightSources.set(path, range);
          if (feasibilitySwitchDefaults.has(path)) feasibilitySwitchSources.set(path, range);
          if (integerFeasibilityPaths.includes(path)) integerFeasibilitySources.set(path, range);
          if (scoreControlPaths.has(path)) scoreSources.set(path, range);
        });
      }
    } else if (visible && kind !== "config") {
      editor.append(el(table ? "h4" : "p", trimmed, table ? "toml-section" : "toml-comment"));
    }
    offset = lineEnd + 1;
    if (omitted) fields.push({start: statementStart, end: Math.min(offset, source.length)});
    statementStart = Math.min(offset, source.length);
  }
  if (omittedTomlPath(kind, tomlParts(section))) {
    fields.push({start: statementStart, end: source.length});
  } else if (kind !== "config") {
    for (const comment of comments) editor.append(el("p", comment, "toml-comment"));
  }
  if (kind === "config") {
    const feasibilitySeparator = feasibilityStart && source[feasibilityStart - 1] !== "\n" ? "\n" : "";
    const feasibilityInsertion = inlineInsertions.get("feasibility") ?? {
      start: feasibilityStart, prefix: feasibilitySeparator, suffix: "\n", qualified: !feasibilityStart
    };
    for (const path of feasibilitySwitchDefaults.keys()) {
      addFeasibilitySwitch(placementRows, fields, path, feasibilitySwitchSources.get(path), feasibilityInsertion);
    }
    addIntegerFeasibilitySettings(placementRows, fields, integerFeasibilitySources, feasibilityInsertion);
    if (!inlineFeasibility) {
      for (const key of ruleModeKeys.filter(key => !seenModes.has(key))) {
        const prefix = feasibilitySeparator + (feasibilityStart ? key : "feasibility." + key) + " = ";
        const fallback = accessModeKeys.includes(key) ? sharedAccessMode : "feasibility";
        const control = ruleModeSwitch(ruleControls, placementRows, key, prefix, null, fallback);
        fields.push({start: feasibilityStart, end: feasibilityStart, input: control.input});
      }
      addMissingStackingSafetyMaxima(placementRows, fields, source, feasibilityStart);
      addMissingStackingNeighbors(placementRows, fields, source, feasibilityStart);
    }
    const separator = heuristicStart && source[heuristicStart - 1] !== "\n" ? "\n" : "";
    const heuristicInsertion = inlineInsertions.get("heuristic") ?? {
      start: heuristicStart, prefix: separator, suffix: "\n", qualified: !heuristicStart
    };
    addChoiceSetting(placementRows, fields, scanOrderPath, [["row_wise", "Row-wise"], ["slot_wise", "Slot-wise"]],
      '"slot_wise"', scanOrderSource, heuristicInsertion);
    addChoiceSetting(placementRows, fields, slotAdjacencyPath, ruleModeChoices, '"heuristic"',
      slotAdjacencySource, feasibilityInsertion);
    addContainerWeightSettings(placementRows, fields, containerWeightSources, feasibilityInsertion, heuristicInsertion);
    if (!inlineHeuristic) addMissingHeuristicScores(placementRows, fields, source, heuristicStart, legacyFallbackScore, inlinePlacement);
    addScoreSettings(placementRows, fields, scoreSources, inlinePlacement, heuristicInsertion,
      inlinePlacement.get("heuristic.min_value") ?? legacyFallbackScore);
    fields.sort((a, b) => a.start - b.start || a.end - b.end);
    updateRuleControls(ruleControls, placementRows);
    updatePlacementDependencies(placementRows);
    const graphs = createPlacementGraphs(path => placementGraphValue(placementRows, inlinePlacement, path));
    tomlDocuments.config.graphs = graphs;
    showPlacementGroups(editor, placementRows, graphs);
  }
  const status = $(kind + "-toml-source");
  const origin = standalone ? (browserDefaults[tomlEditors[kind]] == null ?
    "Bundled TOML: " : "Browser default: ") : projectTomlsLive ? "Loaded project TOML: " :
    projectTomls[tomlEditors[kind]] != null ? "Cached project TOML: " : "Project TOML unavailable: ";
  tomlDocuments[kind].sourceLabel = loadedFrom ?? (origin + status.dataset.projectFile);
  updateTomlSave(kind);
}

function tomlFieldValue(input, format) {
  const value = input.type === "checkbox" ? String(input.checked) : input.value;
  return format ? format(value) : value;
}

async function refreshProjectTomls(replace = false) {
  const fresh = await globalThis.readStackingTomls();
  const wasLive = projectTomlsLive;
  projectTomls = fresh;
  projectTomlsLive = true;
  let refreshed = false;
  for (const [kind, key] of Object.entries(tomlEditors)) {
    const document = tomlDocuments[kind];
    const {source, usesProject} = document;
    const unedited = usesProject && editedToml(document, true) === source;
    if (replace || (unedited && (!wasLive || source !== fresh[key].replace(/\r\n?/g, "\n")))) {
      showToml(kind, fresh[key]);
      refreshed = true;
    }
  }
  if (refreshed) showDatasets();
  return refreshed;
}

function editedToml({source, fields}, preserveHidden = false) {
  let cursor = 0;
  let result = "";
  let inlineOffset;
  for (const {start, end, input, format, joinInline} of fields) {
    if (!input && preserveHidden) continue;
    const value = input ? tomlFieldValue(input, format) : "";
    result += source.slice(cursor, start);
    if (joinInline && value) {
      if (inlineOffset === start) result += ", ";
      inlineOffset = start;
    }
    result += value;
    cursor = end;
  }
  return result + source.slice(cursor);
}

function refreshPlacementVisuals() {
  for (const [key, graph] of Object.entries(tomlDocuments.config.graphs ?? {})) {
    const data = graph.update();
    if (key === "destination") updateEquipmentReachOutcomes(data?.destinationOutcome);
  }
}

function updateTomlSave(kind) {
  const document = tomlDocuments[kind];
  if (kind === "config") syncPyramidThresholds(document.placementRows);
  const key = tomlEditors[kind];
  const text = editedToml(document, true);
  const persisted = projectTomls[key];
  const dirty = typeof persisted === "string" &&
    text !== persisted.replace(/\r\n?/g, "\n");
  $("save-" + kind).disabled = busy || !dirty;
  const status = $(kind + "-toml-source");
  if (standalone) {
    const defaultText = browserDefaults[key] ?? bundledTomls[key];
    $("default-" + kind).disabled = busy || text === defaultText?.replace(/\r\n?/g, "\n");
  }
  const modified = standalone ? text !== document.source : dirty;
  const label = modified ? document.sourceLabel + (standalone ? " · Edited" : " · Unsaved changes") :
    document.saved ? "Saved " + status.dataset.projectFile : document.sourceLabel;
  if (status.textContent !== label) status.textContent = label;
  if (kind === "config") refreshPlacementVisuals();
}

function buildDraft() {
  const useFolder = $("source-folder").checked;
  const useBundled = standalone && useFolder;
  let selectedFiles = files;
  if (useFolder) {
    selectedFiles = Object.fromEntries(
      Object.entries(files).filter(([name, upload]) => upload.empty === true ||
        (name === "block_settings" && upload.saved === true)));
  }
  const draft = {
    version: 1,
    file_source: standalone ? "bundle" : useFolder ? "folder" : "upload",
    files: selectedFiles
  };
  for (const [kind, key] of Object.entries(tomlEditors)) {
    draft[key] = editedToml(tomlDocuments[kind]);
  }
  if (useBundled) {
    const branchCode = $("bundled-branch").value;
    if (!branchCode) throw new Error("No yard branches are available in the bundled CSVs.");
    draft.branch_codes = [branchCode];
    draft.input_toml = bundledTomls.input_toml;
  }
  return draft;
}

function csvFolderPath(value) {
  const literal = value.trim();
  if (literal.length < 2 || literal[0] !== literal.at(-1) || !"\"'".includes(literal[0])) {
    throw new Error("Each CSV path in the input TOML must be a quoted string.");
  }
  return literal.slice(1, -1).replaceAll("\\", "/").replace(/\/+/g, "/").toLowerCase();
}

function matchCsvFolder(selectedFiles) {
  const entries = selectedFiles.filter(file => file.name.toLowerCase().endsWith(".csv")).map(file => ({
    file, path: (file.webkitRelativePath || file.name).replaceAll("\\", "/").toLowerCase()
  }));
  const matches = new Map();
  const missing = [];
  for (const name of Object.keys(descriptions)) {
    const field = tomlDocuments.input.csvPaths.get(name);
    if (!field && name === "block_settings") continue;
    if (!field) throw new Error("The input TOML has no CSV path for " + name + ".");
    const path = csvFolderPath(tomlFieldValue(field));
    const filename = path.split("/").at(-1);
    const exact = entries.filter(entry => path === entry.path || path.endsWith("/" + entry.path));
    let candidates = exact.length ? exact : entries.filter(entry => entry.file.name.toLowerCase() === filename);
    if (!candidates.length && name === "block_settings") {
      const alternate = {"block_settings.csv": "block_accessibility.csv", "block_accessibility.csv": "block_settings.csv"}[filename];
      if (alternate) candidates = entries.filter(entry => entry.file.name.toLowerCase() === alternate);
    }
    if (candidates.length > 1) throw new Error("Several files match " + name + ". Select a narrower CSV folder.");
    if (!candidates.length && name !== "block_settings") missing.push(name);
    else if (candidates.length) matches.set(name, candidates[0].file);
  }
  if (missing.length) throw new Error("CSV folder is missing files for: " + missing.join(", ") + ".");
  return matches;
}

function showDatasets() {
  const grid = $("datasets");
  const useFolder = $("source-folder").checked;
  const useBundled = standalone && useFolder;
  const description = $("source-description");
  if (useBundled) {
    description.textContent = "Using the CSVs included in this package, including saved block settings.";
  } else if (useFolder) {
    description.textContent = "The project CSVs are preselected. Open Dataset files to review or edit their paths.";
  } else {
    const individualHelp = standalone
      ? "Choose individual UTF-8 CSVs to replace bundled files."
      : "Choose a UTF-8 CSV for each dataset, or mark it explicitly empty.";
    description.textContent = individualHelp +
      " Selecting a CSV folder replaces the input files at once." +
      " The folder must contain the nine required CSVs; block_settings.csv is optional.";
  }
  $("choose-csv-folder").hidden = useFolder;
  $("bundled-inputs").hidden = !useBundled;
  $("stacking-inputs").hidden = useBundled;
  grid.replaceChildren();
  for (const [name, [title, description]] of Object.entries(descriptions)) {
    if (useBundled && name !== "existing_containers") continue;
    const card = el("div", undefined, "dataset");
    card.append(el("strong", title), el("small", description));

    const input = el("input");
    input.type = "file";
    input.accept = ".csv";
    input.setAttribute("aria-label", title + " CSV");

    const upload = files[name];
    const empty = el("input");
    empty.type = "checkbox";
    empty.checked = upload?.empty === true;
    const pathField = tomlDocuments.input.csvPaths.get(name);
    const csvPath = useFolder && !standalone ? pathField : undefined;
    const sourceLabel = useBundled ? "Use bundled CSV" :
      standalone ? (pathField ? tomlFieldValue(pathField) : "Use configured CSV path") :
      useFolder ? (csvPath ? "" : "Use configured CSV path") : "No file selected";
    const filename = el("div", empty.checked ? "Explicitly empty dataset" :
      (useFolder ? sourceLabel : upload?.name ?? sourceLabel), "filename");

    onFile(input, async file => {
      if (!file.name.toLowerCase().endsWith(".csv")) throw new Error("Select a CSV file.");
      files[name] = {name: file.name, content: await readText(file)};
      filename.textContent = file.name;
      empty.checked = false;
      changed();
      message();
    });
    empty.addEventListener("change", () => {
      if (empty.checked) {
        files[name] = {name: name + ".csv", empty: true};
        filename.textContent = "Explicitly empty dataset";
      } else {
        delete files[name];
        filename.textContent = sourceLabel;
      }
      changed();
    });
    const label = el("label", undefined, "empty-choice");
    label.append(empty, el("span", "Use an empty dataset"));
    if (csvPath) {
      const pathLabel = el("label", "CSV path", "dataset-path");
      csvPath.setAttribute("aria-label", title + " CSV path");
      pathLabel.append(csvPath);
      card.append(pathLabel);
    } else if (!useFolder) {
      card.append(input);
    }
    card.append(filename, label);
    grid.append(card);
  }
}

function setupBundledBranches() {
  const select = $("bundled-branch");
  const save = $("default-yard-branch");
  const {branches, default_code: defaultCode} = STACKING_YARD_BRANCHES;
  for (const {code, name} of branches) {
    const option = el("option", name ? code + " · " + name : code);
    option.value = code;
    select.append(option);
  }
  const savedCode = globalThis.readStackingYardBranchDefault();
  if (branches.some(({code}) => code === savedCode)) select.value = savedCode;
  else if (defaultCode) select.value = defaultCode;
  if (!branches.length) {
    const option = el("option", "No yard branches available");
    option.value = "";
    select.append(option);
    select.disabled = true;
    save.disabled = true;
  }
  select.addEventListener("change", changed);
  save.addEventListener("click", () => action(() => {
    const code = select.value;
    globalThis.saveStackingYardBranchDefault(code);
    message("Saved " + code + " as the default yard branch in this browser.");
  }));
}

function table(headers, rows) {
  const wrap = el("div", undefined, "table-scroll");
  const grid = el("table");
  const head = el("thead");
  const headerRow = el("tr");
  for (const name of headers) headerRow.append(el("th", name));
  head.append(headerRow);

  const body = el("tbody");
  for (const row of rows) {
    const tr = el("tr");
    for (const value of row) {
      const cell = el("td");
      if (value instanceof Node) cell.append(value);
      else cell.textContent = String(value ?? "");
      tr.append(cell);
    }
    body.append(tr);
  }
  grid.append(head, body);
  wrap.append(grid);
  return wrap;
}

function issueCounts(items) {
  const counts = new Map();
  for (const {severity} of items) counts.set(severity, (counts.get(severity) ?? 0) + 1);
  return ["error", "warning"].filter(severity => counts.has(severity)).map(severity => {
    const count = counts.get(severity);
    return count + " " + severity + (count === 1 ? "" : "s");
  }).join(" · ");
}

function issueOverview(items) {
  if (!items.length) return null;
  const groups = new Map();
  for (const item of items) {
    const title = item.category === "overlap" ? "Overlapping containers" :
      descriptions[item.dataset]?.[0] ?? (item.dataset === "scenario" ? "Scenario setup" : item.dataset);
    if (!groups.has(title)) groups.set(title, []);
    groups.get(title).push(item);
  }
  const panel = el("div", undefined, "preview-diagnostics preview-issues");
  panel.append(el("h3", "Input and yard issues"), el("p", issueCounts(items)));
  for (const [title, group] of groups) {
    const details = el("details");
    details.append(el("summary", title + " · " + issueCounts(group)),
      table(["Severity", "Field", "Source", "Issue"], group.map(item => [
        item.severity,
        item.field?.replaceAll("_", " ") || "—",
        item.sources.map(source => source.file + ":" + source.line).join(", ") || "Dataset-level check",
        item.message
      ])));
    panel.append(details);
  }
  return panel;
}

function previewStatus(text, error = false) {
  const status = $("preview-status");
  status.textContent = text;
  status.className = error ? "not-ready" : "";
}

const containerConditionLabels = {"0": "0 / AV", "1": "1 / DM / DMG"};

function inboundCondition(row) {
  return row?.condition || (row?.dummy ? "" : "0");
}

function renderInboundCard(card, row) {
  card.value = row.position;
  card.dataset.inputPosition = String(row.input_position);
  card.className = "inbound-card inbound-" + row.status +
    (row.shift_move?.lift_on ? " inbound-lift-on" : row.shift_move ? " inbound-move-order" : "");
  if (row.shift_move) {
    const move = row.shift_move;
    const cardLocation = location => placementLocation(location, row.size).replace(/^Block /, "");
    const operation = move.lift_on ? "Lift on / delete" : move.return_after_lift_on ? "Return move order" :
      "Move order " + move.index + "/" + move.total;
    card.replaceChildren(el("span", "#" + row.position + " · " + operation, "inbound-position"),
      el("strong", row.container_id));
    if (move.lift_on) {
      const pickup = move.source ?? move.initial_source;
      if (pickup) card.append(el("span", "From " + cardLocation(pickup), "inbound-meta"));
      if (row.status === "removed") card.append(el("span", move.equipment + " · Removed", "inbound-move-equipment"));
      return;
    }
    if (!move.destination) {
      const pickup = move.source ?? move.initial_source;
      if (pickup) card.append(el("span", "From " + cardLocation(pickup), "inbound-meta"));
      if (move.return_after_lift_on) card.append(el("span", move.equipment, "inbound-move-equipment"));
      return;
    }
    card.append(
      el("span", "From " + cardLocation(move.source), "inbound-meta"),
      el("span", "To " + cardLocation(move.destination), "inbound-meta"),
      el("span", move.equipment + (row.status === "placed" ? " · Moved" : ""), "inbound-move-equipment"));
    return;
  }
  const condition = inboundCondition(row);
  card.replaceChildren(el("span", "#" + row.position, "inbound-position"),
    el("strong", row.container_id || "Missing container ID"),
    el("span", (row.size ? row.size + " ft · " : "") +
      (row.dummy ? "Dummy" : row.operation || "—") + " · " + row.status, "inbound-meta"),
    el("span", [containerConditionLabels[condition] ?? (condition || "—"), row.grade || "—",
      row.weight?.toLocaleString() ?? "—"].join(" · "), "inbound-meta"));
  if (row.reason && row.status !== "invalid") card.append(el("span", row.reason, "inbound-reason"));
}

const inboundDetailFields = [
  {name: "container_fill", rowKey: "fill", label: "Full / empty", choices: {F: "Full", E: "Empty"}},
  {name: "weight", label: "Weight", type: "number",
    format: value => value?.toLocaleString(undefined, {maximumSignificantDigits: 21})},
  {name: "container_condition", rowKey: "condition", label: "Condition", choices: containerConditionLabels},
  {name: "container_grade", rowKey: "grade", label: "Grade", editCodes: ["FG", "GG", "MK", "PG", "ST"]},
  {name: "operation_type", rowKey: "operation", label: "Operation", editCodes: ["D", "L"]},
  {name: "principal", label: "Principal"},
  {name: "pol", label: "Port of loading"},
  {name: "pot", label: "Port of transshipment"},
  {name: "pod", label: "Port of discharge"},
  {name: "vessel", label: "Vessel"},
  {name: "voyage", label: "Voyage"},
  {name: "vessel_operator", label: "Vessel operator"},
  {name: "move_time", label: "Move time", placeholder: "YYYY-MM-DD HH:MM"}
];

function containerDetailList(container, leadingFields = [], trailingFields = []) {
  const fields = el("dl", undefined, "container-detail-fields");
  for (const [label, value] of [
    ...leadingFields,
    ["Size", container.size && container.size + " ft"],
    ...inboundDetailFields.map(({name, rowKey, label, choices, format}) => {
      const value = container[rowKey ?? name];
      return [label, format ? format(value) : choices?.[value] ?? value];
    }),
    ...trailingFields,
  ]) {
    const field = el("div");
    const description = el("dd");
    description.append(value || "—");
    field.append(el("dt", label), description);
    fields.append(field);
  }
  return fields;
}

function inboundField(label, control) {
  const field = el("label", undefined, "inbound-add-field");
  field.append(el("span", label), control);
  return field;
}

function inboundSelect(entries) {
  const select = el("select");
  for (const [value, label] of entries) {
    const option = el("option", label);
    option.value = value;
    select.append(option);
  }
  return select;
}

function inboundSize() {
  const control = inboundSelect([["", "Select size"], ["20", "20 ft"], ["40", "40 ft"]]);
  control.required = true;
  return control;
}

function inboundDetailControls(fields, row, queue) {
  return inboundDetailFields.map(({name, rowKey = name, label, choices, editCodes, type, placeholder}) => {
    const isCondition = name === "container_condition";
    const value = isCondition ? inboundCondition(row) :
      String((name === "weight" ? row?.entered_weight : row?.[rowKey]) ?? "");
    let entries = Object.entries(choices ?? {});
    if (row && editCodes) {
      const codes = new Set([...editCodes, ...queue.map(item => item[rowKey]).filter(Boolean)]);
      entries = Array.from(codes, code => [code, code]);
    }
    let control;
    if (entries.length) {
      if (value && !entries.some(([code]) => code === value)) entries.push([value, value]);
      if (!isCondition) entries.unshift(["", "Unspecified"]);
      control = inboundSelect(entries);
    } else {
      control = el("input");
      control.type = type ?? "text";
      if (type === "number") control.step = "any";
      if (placeholder) control.placeholder = placeholder;
    }
    control.name = name;
    control.value = value;
    fields.append(inboundField(label, control));
    return control;
  });
}

function inboundAddForm(button, onAdd, onAdded) {
  const form = el("form", undefined, "inbound-add-form");
  form.id = "inbound-add-form";
  form.hidden = true;
  button.setAttribute("aria-controls", form.id);
  button.setAttribute("aria-expanded", "false");

  const identifier = el("input");
  identifier.type = "text";
  identifier.required = true;
  const dummy = el("input");
  dummy.type = "checkbox";
  const dummyLabel = el("label", undefined, "inbound-dummy-choice");
  dummyLabel.append(dummy, el("span", "Dummy container"));
  const identity = el("div", undefined, "inbound-add-identity");
  identity.append(inboundField("Container ID", identifier), dummyLabel);

  const size = inboundSize();
  const options = el("details", undefined, "inbound-add-options");
  const fields = el("div", undefined, "inbound-add-fields");
  const detailControls = inboundDetailControls(fields);
  const optionsSummary = el("summary", "Container details (optional)");
  optionsSummary.addEventListener("click", event => {
    if (dummy.checked) event.preventDefault();
  });
  options.append(optionsSummary, fields);
  options.addEventListener("invalid", () => { options.open = true; }, true);
  const submit = el("button", "Add to queue");
  submit.type = "submit";
  const cancel = el("button", "Cancel", "secondary");
  cancel.type = "button";
  const actions = el("div", undefined, "actions");
  actions.append(submit, cancel);
  const error = el("p", undefined, "not-ready");
  error.setAttribute("role", "status");
  form.append(identity, inboundField("Size", size), options, actions, error);

  let manualId = "";
  function syncDummyFields() {
    for (const control of [identifier, ...detailControls]) {
      control.disabled = dummy.checked;
      control.dataset.accessLocked = String(dummy.checked);
    }
    options.setAttribute("aria-disabled", String(dummy.checked));
    optionsSummary.tabIndex = dummy.checked ? -1 : 0;
    identifier.placeholder = dummy.checked ? "Assigned automatically" : "";
    identifier.value = dummy.checked ? "" : manualId;
  }
  dummy.addEventListener("change", () => {
    if (dummy.checked) manualId = identifier.value;
    syncDummyFields();
    error.textContent = "";
  });
  function close() {
    form.reset();
    options.open = false;
    manualId = "";
    syncDummyFields();
    error.textContent = "";
    form.hidden = true;
    button.textContent = "Add container";
    button.setAttribute("aria-expanded", "false");
  }
  button.addEventListener("click", () => {
    if (!form.hidden) {
      close();
      return;
    }
    form.hidden = false;
    button.textContent = "Cancel adding container";
    button.setAttribute("aria-expanded", "true");
    identifier.focus();
  });
  cancel.addEventListener("click", () => {
    close();
    button.focus();
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    error.textContent = "";
    const details = dummy.checked ? {} : Object.fromEntries(detailControls.map(control => [control.name, control.value]));
    return action(async () => {
      const row = await onAdd({container_id: identifier.value, size: size.value, dummy: dummy.checked, details});
      close();
      onAdded(row);
    }, message => { error.textContent = message; });
  });
  return form;
}

function editInboundContainer(panel, row, queue, onSave, onSaved) {
  const dialog = el("dialog", undefined, "inbound-edit-dialog");
  dialog.setAttribute("aria-label", "Edit container");
  const title = el("h4", "Edit container");
  const form = el("form");
  const identifier = el("input");
  identifier.value = row.container_id;
  identifier.required = true;
  identifier.readOnly = Boolean(row.dummy);
  const size = inboundSize();
  size.value = ["20", "40"].includes(row.size) ? row.size : "";
  const identity = el("div", undefined, "inbound-add-fields");
  identity.append(inboundField("Container ID", identifier), inboundField("Size", size));
  form.append(identity);
  const fields = el("div", undefined, "inbound-add-fields");
  const detailControls = row.dummy ? [] : inboundDetailControls(fields, row, queue);
  if (!row.dummy) form.append(fields);
  const initialValues = detailControls.map(control => control.value);
  const error = el("p", undefined, "not-ready");
  error.setAttribute("role", "status");
  const save = el("button", "Save changes");
  save.type = "submit";
  const cancel = el("button", "Cancel", "secondary");
  cancel.type = "button";
  const actions = el("div", undefined, "actions");
  actions.append(save, cancel);
  form.append(error, actions);
  dialog.append(title, form);

  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", event => { if (busy) event.preventDefault(); });
  dialog.addEventListener("close", () => dialog.remove());
  form.addEventListener("submit", event => {
    event.preventDefault();
    error.textContent = "";
    const details = Object.fromEntries(detailControls.filter((control, index) => control.value !== initialValues[index])
      .map(control => [control.name, control.value]));
    return action(async () => {
      const updated = await onSave({input_position: row.input_position, container_id: identifier.value,
        size: size.value, details});
      dialog.close();
      onSaved(updated);
    }, message => { error.textContent = message; });
  });
  panel.append(dialog);
  dialog.showModal();
  (row.dummy ? size : identifier).focus();
}

function inboundQueue(branch, {firstPendingPosition, onDelete, onAdd, onEdit, onMove, onSkip} = {}) {
  const panel = el("div", undefined, "inbound-queue");
  const title = el("h3", "Inbound queue");
  title.tabIndex = -1;
  const header = el("div", undefined, "inbound-queue-header");
  header.append(title);
  panel.append(header);
  if (onSkip) {
    const skip = el("button", "Skip to simulation controls", "secondary inbound-skip");
    skip.type = "button";
    skip.addEventListener("click", onSkip);
    header.append(skip);
  }
  if (onAdd) {
    const add = el("button", "Add container");
    add.type = "button";
    header.append(add);
    panel.append(inboundAddForm(add, onAdd, row => {
      focusCard(cardAt(row.position - 1));
      report(row.container_id + " added to the inbound queue.");
    }));
  }
  const summary = el("p");
  const count = el("span");
  summary.append(count);
  panel.append(summary);
  const track = el("ol", undefined, "inbound-track");
  track.setAttribute("aria-label", "Incoming containers in processing order");
  track.setAttribute("aria-description", "Use Left and Right Arrow to browse the queue, and Home or End to jump to either end.");
  let cards = [];
  let tabStop;
  const cardAt = index => cards[index];
  function firstMovablePosition() {
    let first = firstPendingPosition?.() ?? Infinity;
    while (branch.queue[first - 1]?.shift_move) first++;
    return first;
  }
  const details = el("div", undefined, "inbound-details");
  details.id = "inbound-container-details";
  details.setAttribute("role", "region");
  details.setAttribute("aria-label", "Container details");
  details.hidden = true;
  const content = el("div");
  details.append(content);
  const deleteButton = onDelete ? el("button", "Delete container", "inbound-delete") : null;
  const editButton = onEdit ? el("button", "Edit container", "secondary") : null;
  const moveToFront = onMove ? el("button", "Move to front", "secondary") : null;
  const moveToEnd = onMove ? el("button", "Move to end", "secondary") : null;
  const actions = el("div", undefined, "inbound-details-actions");
  for (const button of [moveToFront, moveToEnd, editButton, deleteButton].filter(Boolean)) {
    button.type = "button";
    actions.append(button);
  }
  if (editButton) {
    editButton.setAttribute("aria-haspopup", "dialog");
    editButton.addEventListener("click", () => {
      if (busy) return;
      const row = branch.queue[inspectedCard.value - 1];
      editInboundContainer(panel, row, branch.queue, onEdit, updated => {
        const card = cardAt(updated.position - 1);
        renderInboundCard(card, updated);
        focusCard(card);
        report(updated.container_id + " updated in the inbound queue.");
      });
    });
  }
  if (deleteButton) {
    deleteButton.addEventListener("click", () => onDelete(branch.queue[inspectedCard.value - 1]));
  }
  if (onMove) {
    moveToFront.addEventListener("click", () => onMove(inspectedCard.value, firstMovablePosition()));
    moveToEnd.addEventListener("click", () => onMove(inspectedCard.value, branch.queue.length));
  }
  if (actions.childElementCount) {
    details.append(actions);
    track.addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.target !== inspectedCard) return;
      const button = actions.querySelector("button:enabled");
      if (!button) return;
      event.preventDefault();
      button.focus();
    });
  }
  function createCard() {
    const card = el("li");
    card.tabIndex = -1;
    card.setAttribute("aria-controls", details.id);
    return card;
  }
  function renderQueue() {
    const previous = new Map(cards.map(card => [card.dataset.inputPosition, card]));
    const groupMoves = new Map();
    for (const {shift_move: move} of branch.queue) {
      if (move && !move.lift_on) groupMoves.set(move.id, (groupMoves.get(move.id) ?? 0) + 1);
    }
    cards = [];
    const list = document.createDocumentFragment();
    let groupId, groupCards;
    for (const row of branch.queue) {
      const key = String(row.input_position);
      const card = previous.get(key) ?? createCard();
      renderInboundCard(card, row);
      cards.push(card);
      const move = row.shift_move;
      if (!move) {
        groupId = null;
        list.append(card);
        continue;
      }
      if (groupId !== move.id) {
        groupId = move.id;
        const group = el("li", undefined, "inbound-shift-group");
        const heading = el("div", undefined, "inbound-shift-header");
        const total = groupMoves.get(move.id);
        const moves = total ? total + (total === 1 ? " move order · " : " move orders · ") : "";
        heading.append(el("strong", "Shifting for " + move.target), el("span", moves + "Locked order", "inbound-meta"));
        groupCards = el("ol", undefined, "inbound-shift-cards");
        groupCards.setAttribute("aria-label", "Shifting operations for " + move.target);
        group.append(heading, groupCards);
        list.append(group);
      }
      groupCards.append(card);
    }
    track.replaceChildren(list);
    setTabStop(cards.includes(tabStop) ? tabStop : cards[0]);
  }
  renderQueue();
  let inspectedCard;
  let inspectedInputPosition;
  const feedback = el("p", undefined, "inbound-feedback");
  feedback.setAttribute("role", "status");
  const searchForm = el("form", undefined, "inbound-search");
  searchForm.setAttribute("role", "search");
  searchForm.setAttribute("aria-label", "Inbound queue");
  const searchLabel = el("label", "Find by container ID");
  const search = el("input");
  search.type = "search";
  search.required = true;
  searchLabel.append(search);
  const find = el("button", "Find container", "secondary");
  find.type = "submit";
  searchForm.append(searchLabel, find);
  searchForm.addEventListener("submit", event => {
    event.preventDefault();
    const query = search.value.trim().toUpperCase();
    if (!query) return;
    const matchesId = row => row.container_id?.toUpperCase();
    let index = branch.queue.findIndex(row => matchesId(row) === query);
    if (index === -1) index = branch.queue.findIndex(row => matchesId(row)?.includes(query));
    if (index === -1) report("No inbound container matches that ID.");
    else {
      focusCard(cardAt(index));
      report("Found " + branch.queue[index].container_id + " at position " + (index + 1) + ".");
    }
  });

  function updateCount() {
    const total = branch.queue.length;
    const operations = branch.queue.filter(row => row.shift_move);
    if (operations.length) {
      const pickups = operations.filter(row => row.shift_move.lift_on).length;
      const moves = operations.length - pickups;
      const inbound = total - operations.length;
      count.textContent = [moves && moves + (moves === 1 ? " move order" : " move orders"),
        pickups && pickups + (pickups === 1 ? " lift-on order" : " lift-on orders"),
        inbound && inbound + (inbound === 1 ? " inbound container" : " inbound containers")].filter(Boolean).join(" · ");
    } else {
      count.textContent = total ? total + (total === 1 ? " container" : " containers") :
        branch.inbound_available === false && !onAdd ? "Inbound queue unavailable." : "No incoming containers.";
    }
  }

  function report(text, error = false) {
    feedback.classList.toggle("not-ready", error);
    feedback.textContent = text;
  }

  function inspectCard(card) {
    const row = branch.queue[card.value - 1];
    inspectedCard?.removeAttribute("data-inspected");
    inspectedCard = card;
    inspectedInputPosition = row.input_position;
    card.setAttribute("data-inspected", "");

    const move = row.shift_move;
    const source = move ? "Shifting for " + move.target : row.yard_move ? "Yard move" : row.dummy ? "Dummy container" : row.manual ? "Manual entry" :
      row.sources?.map(source => source.file + ", line " + source.line).join(", ");
    const moveFields = [];
    if (move?.lift_on) moveFields.push(["Queue operation", "Lift on / delete"]);
    if (move?.source) moveFields.push(["Pickup", placementLocation(move.source, row.size)]);
    else if (move?.initial_source) moveFields.push(["Initial pickup", placementLocation(move.initial_source, row.size)]);
    if (move?.destination) moveFields.push(["Set down", placementLocation(move.destination, row.size)]);
    if (move?.equipment) moveFields.push(["Equipment", move.equipment]);
    const fields = containerDetailList({...row, condition: inboundCondition(row)},
      [["Status", row.status], ...moveFields], [["Source", source]]);
    content.replaceChildren(el("h4", "#" + row.position + " · " + (row.container_id || "Missing container ID")));
    if (row.reason) content.append(el("p", row.reason, "inbound-reason"));
    content.append(fields);
    const first = firstMovablePosition();
    const pending = !move && row.position >= first;
    for (const [button, enabled] of [
      [moveToFront, pending && row.position > first],
      [moveToEnd, pending && row.position < branch.queue.length],
      [editButton, pending],
      [deleteButton, pending]
    ]) {
      if (!button) continue;
      button.disabled = !enabled;
      button.dataset.accessLocked = String(!enabled);
    }
    if (deleteButton) deleteButton.title = move ? "Staged move orders are locked." :
      pending ? "" : "Processed containers are part of the run history.";
    details.hidden = false;
  }

  function refreshDetails() {
    if (!inspectedCard) return;
    const index = branch.queue.findIndex(row => row.input_position === inspectedInputPosition);
    if (index !== -1) inspectCard(cardAt(index));
    else {
      inspectedCard = null;
      details.hidden = true;
    }
  }

  function focusCard(card) {
    if (card === document.activeElement) inspectCard(card);
    else card.focus();
  }

  function setTabStop(card) {
    if (tabStop) tabStop.tabIndex = -1;
    tabStop = card;
    if (tabStop) tabStop.tabIndex = 0;
  }

  function focusAfterRemoval(position) {
    const card = cardAt(position - 1) ?? cards.at(-1);
    if (card) focusCard(card);
    else title.focus();
  }

  function removeCard(position) {
    const index = position - 1;
    branch.queue.splice(index, 1);
    for (let next = index; next < branch.queue.length; next++) {
      const row = branch.queue[next];
      row.position = next + 1;
    }
    renderQueue();
    updateCount();
  }

  function insertCard(row) {
    const index = row.position - 1;
    const existing = branch.queue.findIndex(item => item.input_position === row.input_position);
    if (existing >= 0) {
      branch.queue.splice(existing, 1);
    }
    branch.queue.splice(index, 0, row);
    const start = existing < 0 ? index : Math.min(index, existing);
    const end = existing < 0 ? branch.queue.length - 1 : Math.max(index, existing);
    for (let next = start; next <= end; next++) {
      const item = branch.queue[next];
      item.position = next + 1;
    }
    renderQueue();
    updateCount();
  }

  function replacePending(rows, processed) {
    branch.queue.splice(processed, branch.queue.length - processed, ...rows);
    renderQueue();
    updateCount();
  }

  track.addEventListener("focusin", event => {
    const card = event.target.closest(".inbound-card");
    if (!card) return;
    setTabStop(card);
    inspectCard(card);
  });
  track.addEventListener("keydown", event => {
    const card = event.target.closest(".inbound-card");
    if (!card || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const next = {ArrowLeft: card.value - 2, ArrowRight: card.value, Home: 0, End: cards.length - 1}[event.key];
    if (next === undefined) return;
    event.preventDefault();
    if (cards[next]) focusCard(cards[next]);
  });
  updateCount();
  panel.append(searchForm, feedback, track, details);
  return {panel, summary, track, cardAt, firstMovablePosition, focusCard, focusAfterRemoval, refreshDetails,
    removeCard, insertCard, replacePending, report};
}

function tierGapOverview(branch, repair) {
  const gaps = (branch.tier_gaps ?? []).filter(gap => gap.missing_tiers.length);
  if (!gaps.length) return null;
  const panel = el("div", undefined, "preview-diagnostics tier-gap-overview");
  panel.append(el("h3", "Yard tier gaps"), el("p",
    "Stack slots with open gaps: " + gaps.length));
  if (repair && !branch.tier_gap_repair_attempted) {
    const button = el("button", "Fill gaps with dummy containers", "secondary");
    button.type = "button";
    button.addEventListener("click", repair);
    panel.append(button);
  } else {
    panel.append(el("p", branch.tier_gap_repair_attempted ? "Some gaps could not be filled safely." :
      "Generate a fresh preview to fill gaps before starting this branch.", "note"));
  }
  panel.append(el("p", "Dummy containers count as occupied for this preview and are excluded from exported CSVs. " +
    "Generate a new preview to clear them.", "note"));
  const details = el("details");
  details.append(el("summary", "View affected stack slots"),
    table(["Block", "Row", "Slot", "Open tiers"], gaps.map(gap => [
      gap.block, gap.row, gap.slot, gap.missing_tiers.join(", ")
    ])));
  panel.append(details);
  return panel;
}

async function previewOverview(branches, simulation, sharedIssues) {
  const overview = el("div");
  const selectedView = el("div");
  const runs = new Map();
  const shiftQueues = new Map();
  const hasStagedShift = () => [...runs.values()].some(run => run.branch.queue[run.processed]?.shift_move);
  const updateEquipmentScope = typeof globalThis.updateStackingEquipmentScope === "function" ? async scope => {
    const result = await editPreview(globalThis.updateStackingEquipmentScope({id: simulation.id, scope}));
    simulation.equipment_scope = result.equipment_scope;
    for (const branch of branches) {
      const counts = result.dead_space[branch.branch_code];
      if (!counts) continue;
      const run = runs.get(branch);
      if (run) run.suggestion = null;
      for (const block of (run?.branch ?? branch).yard_map.blocks) block.dead_space = counts[block.id];
    }
  } : null;
  async function showBranch(branch) {
    if (simulation?.branches.includes(branch.branch_code) && !runs.has(branch)) {
      runs.set(branch, {branch: structuredClone(branch), processed: 0, placed: 0, removed: 0, invalid: 0, last: null, traces: []});
    }
    const run = runs.get(branch);
    const gapPanel = el("div");
    function renderGaps() {
      const canRepair = simulation && !runs.get(branch)?.processed &&
        typeof globalThis.repairStackingTierGaps === "function";
      const repair = canRepair ? () => action(async () => {
        const repaired = await editPreview(globalThis.repairStackingTierGaps({id: simulation.id, branch: branch.branch_code}));
        Object.assign(branch, repaired);
        runs.delete(branch);
        await showBranch(branch);
        previewStatus("Updated tier gaps for " + branch.branch_code + ".");
      }, previewStatus) : null;
      const panel = tierGapOverview(branch, repair);
      gapPanel.replaceChildren(...(panel ? [panel] : []));
    }
    const editStack = edit => simulation && typeof edit === "function" ? async location => {
      const result = await editPreview(edit({
        id: simulation.id, branch: branch.branch_code, ...location
      }));
      Object.assign(branch.summary, result.counts);
      branch.tier_gaps = result.tier_gaps;
      renderGaps();
      return result;
    } : null;
    const inspectContainer = inspect => simulation && typeof inspect === "function" ? (containerId, options) =>
      inspect({id: simulation.id, branch: branch.branch_code, container_id: containerId, ...options}) : null;
    const planTargets = plan => simulation && typeof plan === "function" ? options =>
      plan({id: simulation.id, branch: branch.branch_code, ...options}) : null;
    if (!shiftQueues.has(branch.branch_code)) shiftQueues.set(branch.branch_code, []);
    const stackOptions = {
      getPickupAccess: inspectContainer(globalThis.getStackingContainerPickupAccess),
      getShiftClearance: planTargets(globalThis.getStackingContainerShiftClearance),
      shiftTargets: shiftQueues.get(branch.branch_code),
      allowMultipleShifts: simulation?.allow_multiple_shifts === true,
      onAddDummy: editStack(globalThis.addStackingDummy),
      onRemoveTop: editStack(globalThis.removeStackingTop),
      onRemoveSlot: editStack(globalThis.removeStackingSlot)
    };
    renderGaps();
    const branchIssues = issueOverview([...sharedIssues, ...branch.issues]);
    const diagnostics = branchIssues ? [gapPanel, branchIssues] : [gapPanel];
    if (run) {
      const runOptions = {...stackOptions, hasStagedShift, updateEquipmentScope,
        onQueueMove: editStack(globalThis.queueStackingContainerMove)};
      selectedView.replaceChildren(...diagnostics, await simulationView(run, branches, simulation, renderGaps, runOptions));
      return;
    }
    const map = createYardMap(branch, branches, {
      editable: Boolean(simulation && typeof globalThis.updateStackingBlockAccess === "function"),
      ...stackOptions,
      onChange: (block, side, value) => editPreview(globalThis.updateStackingBlockAccess({
        id: simulation.id, branch: branch.branch_code,
        policies: [{block_id: block.id, ...block.border_access, [side]: value}]
      })),
      onStackingStart: simulation && globalThis.updateStackingBlockStart ? (block, preference) =>
        editPreview(globalThis.updateStackingBlockStart({id: simulation.id, branch: branch.branch_code, block_id: block.id, preference})) : null,
      onPriorityMultiplier: simulation && globalThis.updateStackingBlockPriorityMultiplier ? (block, multiplier) =>
        editPreview(globalThis.updateStackingBlockPriorityMultiplier({id: simulation.id, branch: branch.branch_code,
          block_id: block.id, block_priority_multiplier: multiplier})) : null,
      onSave: simulation && globalThis.saveStackingBlockSettings ? block =>
        savePreviewBlockSettings({id: simulation.id, branch: branch.branch_code, block_id: block.id}) : null
    });
    selectedView.replaceChildren(...diagnostics, inboundQueue(branch).panel, ...(map ? [map.element] : []));
    if (map && branch.queue.length && branch.inbound_available !== false) {
      const hint = simulation ? "Resolve the input errors above before running this branch." :
        "Generate a fresh preview in the setup launcher to run the simulation.";
      selectedView.append(el("p", hint, "note"));
    }
  }
  if (branches.length > 1) {
    const label = el("label", "Preview branch ", "preview-branch");
    const select = el("select");
    for (const [index, branch] of branches.entries()) {
      const name = branch.branch_name ? " · " + branch.branch_name : "";
      const issues = issueCounts(branch.issues);
      const option = el("option", branch.branch_code + name + (issues ? " · " + issues : ""));
      option.value = index;
      select.append(option);
    }
    select.addEventListener("change", () => action(() => showBranch(branches[Number(select.value)]), previewStatus));
    label.append(select);
    overview.append(label);
  }
  await showBranch(branches[0]);
  overview.append(selectedView);
  return overview;
}

async function showPreview(result, simulation) {
  if (result?.version !== 1 || result.kind !== "stacking-preview") {
    throw new Error("The preview response has an unexpected format.");
  }

  const heading = el("h3", result.ready ? "Scenario ready" : "Review the issues below", result.ready ? "ready" : "not-ready");
  heading.tabIndex = -1;
  const content = [heading];
  if (result.branches.length) {
    content.push(await previewOverview(result.branches, simulation, result.issues));
  } else {
    const inputIssues = issueOverview(result.issues);
    if (inputIssues) content.push(inputIssues);
  }
  content.push(table(["Dataset", "File", "Source rows"], Object.entries(result.datasets).map(([name, data]) => [
      descriptions[name]?.[0] ?? name, data.file, data.rows
    ])));

  for (const branch of result.branches) {
    const section = el("div", undefined, "branch-result");
    section.append(el("h3", branch.branch_code + (branch.branch_name ? " | " + branch.branch_name : "")));
    const metrics = el("div", undefined, "metrics");
    for (const [key, value] of Object.entries(branch.summary)) {
      if (key === "anomalous_stacks" || key === "stacks_with_dummy_containers") continue;
      const metric = el("div", undefined, "metric");
      metric.append(el("strong", value), el("span", key.replaceAll("_", " ")));
      metrics.append(metric);
    }
    section.append(metrics);
    if (Object.keys(branch.counts).length) {
      const detail = el("details");
      detail.append(el("summary", "Loaded records after branch filtering"),
        table(["Dataset", "Loaded records"], Object.entries(branch.counts)));
      section.append(detail);
    }
    content.push(section);
  }
  $("results").replaceChildren(...content);
  $("save-yard").hidden = typeof globalThis.saveStackingYard !== "function" ||
    !result.branches.some(branch => branch.yard_map?.blocks.length);
  previewButton.textContent = "Reset simulator";
  previewEdited = false;
  previewStatus("Preview generated.");
  heading.focus();
  heading.scrollIntoView({block: "start"});
}

$("advanced-settings").addEventListener("change", updateAdvancedSettings);
for (const source of ["folder", "upload"]) {
  $("source-" + source).addEventListener("change", () => {
    showDatasets();
    $("dataset-options").open = source === "upload";
    changed();
    message();
  });
}
const csvFolderPicker = $("load-csv-folder");
$("choose-csv-folder").addEventListener("click", () => csvFolderPicker.click());
csvFolderPicker.addEventListener("change", () => action(async () => {
  const selectedFiles = Array.from(csvFolderPicker.files);
  csvFolderPicker.value = "";
  if (!selectedFiles.length) return;
  const matches = matchCsvFolder(selectedFiles);
  const selected = await Promise.all(Array.from(matches, async ([name, file]) =>
    [name, {name: file.name, content: await readText(file)}]));
  files = Object.fromEntries(selected);
  $("source-upload").checked = true;
  showDatasets();
  $("dataset-options").open = true;
  changed();
  message("Replaced all " + selected.length + " input files with CSVs from the selected folder.");
}));
for (const [kind, key] of Object.entries(tomlEditors)) {
  const setDefault = $("default-" + kind);
  if (standalone) {
    browserDefaults[key] = globalThis.readStackingTomlDefault(key);
    setDefault.hidden = false;
    setDefault.addEventListener("click", () => action(async () => {
      const text = editedToml(tomlDocuments[kind], true);
      browserDefaults[key] = await globalThis.setStackingTomlDefault({key, text});
      showToml(kind, browserDefaults[key]);
      const name = $(kind + "-toml-source").dataset.projectFile;
      message("Saved settings for " + name + " in this browser.");
    }));
  }
  showToml(kind, browserDefaults[key] ?? projectTomls[key] ?? "");
  const picker = $("load-" + kind);
  const save = $("save-" + kind);
  save.hidden = typeof globalThis.saveStackingToml !== "function";
  if (standalone) save.textContent = "Save as TOML";
  save.addEventListener("click", () => action(async () => {
    const document = tomlDocuments[kind];
    const saved = await globalThis.saveStackingToml({
      key, text: editedToml(document, true), expected: document.projectText
    });
    projectTomls[key] = saved;
    if (standalone) {
      const name = $(kind + "-toml-source").dataset.projectFile;
      message("Downloaded " + name + ".");
      return;
    }
    projectTomlsLive = true;
    showToml(kind, saved);
    tomlDocuments[kind].saved = true;
    if (kind === "input") showDatasets();
    message();
  }));
  $("choose-" + kind).addEventListener("click", () => picker.click());
  onFile(picker, async file => {
    showToml(kind, await readText(file), "Loaded " + file.name);
    if (kind === "input") showDatasets();
    changed();
    message("Loaded " + file.name + ".");
  });
}
if (standalone) setupBundledBranches();
$("download-bundled-csvs").hidden = !standalone;
$("download-bundled-csvs").addEventListener("click", event => {
  if (typeof globalThis.downloadStackingBundledCsvs !== "function") return;
  event.preventDefault();
  action(async () => { await globalThis.downloadStackingBundledCsvs(); });
});
const downloadBlockSettings = $("download-block-settings");
downloadBlockSettings.hidden = typeof globalThis.downloadStackingBlockSettings !== "function";
downloadBlockSettings.addEventListener("click", () => action(async () => {
  const name = await globalThis.downloadStackingBlockSettings();
  message("Downloaded " + name + ".");
}));
showDatasets();
const tomlActions = $("project-toml-actions");
tomlActions.hidden = !canReadProjectTomls;
$("project-toml-cache-note").hidden = canReadProjectTomls || standalone;
$("reload-project-tomls").addEventListener("click", () => action(async () => {
  await refreshProjectTomls(true);
  changed();
  message("Reloaded the project TOMLs from disk.");
}));
if (canReadProjectTomls) action(() => refreshProjectTomls());
const canGenerate = typeof globalThis.generateStackingPreview === "function";
previewButton.hidden = !canGenerate;
$("preview-launch-note").hidden = canGenerate;
previewButton.addEventListener("click", () => {
  const resetting = previewButton.textContent === "Reset simulator";
  if (resetting && previewEdited &&
      !window.confirm("Reset the simulator? This clears simulation progress and unsaved yard and queue changes. " +
        "The yard will be rebuilt from your current data sources and settings.")) return;
  const status = $("preview-request-status");
  action(async () => {
    if (canReadProjectTomls && await refreshProjectTomls()) changed();
    status.className = "";
    status.textContent = resetting ? "Resetting simulator…" : "Generating preview…";
    const {preview, simulation} = await globalThis.generateStackingPreview(buildDraft());
    await showPreview(preview, simulation);
    status.textContent = "";
  }, text => {
    status.className = "not-ready";
    status.textContent = text;
    status.focus();
  });
});
$("save-yard").addEventListener("click", () => action(async () => {
  const path = await globalThis.saveStackingYard();
  if (path) previewStatus((standalone ? "Exported " : "Saved ") + path);
}, previewStatus));

