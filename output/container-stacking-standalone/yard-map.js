"use strict";

const yardRowLabelWidth = 54;

function layoutYardBlocks(blocks, hasShiftBuffer = () => false) {
  const gap = 22;
  const padding = 16;
  if (!blocks.length) return {rectangles: [], width: padding * 2, height: padding * 2};

  const groups = new Map();
  for (const block of blocks) {
    const key = block.x + "," + block.y;
    if (!groups.has(key)) groups.set(key, {x: block.x, y: block.y, blocks: []});
    const group = groups.get(key);
    // Each 20 ft slot is 90 × 36 px (20:8), with a 3 px grid gap.
    const width = Math.max(270, 113 + yardRowLabelWidth + block.slots * 93);
    const height = 258 + (block.rows + Number(hasShiftBuffer(block))) * 39;
    group.blocks.push({block, width, height});
  }

  const positions = [...groups.values()];
  // Infer alignment from typical neighboring coordinates, so small offsets do
  // not manufacture extra rows/columns and a distant outlier cannot set the scale.
  const nearest = positions.map((group, index) => positions.reduce((distance, other, otherIndex) =>
    index === otherIndex ? distance : Math.min(distance, Math.hypot(group.x - other.x, group.y - other.y)), Infinity));
  nearest.sort((a, b) => a - b);
  const tolerance = positions.length > 1 ? nearest[Math.floor((nearest.length - 1) / 2)] * 0.15 : 0;
  function bands(axis) {
    const values = [...new Set(positions.map(group => group[axis]))].sort((a, b) => a - b);
    const indices = new Map();
    let start = values[0];
    let index = 0;
    for (const value of values) {
      if (value - start > tolerance) {
        start = value;
        index++;
      }
      indices.set(value, index);
    }
    return indices;
  }
  const columns = bands("x");
  const rows = bands("y");
  const cells = new Map();
  for (const group of positions) {
    const column = columns.get(group.x);
    const row = rows.get(group.y);
    const key = column + "," + row;
    if (!cells.has(key)) cells.set(key, {column, row, blocks: []});
    cells.get(key).blocks.push(...group.blocks);
  }

  // Blocks sharing a schematic position form a compact cluster. Tallest-first
  // shelves keep that cluster stable without making a long vertical list.
  for (const cell of cells.values()) {
    cell.blocks.sort((a, b) => b.height - a.height || b.width - a.width ||
      String(a.block.code).localeCompare(String(b.block.code), "en", {numeric: true}));
    const area = cell.blocks.reduce((total, item) => total + item.width * item.height, 0);
    const targetWidth = Math.max(...cell.blocks.map(item => item.width), Math.sqrt(area * 1.25));
    const shelves = [];
    cell.width = 0;
    cell.height = 0;
    for (const item of cell.blocks) {
      let shelf = shelves.find(candidate => candidate.width + gap + item.width <= targetWidth);
      if (!shelf) {
        shelf = {top: shelves.length ? cell.height + gap : 0, width: 0, height: item.height};
        shelves.push(shelf);
        cell.height = shelf.top + shelf.height;
      }
      item.left = shelf.width ? shelf.width + gap : 0;
      item.top = shelf.top;
      shelf.width = item.left + item.width;
      cell.width = Math.max(cell.width, shelf.width);
    }
  }

  const ordered = [...cells.values()].sort((a, b) => a.row - b.row || a.column - b.column);
  const rowCells = [];
  for (const cell of ordered) {
    rowCells[cell.row] ??= [];
    cell.previous = rowCells[cell.row].at(-1);
    rowCells[cell.row].push(cell);
  }
  const columnCount = Math.max(...columns.values()) + 1;
  const columnCells = Array.from({length: columnCount}, (_, column) =>
    ordered.filter(cell => cell.column === column));
  function arrange(columnStep) {
    // Align columns across rows, adding panel widths only where two cells must
    // sit beside one another. Coordinate distances do not affect these gaps.
    let left = 0;
    for (const members of columnCells) {
      if (members[0].column) left += columnStep;
      for (const cell of members) {
        if (cell.previous) left = Math.max(left, cell.previous.left + cell.previous.width + gap);
      }
      for (const cell of members) cell.left = left;
    }

    // Compact rows against panels that actually overlap horizontally; a tall
    // panel in another column should not create an empty band across the map.
    let top = 0;
    const placed = [];
    for (const members of rowCells) {
      if (placed.length) top += gap;
      for (const cell of members) {
        for (const other of placed) {
          if (cell.left < other.left + other.width + gap && cell.left + cell.width + gap > other.left) {
            top = Math.max(top, other.top + other.height + gap);
          }
        }
      }
      for (const cell of members) cell.top = top;
      placed.push(...members);
    }

    const rectangles = ordered.flatMap(cell => cell.blocks.map(({block, width, height, left, top}) => ({
      block, width, height,
      left: padding + cell.left + left,
      top: padding + cell.top + top,
    })));
    return {
      rectangles,
      width: Math.ceil(Math.max(...rectangles.map(item => item.left + item.width)) + padding),
      height: Math.ceil(Math.max(...rectangles.map(item => item.top + item.height)) + padding),
    };
  }

  // A little horizontal room can prevent a much taller map. Choose a compact
  // fit for a typical map viewport, independent of occupancy or screen resizing.
  const aspect = 1.25;
  const step = Math.sqrt(ordered.reduce((area, cell) => area + cell.width * cell.height, 0) * aspect) / columnCount;
  const layouts = [gap, ...[0.5, 1, 1.5, 2].map(factor => Math.max(gap, step * factor))].map(arrange);
  layouts.sort((a, b) => Math.max(a.width / aspect, a.height) - Math.max(b.width / aspect, b.height) ||
    a.width * a.height - b.width * b.height);
  return layouts[0];
}

const stackingStartAxes = ["row", "slot"];

function stackingStartToggle(label) {
  const input = el("input");
  input.type = "checkbox";
  input.setAttribute("role", "switch");
  const toggle = el("span", undefined, "toml-switch");
  const track = el("span", undefined, "toml-switch-track");
  track.setAttribute("aria-hidden", "true");
  toggle.append(input, track);
  const element = el("label", label, "yard-stacking-start-toggle");
  element.append(toggle);
  return {element, input};
}

function blockDistancePatternEditor(onChange, onPreview) {
  const element = el("div", undefined, "yard-distance-pattern");
  const details = el("details");
  const summary = el("summary", "Distance pattern");
  const {element: toggle, input: enabled} = stackingStartToggle();
  enabled.setAttribute("aria-label", "Enable distance pattern");
  const intervals = el("fieldset", undefined, "yard-distance-intervals");
  intervals.setAttribute("aria-label", "Distance pattern intervals");
  const list = el("ol", undefined, "yard-distance-list");
  const feedback = el("p", undefined, "yard-settings-feedback not-ready");
  feedback.setAttribute("role", "status");
  const add = el("button", "Add interval", "secondary");
  add.type = "button";
  intervals.append(el("p", "Intervals repeat in order and use the original curve at each interval’s distance. Rate 1 follows that curve, 0 holds, and a negative rate flips the interval left to right.",
    "yard-caption"), list, feedback, add);
  details.append(summary, intervals);
  element.append(details, toggle);
  let pattern;
  let rows = [];
  let draggedIndex = null;

  function values(report = true) {
    for (const {length, rate} of rows) {
      const invalid = !Number.isSafeInteger(length.valueAsNumber) || !length.validity.valid ? length :
        !Number.isFinite(rate.valueAsNumber) ? rate : null;
      if (invalid) {
        if (report) {
          invalid.setAttribute("aria-invalid", "true");
          feedback.textContent = invalid === length ? "Enter a positive whole number for the interval length." :
            "Enter a finite number for the interval rate.";
        }
        return null;
      }
    }
    if (report) feedback.textContent = "";
    return rows.map(({length, rate}) => ({length: length.valueAsNumber, rate: rate.valueAsNumber}));
  }

  async function move(from, to, control) {
    if (from === to) return;
    const reordered = values();
    if (!reordered) return;
    const [interval] = reordered.splice(from, 1);
    reordered.splice(to, 0, interval);
    if (await onChange({...pattern, intervals: reordered}) && control) {
      const row = rows[to];
      (row[control].disabled ? row.length : row[control]).focus();
    }
  }

  function intervalRow(index, count) {
    const item = el("li", undefined, "yard-distance-interval");
    const handle = el("span", undefined, "yard-distance-drag");
    handle.draggable = true;
    handle.setAttribute("aria-hidden", "true");
    handle.title = "Drag to reorder";
    const actions = el("div", undefined, "yard-distance-actions");
    const makeButton = (icon, label, disabled, handler) => {
      const button = el("button", icon, "secondary");
      button.type = "button";
      button.setAttribute("aria-label", label + " interval " + (index + 1));
      button.title = label;
      button.disabled = disabled;
      button.addEventListener("click", handler);
      return button;
    };
    const up = makeButton("↑", "Move up", index === 0, () => move(index, index - 1, "up"));
    const down = makeButton("↓", "Move down", index === count - 1, () => move(index, index + 1, "down"));
    const remove = makeButton("×", "Remove", count === 1, async () => {
      const next = values();
      if (!next) return;
      next.splice(index, 1);
      if (await onChange({...pattern, intervals: next})) rows[Math.min(index, rows.length - 1)].length.focus();
    });
    actions.append(up, down, remove);
    const controls = {};
    item.append(handle);
    for (const [key, label] of [["length", "Length"], ["rate", "Rate"]]) {
      const input = el("input");
      input.type = "number";
      input.required = true;
      input.step = key === "length" ? "1" : "any";
      if (key === "length") input.min = "1";
      input.setAttribute("aria-label", "Interval " + (index + 1) + " " + key);
      input.addEventListener("input", () => {
        input.removeAttribute("aria-invalid");
        onPreview();
      });
      input.addEventListener("change", async () => {
        const next = values();
        if (next && !await onChange({...pattern, intervals: next})) {
          sync(pattern);
          onPreview();
        }
      });
      const field = el("label", label);
      field.append(input);
      item.append(field);
      controls[key] = input;
    }
    item.append(actions);
    handle.addEventListener("dragstart", event => {
      if (add.matches(":disabled")) {
        event.preventDefault();
        return;
      }
      draggedIndex = index;
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", String(index));
    });
    handle.addEventListener("dragend", () => {
      draggedIndex = null;
      list.querySelector(".is-drop-target")?.classList.remove("is-drop-target");
    });
    item.addEventListener("dragover", event => {
      if (draggedIndex === null || draggedIndex === index || add.matches(":disabled")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      item.classList.add("is-drop-target");
    });
    item.addEventListener("dragleave", event => {
      if (!item.contains(event.relatedTarget)) item.classList.remove("is-drop-target");
    });
    item.addEventListener("drop", event => {
      if (draggedIndex === null || add.matches(":disabled")) return;
      event.preventDefault();
      item.classList.remove("is-drop-target");
      const from = draggedIndex;
      draggedIndex = null;
      void move(from, index);
    });
    return {item, ...controls, up, down};
  }

  function sync(value) {
    pattern = value;
    enabled.checked = pattern?.enabled === true;
    intervals.disabled = !enabled.checked;
    const current = pattern?.intervals ?? [];
    if (rows.length !== current.length) {
      rows = current.map((_, index) => intervalRow(index, current.length));
      list.replaceChildren(...rows.map(row => row.item));
    }
    current.forEach(({length, rate}, index) => {
      rows[index].length.value = length;
      rows[index].rate.value = rate;
      rows[index].length.removeAttribute("aria-invalid");
      rows[index].rate.removeAttribute("aria-invalid");
    });
    feedback.textContent = "";
  }

  enabled.addEventListener("change", async () => {
    const next = {enabled: enabled.checked, intervals: pattern?.intervals ?? [{length: 2, rate: 1}]};
    details.open = next.enabled;
    if (!await onChange(next)) details.open = enabled.checked = pattern?.enabled === true;
  });
  add.addEventListener("click", async () => {
    const next = values();
    if (next && await onChange({...pattern, intervals: [...next, {length: 2, rate: 1}]})) rows.at(-1).length.focus();
  });
  return {element, sync, preview() {
    const draft = pattern?.enabled ? values(false) : null;
    return draft ? {...pattern, intervals: draft} : pattern;
  }};
}

function blockStackingStartEditor(block, axis, onChange) {
  const axisLabel = axis === "row" ? "Row" : "Slot";
  const count = axis === "row" ? block.rows : block.slots;
  const fields = el("fieldset", undefined, "yard-stacking-start-fields");
  fields.append(el("legend", axisLabel));
  const {element: enabledLabel, input: enabled} = stackingStartToggle("Enable");
  fields.append(enabledLabel);
  const position = el("input");
  position.type = "number";
  position.min = "1";
  position.max = String(count);
  position.step = "1";
  position.required = true;
  const half = el("input");
  half.type = "number";
  half.min = "0";
  half.step = "any";
  const options = el("div", undefined, "yard-stacking-start-options");
  for (const [label, input] of [[axisLabel + " number", position], ["Distance for half score", half]]) {
    const field = el("label", label);
    field.append(input);
    options.append(field);
  }
  fields.append(options);
  const effectiveLabel = el("p", undefined, "yard-caption");
  effectiveLabel.setAttribute("aria-live", "polite");
  const feedback = el("p", undefined, "yard-settings-feedback not-ready");
  feedback.setAttribute("role", "status");
  const patternEditor = blockDistancePatternEditor(pattern => commit(pattern), () => graph.update());
  const {stackingStart: graph} = createPlacementGraphs(null, {blockAxis: {axisLabel, count, readPreference() {
    const active = block.stacking_start.effective[axis];
    return active && {...active, distance_pattern: patternEditor.preview()};
  }}});
  fields.append(patternEditor.element, effectiveLabel, feedback, graph.element);

  function sync() {
    const {override, effective, error, half_distance_if_blank} = block.stacking_start;
    const preference = override?.[axis];
    const active = effective[axis];
    enabled.checked = preference?.enabled === true;
    position.value = preference?.position ?? 1;
    half.value = preference?.half_distance ?? "";
    half.placeholder = String(half_distance_if_blank);
    patternEditor.sync(preference?.distance_pattern);
    options.classList.toggle("is-scoring-off", !active);
    effectiveLabel.textContent = active ? "Active preference · " + stackingStartLabel(active) :
      axisLabel + " scoring is off.";
    feedback.textContent = error[axis] ?? "";
    graph.update();
  }

  async function commit(pattern = block.stacking_start.override?.[axis]?.distance_pattern) {
    if (!position.checkValidity()) {
      enabled.checked = block.stacking_start.override?.[axis]?.enabled === true;
      feedback.textContent = "Choose a whole number from 1 to " + position.max + ".";
      return false;
    }
    if (!half.checkValidity() || (half.value && !(half.valueAsNumber > 0))) {
      enabled.checked = block.stacking_start.override?.[axis]?.enabled === true;
      feedback.textContent = "Enter a positive half-score distance or leave it blank to use 2.";
      return false;
    }
    const preference = {axis, position: position.valueAsNumber,
      half_distance: half.value ? half.valueAsNumber : null, enabled: enabled.checked, distance_pattern: pattern};
    let accepted = false;
    await onChange(preference, () => {
      accepted = true;
      sync();
    }, text => {
      enabled.checked = block.stacking_start.override?.[axis]?.enabled === true;
      feedback.textContent = text;
    });
    return accepted;
  }

  for (const input of [enabled, position, half]) input.addEventListener("change", () => commit());
  sync();
  return {fields, graph};
}

function blockMultiplierHeatmap(block) {
  const element = el("div", undefined, "yard-stacking-heatmap");
  const viewport = el("div", undefined, "yard-stacking-heatmap-scroll");
  viewport.tabIndex = 0;
  viewport.setAttribute("role", "region");
  viewport.setAttribute("aria-label", "Score multiplier grid");
  const table = el("table");
  const head = el("thead");
  const headings = el("tr");
  headings.append(el("th", "Row / slot"));
  for (let slot = 1; slot <= block.slots; slot++) {
    const heading = el("th", slot);
    heading.scope = "col";
    headings.append(heading);
  }
  head.append(headings);
  const body = el("tbody");
  const cells = Array.from({length: block.rows}, (_, index) => {
    const row = el("tr");
    const heading = el("th", index + 1);
    heading.scope = "row";
    const rowCells = Array.from({length: block.slots}, () => el("td"));
    row.append(heading, ...rowCells);
    body.append(row);
    return rowCells;
  });
  table.append(el("caption", "Combined score multiplier"), head, body);
  viewport.append(table);
  element.append(viewport, el("p",
    "Row preference × slot preference × block priority. For a 40 ft container, read the slot closest to the preferred slot.",
    "yard-caption"));

  function multipliers(count, preference) {
    return Array.from({length: count}, (_, index) =>
      stackingPreferenceMultiplier(index + 1, preference));
  }

  function update(blockPriority = block.block_priority_multiplier) {
    const {row, slot} = block.stacking_start.effective;
    const rowFactors = multipliers(block.rows, row);
    const slotFactors = multipliers(block.slots, slot);
    cells.forEach((rowCells, rowIndex) => rowCells.forEach((cell, slotIndex) => {
      const value = rowFactors[rowIndex] * slotFactors[slotIndex] * blockPriority;
      const boosted = value > 1;
      const strength = boosted ? 1 - 1 / value : value;
      cell.textContent = value > 0 && value < 0.01 ? "<0.01" : value.toFixed(2);
      cell.title = value.toPrecision(4) + "×";
      cell.style.setProperty("--heatmap-strength", strength * 100 + "%");
      cell.classList.toggle("is-strong", value >= 0.81);
      cell.classList.toggle("is-boosted", boosted);
    }));
  }

  return {element, update};
}

function yardLinearRgb(color) {
  return color.slice(1).match(/../g).map(pair => {
    const channel = parseInt(pair, 16) / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
}

function yardRgbHex(linear, round = Math.round) {
  return "#" + linear.map(channel => {
    const srgb = channel <= 0.0031308 ? 12.92 * channel : 1.055 * channel ** (1 / 2.4) - 0.055;
    return round(srgb * 255).toString(16).padStart(2, "0");
  }).join("");
}

function yardLuminance([red, green, blue]) {
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function pastelYardFill(color, minimumWhite = 0.4) {
  const linear = yardLinearRgb(color);
  const luminance = yardLuminance(linear);
  // A luminance of 0.8 gives the existing red over-capacity text more than 4.5:1 contrast.
  const targetLuminance = 0.8;
  const white = Math.max(minimumWhite, luminance < targetLuminance ? (targetLuminance - luminance) / (1 - luminance) : 0);
  return white === 0 ? color : yardRgbHex(linear.map(channel => channel + (1 - channel) * white), Math.ceil);
}

// Oklab conversion matrices for linear sRGB, using the D65 white point.
function yardOklab([red, green, blue]) {
  const l = Math.cbrt(0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue);
  const m = Math.cbrt(0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue);
  const s = Math.cbrt(0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue);
  return [
    0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s,
  ];
}

function yardOklabToLinearRgb(lightness, a, b) {
  const l = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3;
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
  ];
}

function yardColorDistanceSquared([leftL, leftA, leftB], [rightL, rightA, rightB]) {
  return (leftL - rightL) ** 2 + (leftA - rightA) ** 2 + (leftB - rightB) ** 2;
}

function spacedYardFill(base, used) {
  const spacingTarget = 0.04 ** 2;
  const minLuminance = 4.5 * (yardLuminance(yardLinearRgb("#d00000")) + 0.05) - 0.05;
  const spacing = color => {
    let nearest = Infinity;
    for (const occupied of used.values()) nearest = Math.min(nearest, yardColorDistanceSquared(occupied, color));
    return nearest;
  };
  const origin = yardOklab(yardLinearRgb(base));
  const initialSpacing = spacing(origin);
  if (initialSpacing >= spacingTarget) return base;

  const [lightness, a, b] = origin;
  const hue = Math.atan2(b, a);
  const chroma = Math.hypot(a, b);
  let bestSpaced;
  let smallestChange = Infinity;
  let bestAvailable = used.has(base) ? undefined : base;
  let bestSpacing = initialSpacing;

  for (const hueShift of [0, -12, 12, -24, 24, -36, 36, -48, 48, -60, 60]) {
    const angle = hue + hueShift * Math.PI / 180;
    const hueA = Math.cos(angle);
    const hueB = Math.sin(angle);
    for (let lightnessStep = -4; lightnessStep <= 12; lightnessStep++) {
      const candidateLightness = lightness + lightnessStep * 0.005;
      for (const chromaOffset of [0, -0.01, 0.01, -0.02, 0.02, -0.03, 0.03, 0.04, 0.05, 0.06]) {
        const candidateChroma = chroma + chromaOffset;
        if (candidateChroma < 0) continue;
        const rgb = yardOklabToLinearRgb(candidateLightness, candidateChroma * hueA, candidateChroma * hueB);
        if (rgb.some(channel => channel < 0 || channel > 1)) continue;
        const fill = yardRgbHex(rgb);
        if (used.has(fill)) continue;
        // Measure the rounded color that the browser will actually display.
        const linear = yardLinearRgb(fill);
        if (yardLuminance(linear) < minLuminance) continue;
        const candidate = yardOklab(linear);
        const candidateSpacing = spacing(candidate);
        const change = yardColorDistanceSquared(origin, candidate);
        if (candidateSpacing >= spacingTarget && change < smallestChange) {
          bestSpaced = fill;
          smallestChange = change;
        }
        if (candidateSpacing > bestSpacing) {
          bestAvailable = fill;
          bestSpacing = candidateSpacing;
        }
      }
    }
    if (hueShift === 0 && smallestChange <= spacingTarget) return bestSpaced;
  }
  return bestSpaced ?? bestAvailable;
}

function yardParameterColors(branch, branches) {
  const current = new Map();
  const sources = new Map();
  const missing = new Set();
  const otherBranches = branches.filter(item => item.branch_code !== branch.branch_code);
  for (const item of [branch, ...otherBranches]) {
    for (const [id, parameter] of Object.entries(item.yard_map?.parameters ?? {})) {
      let fill = (parameter.param_color ?? "").trim().toLowerCase();
      if (/^#[0-9a-f]{3}$/.test(fill)) fill = fill.replace(/([0-9a-f])/g, "$1$1");
      if (/^#[0-9a-f]{6}$/.test(fill)) {
        if (!sources.has(fill) || id < sources.get(fill)) sources.set(fill, id);
      } else {
        fill = "";
        missing.add(id);
      }
      if (item === branch) current.set(id, fill);
    }
  }

  let generated = 0;
  const used = new Map();
  function reserveColor(preferred) {
    let fill = preferred ? spacedYardFill(preferred, used) : undefined;
    while (!fill) {
      // An odd step visits every 24-bit RGB value before repeating.
      const rgb = Math.imul(++generated, 0x9e3779) & 0xffffff;
      fill = spacedYardFill(pastelYardFill("#" + rgb.toString(16).padStart(6, "0")), used);
    }
    used.set(fill, yardOklab(yardLinearRgb(fill)));
    return fill;
  }

  const explicit = new Map();
  // Assign the full branch set in a stable order so switching views preserves its colors.
  for (const [source] of [...sources].sort(([a, idA], [b, idB]) => idA.localeCompare(idB) || a.localeCompare(b))) {
    explicit.set(source, reserveColor(pastelYardFill(source)));
  }
  const palette = ["#dceafa", "#eee4fa", "#d9efe6", "#f4e2e1", "#d9eef3", "#f6e6cc",
    "#e9ead4", "#f5e0ef", "#dfe9ff"].map(fill => pastelYardFill(fill, 0));
  const available = [...new Set(palette)].filter(fill => !used.has(fill));
  const fallbacks = new Map();
  for (const id of [...missing].sort()) {
    fallbacks.set(id, reserveColor(available.shift()));
  }

  return new Map(Array.from(current, ([id, source]) => [id, explicit.get(source) ?? fallbacks.get(id)]));
}

let yardMapCount = 0;

function createYardMap(branch, branches = [branch], mapOptions = {}) {
  if (!branch.yard_map?.blocks?.length) return null;
  const containerDetailsId = "yard-container-details-" + ++yardMapCount;
  const shiftPlanId = "yard-shift-plan-" + yardMapCount;
  const colors = yardParameterColors(branch, branches);
  function occupancyColor(rate) {
    const red = Math.round(185 * Math.max(0, Math.min(rate, 1)));
    return "rgb(" + red + ", 0, 0)";
  }

  const root = el("div", undefined, "yard-view");
  const header = el("div", undefined, "yard-view-heading");
  header.append(el("h3", "Yard map"));
  const body = el("div", undefined, "yard-view-layout");
  root.append(header, body);
  const borderControls = new Map();
  const accessSides = [["above", "Above"], ["below", "Below"], ["left", "Left"], ["right", "Right"]];
  const blockSettingsStatus = el("p", undefined, "yard-caption yard-block-settings-status");
  blockSettingsStatus.setAttribute("role", "status");
  blockSettingsStatus.hidden = true;
  header.append(blockSettingsStatus);
  let blockSettingsEditable = Boolean(mapOptions.editable);
  let blockSettingsPending = false;
  let activeSettings;
  function settingsChanged(block) {
    const start = block.stacking_start?.override;
    const savedStart = block.saved_stacking_start;
    return block.block_priority_multiplier !== block.saved_block_priority_multiplier ||
      accessSides.some(([side]) => block.border_access[side] !== block.saved_border_access[side]) ||
      stackingStartAxes.some(axis => {
        const current = start?.[axis];
        const saved = savedStart?.[axis];
        return current?.position !== saved?.position || current?.half_distance !== saved?.half_distance ||
          current?.enabled !== saved?.enabled ||
          JSON.stringify(current?.distance_pattern) !== JSON.stringify(saved?.distance_pattern);
      });
  }
  function syncBlockSettingsControls() {
    for (const controls of borderControls.values()) controls.forEach(control => control.setLocked());
    activeSettings?.sync();
  }
  function reportBlockSettings(text, error = false) {
    blockSettingsStatus.textContent = text;
    blockSettingsStatus.hidden = !text;
    blockSettingsStatus.classList.toggle("not-ready", error);
  }
  function showUnsavedBlockSettings() {
    const codes = branch.yard_map.blocks.filter(settingsChanged).map(block => block.code)
      .sort((first, second) => first.localeCompare(second, "en", {numeric: true}));
    const names = new Intl.ListFormat("en", {style: "long", type: "conjunction"}).format(codes);
    reportBlockSettings(codes.length ? (codes.length === 1 ? "Block " : "Blocks ") + names +
      (codes.length === 1 ? " has" : " have") + " unsaved settings." : "");
  }
  function button(label, className) {
    const control = el("button", undefined, className);
    control.type = "button";
    control.setAttribute("aria-label", label);
    return control;
  }

  async function changeBlockSettings(change, report = reportBlockSettings) {
    if (blockSettingsPending || busy) return;
    blockSettingsPending = true;
    syncBlockSettingsControls();
    try {
      await action(async () => {
        await change();
        showUnsavedBlockSettings();
      }, report);
    } finally {
      blockSettingsPending = false;
      syncBlockSettingsControls();
    }
  }

  function borderSwitch(block, side, label, positioned = false) {
    const toggle = button("Block " + block.code + " " + side + " border access",
      "yard-access-switch" + (positioned ? " yard-access-" + side : ""));
    toggle.setAttribute("role", "switch");
    const direction = el("span", label, "yard-access-direction");
    if (positioned) {
      const lock = el("span", undefined, "yard-access-lock");
      lock.setAttribute("aria-hidden", "true");
      direction.append(lock);
    }
    function paint() {
      const open = block.border_access[side];
      toggle.setAttribute("aria-checked", String(open));
      toggle.replaceChildren(direction, el("strong", open ? "Open" : "Closed"));
      const use = side === "above" || side === "below" ? "ground equipment entry and exterior working space" :
        "ground equipment entry and, when 20 ft side access is enabled, exterior reach stacker working space";
      toggle.title = label + " border is " + (open ? "open" : "closed") + " for " + use + ".";
    }
    function setLocked() {
      toggle.disabled = !blockSettingsEditable || blockSettingsPending;
      toggle.dataset.accessLocked = String(!blockSettingsEditable);
      if (blockSettingsEditable) toggle.removeAttribute("aria-description");
      else toggle.setAttribute("aria-description", "Block access is locked.");
    }
    toggle.addEventListener("click", () => {
      if (!blockSettingsEditable) return;
      return changeBlockSettings(async () => {
        const next = !block.border_access[side];
        const updated = await mapOptions.onChange(block, side, next);
        invalidateShiftPlan();
        block.border_access[side] = next;
        updateBlockDeadSpace(views.find(view => view.block === block), updated?.[block.id]?.dead_space);
        borderControls.get(block.id).forEach(control => control.paint());
        activeSettings?.paintBorders();
        if (selection?.view.block === block && inspectedContainerId) selectStack(selection.view, selection.index);
      }, activeSettings?.report);
    });
    paint();
    return {toggle, paint, setLocked};
  }

  function openBlockSettings(block) {
    const title = "Block " + block.code + " settings";
    const dialog = el("dialog", undefined, "yard-block-settings");
    dialog.setAttribute("aria-label", title);
    const lock = el("p", undefined, "yard-caption yard-block-settings-lock-notice");
    lock.tabIndex = -1;
    lock.autofocus = !blockSettingsEditable;
    const lockIcon = el("span", undefined, "yard-access-lock");
    lockIcon.setAttribute("aria-hidden", "true");
    lock.append(lockIcon, el("span", "Block settings are locked for this run. Generate a fresh preview to edit them."));
    const settingsFields = el("fieldset", undefined, "yard-block-settings-fields");
    settingsFields.setAttribute("aria-label", "Block settings controls");
    const borders = el("fieldset", undefined, "yard-settings-borders");
    borders.append(el("legend", "Border access"));
    const switches = accessSides.map(([side, label]) => borderSwitch(block, side, label));
    borders.append(...switches.map(control => control.toggle));
    const status = el("p", undefined, "yard-settings-feedback");
    status.setAttribute("role", "status");
    const close = button("Close", "secondary");
    close.textContent = "Close";
    const save = button("Save block settings", "yard-block-save");
    save.textContent = "Save block settings";
    const actions = el("div", undefined, "actions");
    actions.append(close, save);
    let closeWhenReady = false;
    const report = (text, error = false) => {
      if (error) closeWhenReady = false;
      status.textContent = text;
      status.classList.toggle("not-ready", error);
    };
    const priority = el("input");
    priority.type = "number";
    priority.min = "0";
    priority.step = "0.1";
    priority.required = true;
    priority.value = block.block_priority_multiplier;
    priority.disabled = !mapOptions.onPriorityMultiplier;
    const priorityLabel = el("label", "Block priority multiplier");
    priorityLabel.append(priority);
    const priorityWarning = el("p", undefined, "yard-settings-priority-warning severity-warning");
    priorityWarning.setAttribute("role", "status");
    const prioritySettings = el("div", undefined, "yard-settings-priority");
    prioritySettings.append(priorityLabel, el("p",
      "The default is 1. Lower values reduce priority and higher values increase it.", "yard-caption"), priorityWarning);
    function previewPriority() {
      const value = priority.valueAsNumber;
      priorityWarning.textContent = value === 0 ?
        "A multiplier of 0 puts this block at the lowest possible priority." : "";
      heatmap?.update(Number.isFinite(value) && value >= 0 ? value : block.block_priority_multiplier);
    }
    priority.addEventListener("input", previewPriority);
    priority.addEventListener("change", async () => {
      if (!blockSettingsEditable || !mapOptions.onPriorityMultiplier) return;
      const multiplier = priority.valueAsNumber;
      if (!Number.isFinite(multiplier) || multiplier < 0) {
        priority.value = block.block_priority_multiplier;
        previewPriority();
        report("Enter a block priority multiplier of 0 or more.", true);
        return;
      }
      report("");
      if (multiplier === block.block_priority_multiplier) return;
      await changeBlockSettings(async () => {
        block.block_priority_multiplier = await mapOptions.onPriorityMultiplier(block, multiplier);
        invalidateShiftPlan();
      }, report);
      priority.value = block.block_priority_multiplier;
      previewPriority();
    });
    const updateStart = (preference, sync, reportError) => {
      if (!blockSettingsEditable || !mapOptions.onStackingStart) return;
      return changeBlockSettings(async () => {
        block.stacking_start = await mapOptions.onStackingStart(block, preference);
        invalidateShiftPlan();
        sync();
        heatmap.update();
      }, text => {
        closeWhenReady = false;
        reportError(text);
      });
    };
    const starts = block.stacking_start ? stackingStartAxes.map(axis => blockStackingStartEditor(block, axis, updateStart)) : [];
    const heatmap = starts.length ? blockMultiplierHeatmap(block) : null;
    previewPriority();
    settingsFields.append(borders, prioritySettings);
    if (heatmap) {
      const preferences = el("fieldset", undefined, "yard-stacking-starts");
      preferences.disabled = !mapOptions.onStackingStart;
      preferences.append(el("legend", "Start stacking from"), ...starts.map(start => start.fields));
      settingsFields.append(preferences);
    }
    dialog.append(el("h4", title), lock, settingsFields);
    if (heatmap) dialog.append(heatmap.element);
    dialog.append(status, actions);
    activeSettings = {report, paintBorders: () => switches.forEach(control => control.paint()), sync() {
      if (closeWhenReady && !blockSettingsPending) {
        dialog.close();
        return;
      }
      lock.hidden = blockSettingsEditable;
      settingsFields.classList.toggle("is-run-locked", !blockSettingsEditable);
      settingsFields.disabled = !blockSettingsEditable || blockSettingsPending;
      const canSave = mapOptions.onSave && settingsChanged(block);
      save.disabled = blockSettingsPending || !canSave;
      save.dataset.accessLocked = String(!canSave);
      save.title = canSave ? (globalThis.stackingStandalone ? "Save settings in this browser." : "Save to the project CSV.") :
        "No block settings changes to save.";
    }};
    close.addEventListener("click", () => dialog.close());
    function isBackdrop(event) {
      if (event.target !== dialog) return false;
      const {left, right, top, bottom} = dialog.getBoundingClientRect();
      return event.clientX < left || event.clientX >= right || event.clientY < top || event.clientY >= bottom;
    }
    let pressedBackdrop = false;
    dialog.addEventListener("pointerdown", event => { pressedBackdrop = isBackdrop(event); });
    dialog.addEventListener("click", event => {
      if (pressedBackdrop && isBackdrop(event)) {
        closeWhenReady = true;
        if (!blockSettingsPending) dialog.close();
      }
      pressedBackdrop = false;
    });
    dialog.addEventListener("cancel", event => { if (blockSettingsPending) event.preventDefault(); });
    dialog.addEventListener("close", () => {
      starts.forEach(start => start.graph.disconnect());
      dialog.remove();
      activeSettings = undefined;
    });
    save.addEventListener("click", () => changeBlockSettings(async () => {
      await mapOptions.onSave(block);
      block.saved_border_access = {...block.border_access};
      block.saved_stacking_start = block.stacking_start?.override ?? null;
      block.saved_block_priority_multiplier = block.block_priority_multiplier;
      report("Saved settings for block " + block.code + ".");
    }, report));
    root.append(dialog);
    activeSettings.sync();
    dialog.showModal();
  }

  function paint(mark, ids) {
    const fills = ids.map(id => colors.get(id)).filter(Boolean);
    mark.style.setProperty("--yard-fill", fills[0] ?? "");
    if (fills.length > 1) {
      const stops = fills.map((fill, index) =>
        fill + " " + (100 * index / fills.length) + "% " + (100 * (index + 1) / fills.length) + "%");
      mark.style.backgroundImage = "linear-gradient(90deg," + stops.join(",") + ")";
    } else {
      mark.style.backgroundImage = "";
    }
  }

  const two = number => String(number).padStart(2, "0");
  const branchLabel = branch => branch.branch_code + (branch.branch_name ? " · " + branch.branch_name : "");
  const parameterLabel = (id, parameter) => "P" + id + (parameter?.name ? " · " + parameter.name : "");
  const slotLabel = (stack, partner) => partner ?
    "Slots " + two(partner.slot) + "–" + two(stack.slot) : "Slot " + two(stack.slot);
  const assignedParameters = (stack, partner) => partner ?
    [...new Set([...partner.parameters, ...stack.parameters])] : stack.parameters;

  const stackActions = el("div", undefined, "yard-stack-actions");
  const addDummy = el("button", "Add dummy container", "secondary");
  addDummy.type = "button";
  const dummySize = el("select");
  dummySize.setAttribute("aria-label", "Dummy container size");
  for (const size of ["20", "40"]) {
    const option = el("option", size + " ft");
    option.value = size;
    dummySize.append(option);
  }
  const dummyAdd = el("div", undefined, "actions yard-dummy-add");
  dummyAdd.append(addDummy, dummySize);
  const dummyAvailability = el("small", undefined, "yard-caption");
  dummyAvailability.setAttribute("aria-live", "polite");
  dummyAvailability.hidden = true;
  const removeTop = el("button", "Remove top container", "secondary");
  removeTop.type = "button";
  const removeSlot = el("button", "Remove slot", "secondary");
  removeSlot.type = "button";
  const stackStatus = el("p", undefined, "yard-caption");
  stackStatus.setAttribute("role", "status");
  stackStatus.hidden = true;
  if (mapOptions.onAddDummy) stackActions.append(dummyAdd, dummyAvailability);
  if (mapOptions.onRemoveTop) stackActions.append(removeTop);
  if (mapOptions.onRemoveSlot) stackActions.append(removeSlot);
  stackActions.append(stackStatus);

  function reportStackEdit(text, error = false) {
    stackStatus.textContent = text;
    stackStatus.hidden = !text;
    stackStatus.classList.toggle("not-ready", error);
  }

  async function editSelectedStack(control, edit, message) {
    const restoreFocus = document.activeElement === control;
    await action(async () => {
      const {placement: placed, row: queuedRow} = await edit();
      applyPlacement(placed);
      if (mapOptions.onStackEdit) await mapOptions.onStackEdit(queuedRow);
      else refreshSelection();
      const slots = placed.stacks.length === 2 ?
        "Slots " + two(placed.slot - 1) + "–" + two(placed.slot) : "Slot " + two(placed.slot);
      const tier = placed.tier == null ? "" : " · Tier " + placed.tier;
      reportStackEdit(message + " · " + placed.block + " · Row " + two(placed.row) + " · " + slots + tier);
    }, reportStackEdit);
    if (restoreFocus && root.isConnected) {
      const target = control.disabled || !control.isConnected ? selectedTile() : control;
      target.focus({preventScroll: true});
    }
  }

  addDummy.addEventListener("click", () => {
    if (blockSettingsPending || busy || addDummy.disabled) return;
    return editSelectedStack(addDummy, () => mapOptions.onAddDummy({
      ...selectedLocation(), size: dummySize.value
    }), "Dummy added");
  });
  dummySize.addEventListener("change", () => {
    const {view, index} = selection;
    reportStackEdit("");
    syncDummyAction(view.block, view.block.stacks[index]);
  });
  removeTop.addEventListener("click", () => {
    if (blockSettingsPending || busy || removeTop.disabled) return;
    const {view, index} = selection;
    const top = view.block.stacks[index].tiers.at(-1);
    if (!top) return;
    const label = top.dummy ? (top.size === "40" ? "40 ft dummy container" : "dummy container") : top.container_id;
    if (!window.confirm("Remove " + label + " from tier " + top.tier + " in this yard preview?")) return;
    return editSelectedStack(removeTop, () => mapOptions.onRemoveTop({
      ...selectedLocation(), tier: top.tier, container_id: top.container_id ?? null
    }), "Removed " + label);
  });
  removeSlot.addEventListener("click", () => {
    if (blockSettingsPending || busy || removeSlot.disabled) return;
    const location = selectedLocation();
    if (!window.confirm("Remove " + location.block + " · Row " + two(location.row) + " · Slot " +
      two(location.slot) + " from this yard preview?")) return;
    return editSelectedStack(removeSlot, () => mapOptions.onRemoveSlot(location), "Slot removed");
  });

  function syncDummyAction(block, stack) {
    const top = stack.tiers.at(-1);
    const height = top?.tier ?? 0;
    let reason = "";
    if (stack.removed) reason = "This stack is removed.";
    else if (height >= stack.capacity) reason = "There is no tier available above this stack.";
    else if (dummySize.value === "40") {
      const partnerSlot = stack.slot % 2 ? stack.slot + 1 : stack.slot - 1;
      const partner = partnerSlot <= block.slots ? block.stacks[(stack.row - 1) * block.slots + partnerSlot - 1] : null;
      if (!partner || partner.removed) reason = "Select a complete, active slot pair.";
      else if ((partner.tiers.at(-1)?.tier ?? 0) !== height) reason = "Both slots need the same stack height.";
      else if (height >= partner.capacity) reason = "The paired slot has no tier available above it.";
    } else if (top?.size === "40") reason = "A 20 ft dummy cannot be added above a 40 ft container.";
    addDummy.disabled = Boolean(reason);
    addDummy.dataset.accessLocked = String(addDummy.disabled);
    addDummy.title = reason;
    dummyAvailability.textContent = reason;
    dummyAvailability.hidden = !reason;
  }

  function appendStackActions(panel, block, stack) {
    if (!mapOptions.onAddDummy && !mapOptions.onRemoveTop && !mapOptions.onRemoveSlot) return;
    syncDummyAction(block, stack);
    removeTop.disabled = !stack.tiers.length;
    removeTop.dataset.accessLocked = String(removeTop.disabled);
    removeSlot.disabled = stack.removed || stack.tiers.length > 0;
    removeSlot.dataset.accessLocked = String(removeSlot.disabled);
    removeSlot.title = stack.removed ? "This slot is already removed." :
      stack.tiers.length ? "Only an empty stack can be removed." : "";
    panel.append(stackActions);
  }

  function renderTierContainerDetails(details, block, stack, tier) {
    const slots = tier.size === "40" ? "Slots " + two(tier.anchor_slot - 1) + "–" + two(tier.anchor_slot) :
      slotLabel(stack);
    const location = [branch.branch_code, block.code, "Row " + two(stack.row), slots, "Tier " + tier.tier].join(" · ");
    const access = el("span", mapOptions.getPickupAccess ? "Checking…" : "Unavailable");
    access.setAttribute("role", "status");
    details.replaceChildren(el("h4", "Container details · " + tier.container_id),
      containerDetailList(tier, [["Location", location], ["Pickup access", access]]));
    const detailActions = el("div", undefined, "actions yard-tier-actions");
    const queueMove = mapOptions.onQueueMove ? el("button", "Queue move container", "secondary yard-tier-queue-move") : null;
    if (queueMove) {
      queueMove.type = "button";
      queueMove.disabled = true;
      queueMove.dataset.accessLocked = "true";
      queueMove.addEventListener("click", () => {
        if (blockSettingsPending || busy || queueMove.disabled) return;
        return editSelectedStack(queueMove, () => mapOptions.onQueueMove({
          block: block.code, row: stack.row, slot: stack.slot, tier: tier.tier, container_id: tier.container_id
        }), tier.container_id + " moved to the front of the inbound queue");
      });
      detailActions.append(queueMove);
    }
    if (mapOptions.getPickupAccess) {
      mapOptions.getPickupAccess(tier.container_id).then(({accessible}) => {
        access.textContent = accessible ? "Accessible" : "Not accessible";
        if (queueMove) {
          queueMove.disabled = !accessible;
          queueMove.dataset.accessLocked = String(!accessible);
        }
      }).catch(() => {
        access.textContent = "Unavailable";
      });
    }
    if (mapOptions.getShiftClearance) {
      const planButton = button("Add to shift plan", "secondary yard-tier-shift-plan");
      planButton.textContent = "Add to shift plan";
      planButton.setAttribute("aria-controls", shiftPlanId);
      planButton.disabled = shiftBusy || shiftTargets.some(target => target.container_id === tier.container_id);
      planButton.addEventListener("click", () => {
        addShiftTarget(tier.container_id, tier.size,
          {block: block.code, row: stack.row, slot: tier.anchor_slot ?? stack.slot, tier: tier.tier});
      });
      detailActions.append(planButton);
    }
    const openTrace = mapOptions.traceAction?.(tier.container_id);
    if (openTrace) {
      const traceButton = button("View trace for " + tier.container_id, "secondary yard-tier-trace");
      traceButton.textContent = "View trace";
      traceButton.addEventListener("click", openTrace);
      detailActions.append(traceButton);
    }
    if (detailActions.childElementCount) details.append(detailActions);
  }

  function renderInspector(panel, block, stack, partner, selectedStack, placed, traceEntries) {
    const heading = el("div", undefined, "yard-inspector-heading");
    const extra = stack.buffer ? 0 : Math.max(0, stack.tiers.length - stack.capacity);
    const occupancy = el("span", stack.buffer ? stack.tiers.length + " occupied · No tier limit" :
      stack.removed ? "Removed · " + stack.tiers.length + " occupied" :
      stack.tiers.length + " of " + stack.capacity + " occupied", "yard-occupancy");
    occupancy.classList.toggle("yard-overcapacity", extra > 0);
    heading.append(el("h4", "Stack details"), occupancy);
    const rowLabel = stack.buffer ? "Temporary buffer" : "Row " + two(stack.row);
    panel.replaceChildren(heading, el("p", block.code + " · " + rowLabel + " · " +
      slotLabel(stack, partner), "yard-caption"));
    if (placed) {
      panel.append(el("p", "Just placed " + placed.container_id + " at tier " + placed.tier, "yard-placement-note"));
    }
    if (traceEntries) {
      panel.append(el("h4", "Assignment trace"));
      for (const {description, breakdown} of traceEntries) {
        panel.append(el("p", description, "yard-trace-detail"));
        if (breakdown) panel.append(heuristicTable(breakdown));
      }
    }
    if (stack.anomaly) panel.append(el("p", "Tier gap below an occupied position.", "yard-gap-note"));
    if (extra) panel.append(el("p", "Over capacity by " + extra + (extra === 1 ? " tier." : " tiers."),
      "yard-overcapacity"));
    const footprint = stack.tiers.find(tier => tier.size === "40");
    if (partner) panel.append(el("p", "40 ft stack · Selected slot " + two(selectedStack.slot), "yard-caption"));
    else if (footprint) panel.append(el("p", "40 ft footprint · Slots " +
      two(footprint.anchor_slot - 1) + "-" + two(footprint.anchor_slot), "yard-caption"));

    panel.append(el("h4", "Assigned parameters"));
    const assigned = assignedParameters(stack, partner);
    if (!assigned.length) panel.append(el("p", "No parameter assigned.", "yard-caption"));
    for (const id of assigned) {
      const parameter = parameters[id];
      const detail = el("details", undefined, "yard-parameter");
      detail.open = assigned.length === 1;
      const inAnchor = stack.parameters.includes(id);
      const suffix = partner && inAnchor !== partner.parameters.includes(id) ?
        " · Slot " + two(inAnchor ? stack.slot : partner.slot) : "";
      const summary = el("summary", parameterLabel(id, parameter) + suffix);
      paint(summary, [id]);
      const rules = el("ul");
      for (const criterion of parameter?.criteria ?? []) {
        const points = parameter.and_score == null ? " · " + criterion.points + " pts" : "";
        rules.append(el("li", criterion.label + " · " + criterion.value + points));
      }
      if (parameter?.and_score != null) rules.append(el("li", "All criteria match · " + parameter.and_score + " pts"));
      if (!rules.children.length) rules.append(el("li", "No criteria recorded."));
      detail.append(summary, rules);
      panel.append(detail);
    }
    if (stack.removed && !stack.tiers.length) {
      appendStackActions(panel, block, selectedStack);
      return;
    }

    panel.append(el("h4", "Tier contents"));
    const tiers = new Map(stack.tiers.map(tier => [tier.tier, tier]));
    if (stack.preview) tiers.set(stack.preview.tier, stack.preview);
    const highestTier = stack.tiers.reduce((highest, tier) => Math.max(highest, tier.tier),
      stack.preview?.tier ?? stack.capacity ?? 0);
    const details = el("div", undefined, "yard-container-details");
    details.id = containerDetailsId;
    details.setAttribute("role", "region");
    details.setAttribute("aria-label", "Yard container details");
    const containerButtons = new Map();
    function showContainer(tier) {
      containerButtons.get(inspectedContainerId)?.setAttribute("aria-expanded", "false");
      inspectedContainerId = tier?.container_id;
      details.hidden = !tier;
      if (!tier) {
        details.replaceChildren();
        return;
      }
      containerButtons.get(inspectedContainerId).setAttribute("aria-expanded", "true");
      renderTierContainerDetails(details, block, stack, tier);
    }

    const rows = [];
    for (let number = highestTier; number >= 1; number--) {
      const tier = tiers.get(number);
      if (!tier?.container_id) {
        rows.push([number, tier ? "Dummy container" : "Empty", tier?.size === "40" ? "40 ft" : "—",
          "—", "—", "—", "—"]);
        continue;
      }
      let container = tier.container_id + (tier === stack.preview ? " (proposed)" : "");
      if (!stack.buffer) {
        const inspect = el("button", tier.container_id, "yard-tier-select");
        inspect.type = "button";
        inspect.setAttribute("aria-controls", containerDetailsId);
        inspect.setAttribute("aria-expanded", "false");
        inspect.addEventListener("click", () => showContainer(inspectedContainerId === tier.container_id ? null : tier));
        containerButtons.set(tier.container_id, inspect);
        container = inspect;
      }
      rows.push([
        number, container, tier.size + " ft", {F: "Full", E: "Empty"}[tier.fill] ?? tier.fill,
        tier.operation || "-", tier.grade ?? "-", tier.weight == null ? "-" : tier.weight.toLocaleString(),
      ]);
    }
    const contents = table(["Tier", "Container", "Size", "Fill", "Op.", "Grade", "Weight"], rows);
    contents.classList.add("yard-tier-table");
    if (placed) contents.querySelectorAll("tbody tr")[highestTier - placed.tier].classList.add("yard-placed-tier");
    panel.append(contents);
    if (!stack.buffer) {
      showContainer(stack.tiers.find(tier => tier.container_id && tier.container_id === inspectedContainerId));
      panel.append(details);
    }
    if ([...tiers.values()].some(tier => tier.weight != null)) {
      panel.append(el("p", "Weight values use the source units.", "yard-caption"));
    }
    if (!stack.buffer) appendStackActions(panel, block, selectedStack);
  }

  const {blocks, parameters, ground_equipment_codes: groundEquipment = []} = branch.yard_map;
  const canRelocateRTG = globalThis.relocateStackingEquipment && blocks.some(block => block.rtg_code);
  const {rectangles, width, height} = layoutYardBlocks(blocks, block =>
    Boolean(mapOptions.onStageShiftPlan && (block.rtg_code || groundEquipment.length || canRelocateRTG)));
  const mapPanel = el("div", undefined, "yard-panel");
  const toolbar = el("div", undefined, "yard-map-toolbar");
  const legend = el("div", undefined, "yard-legend");
  legend.setAttribute("aria-label", "Map legend");
  const controls = el("div", undefined, "yard-map-controls");
  const zoomOut = button("Zoom out", "yard-map-zoom-button");
  zoomOut.textContent = "−";
  const zoomSlider = el("input", undefined, "yard-map-zoom-slider");
  zoomSlider.type = "range";
  zoomSlider.max = "200";
  zoomSlider.step = "any";
  zoomSlider.setAttribute("aria-label", "Yard map zoom");
  const zoomIn = button("Zoom in", "yard-map-zoom-button");
  zoomIn.textContent = "+";
  const zoomLevel = el("output", undefined, "yard-map-zoom-level");
  zoomLevel.setAttribute("aria-live", "off");
  controls.append(zoomOut, zoomSlider, zoomIn, zoomLevel,
    el("span", "Alt + scroll to zoom", "yard-map-zoom-hint"));
  toolbar.append(legend, controls);
  const traceKey = el("div", undefined, "yard-trace-key");
  traceKey.hidden = true;

  const viewport = el("div", undefined, "yard-map-scroll");
  viewport.setAttribute("role", "region");
  viewport.setAttribute("aria-label", "Top-down yard map");
  viewport.tabIndex = 0;
  viewport.style.setProperty("--yard-map-height", height + 2 + "px");
  const extent = el("div", undefined, "yard-map-extent");
  const stage = el("div", undefined, "yard-map-stage");
  stage.style.width = width + "px";
  stage.style.height = height + "px";
  extent.append(stage);
  viewport.append(extent);
  const shiftPlanPanel = el("div", undefined, "yard-shift-plan");
  shiftPlanPanel.id = shiftPlanId;
  shiftPlanPanel.hidden = !mapOptions.getShiftClearance;
  shiftPlanPanel.setAttribute("role", "region");
  shiftPlanPanel.setAttribute("aria-labelledby", shiftPlanId + "-title");
  const shiftHeading = el("h4", "Shift plan");
  shiftHeading.id = shiftPlanId + "-title";
  shiftHeading.tabIndex = -1;
  const shiftClose = button("Clear shift plan", "secondary");
  shiftClose.textContent = "Clear plan";
  shiftClose.addEventListener("click", () => {
    shiftTargets.length = 0;
    invalidateShiftPlan();
    (inspector.querySelector(".yard-tier-shift-plan") ?? viewport).focus();
  });
  const shiftAction = el("button", "Start planning", "yard-shift-primary");
  shiftAction.type = "button";
  shiftAction.addEventListener("click", () => {
    if (canStageShift()) stageShiftPlan();
    else startShiftClearance();
  });
  const shiftTargets = mapOptions.shiftTargets ?? [];
  const allowMultipleShifts = mapOptions.allowMultipleShifts === true;
  const waitingForShift = () => !allowMultipleShifts && mapOptions.hasPendingShift?.();
  const shiftActions = el("div", undefined, "actions yard-shift-header-actions");
  shiftActions.append(shiftAction, shiftClose);
  const shiftHeader = el("div", undefined, "yard-view-heading");
  shiftHeader.append(shiftHeading, shiftActions);
  const idleShiftStatus = "Select a container and choose Add to shift plan.";
  const shiftStatus = el("p", idleShiftStatus, "yard-caption");
  shiftStatus.setAttribute("role", "status");
  const shiftContents = el("div");
  const shiftQueue = el("ol", undefined, "yard-shift-queue");
  shiftQueue.setAttribute("aria-label", allowMultipleShifts ? "Shift targets" : "Shift target");
  shiftPlanPanel.append(shiftHeader, shiftQueue, shiftStatus, shiftContents);
  mapPanel.append(toolbar, traceKey, viewport, shiftPlanPanel);
  const inspector = el("div", undefined, "yard-panel yard-inspector");
  inspector.setAttribute("aria-live", "polite");
  body.append(mapPanel, inspector);

  for (const [id, parameter] of Object.entries(parameters)) {
    const swatch = el("span", undefined, "yard-swatch");
    paint(swatch, [id]);
    const item = el("div");
    item.append(swatch, el("span", parameterLabel(id, parameter)));
    legend.append(item);
  }
  for (const [label, style, mark] of [
    ["Unassigned", "yard-swatch"], ["Removed slot", "yard-swatch yard-removed"],
    ["Open tier gap", "yard-gap", "!"],
  ]) {
    const item = el("div");
    item.append(el("span", mark, style), el("span", label));
    legend.append(item);
  }

  let selection;
  let inspectedContainerId;
  let placement;
  let shiftPlan;
  let shiftBusy = false;
  const marked = new Set();
  const traceTiles = new Map();
  const shiftMarkers = [];
  const moveSourceMarkers = [];

  function clearShiftMarkers(markers = shiftMarkers) {
    for (const {tile, marker} of markers) {
      marker.remove();
      if (!tile.querySelector(".yard-shift-marker")) tile.classList.remove("yard-shift-highlighted");
    }
    markers.length = 0;
  }

  function invalidateShiftPlan() {
    shiftPlan = null;
    shiftBusy = false;
    shiftStatus.textContent = waitingForShift() ? "Finish the staged shift before planning another." :
      shiftTargets.length ? "Choose Start planning to calculate the lift order." : idleShiftStatus;
    shiftContents.replaceChildren();
    clearShiftMarkers();
    renderShiftQueue();
  }

  function refreshShiftTargets() {
    if (!shiftTargets.length) return;
    const locations = new Map();
    for (const block of blocks) {
      for (const stack of block.stacks) {
        for (const tier of stack.tiers) {
          if (tier.container_id) locations.set(tier.container_id, {
            block: block.code, row: stack.row, slot: tier.anchor_slot ?? stack.slot, tier: tier.tier,
          });
        }
      }
    }
    for (let index = shiftTargets.length - 1; index >= 0; index--) {
      const target = shiftTargets[index];
      const current = locations.get(target.container_id);
      if (current) target.source = current;
      else shiftTargets.splice(index, 1);
    }
  }

  function shiftLocationLabel(location, size) {
    const slots = size === "40" ? "Slots " + two(location.slot - 1) + "–" + two(location.slot) :
      "Slot " + two(location.slot);
    return "Block " + location.block + " · Row " + two(location.row) + " · " + slots + " · Tier " + location.tier;
  }

  function markShiftLocation(location, size, kind, label, markers = shiftMarkers) {
    if (location.buffer) return null;
    const view = views.find(({block}) => block.code === location.block);
    const index = (location.row - 1) * view.block.slots + location.slot - 1;
    const tile = view.tiles[index];
    const marker = el("span", undefined, "yard-shift-marker yard-shift-" + kind);
    marker.setAttribute("aria-hidden", "true");
    marker.append(el("span", label));
    if (size === "40" && tile !== view.tiles[index - 1]) marker.classList.add("yard-shift-pair");
    if (size === "20") {
      if (tile === view.tiles[index + 1]) marker.classList.add("yard-shift-left-half");
      if (tile === view.tiles[index - 1]) marker.classList.add("yard-shift-right-half");
    }
    tile.classList.add("yard-shift-highlighted");
    tile.append(marker);
    markers.push({tile, marker});
    return {view, anchor: index};
  }

  function canStageShift() {
    return Boolean(mapOptions.onStageShiftPlan && shiftPlan?.clearance?.plan_id);
  }

  function renderShiftQueue() {
    const label = canStageShift() ? "Stage shift plan" : "Start planning";
    if (shiftAction.textContent !== label) shiftAction.textContent = label;
    shiftAction.disabled = shiftBusy || waitingForShift() || !shiftTargets.length;
    shiftAction.dataset.accessLocked = String(shiftAction.disabled);
    shiftClose.hidden = !shiftTargets.length;
    const trigger = inspector.querySelector(".yard-tier-shift-plan");
    if (trigger) trigger.disabled = shiftBusy || shiftTargets.some(item => item.container_id === inspectedContainerId);
    shiftQueue.replaceChildren(...shiftTargets.map((target, index) => {
      const row = el("li");
      const name = el("span", undefined, "yard-shift-target-name");
      name.append(el("strong", target.container_id), el("span", shiftLocationLabel(target.source, target.size), "yard-caption"));
      row.append(name);
      if (!allowMultipleShifts) return row;
      const controls = el("div", undefined, "actions yard-shift-target-actions");
      for (const [label, offset] of [["Move up", -1], ["Move down", 1], ["Remove", 0]]) {
        const action = button(label + " " + target.container_id, "secondary");
        action.textContent = label;
        const newIndex = index + offset;
        action.disabled = shiftBusy || newIndex < 0 || newIndex >= shiftTargets.length;
        action.addEventListener("click", () => {
          shiftTargets.splice(index, 1);
          if (offset) shiftTargets.splice(newIndex, 0, target);
          invalidateShiftPlan();
          (shiftQueue.children[Math.min(newIndex, shiftTargets.length - 1)]?.querySelector("button:enabled") ?? shiftHeading).focus();
        });
        controls.append(action);
      }
      row.append(controls);
      return row;
    }));
  }

  function addShiftTarget(containerId, size, source) {
    if (shiftBusy || shiftTargets.some(target => target.container_id === containerId)) return;
    if (!allowMultipleShifts) shiftTargets.length = 0;
    shiftTargets.push({container_id: containerId, size, source});
    invalidateShiftPlan();
    (shiftAction.disabled ? shiftHeading : shiftAction).focus({preventScroll: true});
    shiftPlanPanel.scrollIntoView({block: "nearest"});
  }

  function renderShiftClearance({targets, failed_target: failed}) {
    clearShiftMarkers();
    const pickupAction = mapOptions.onStageShiftPlan ? "Lift on / delete" : "Target pickup";
    const rows = targets.flatMap(target => [
      ...target.moves.map(move => ({...move, action: "Shift"})), {...target, action: pickupAction},
    ]);
    const lifts = targets.reduce((count, target) => count + target.moves.length, 0);
    shiftStatus.textContent = failed ? "Could not find a lift order for " + failed + " with the available pickup equipment." :
      lifts ? "Clearance order ready · " + lifts + (lifts === 1 ? " shift" : " shifts") :
        "Clearance order ready · no shifts needed";
    const steps = rows.map((move, index) => {
      if (!move.source) return String(index + 1);
      const step = button("Show lift " + (index + 1) + " for " + move.container_id, "secondary yard-shift-step");
      step.textContent = index + 1;
      step.setAttribute("aria-pressed", "false");
      step.addEventListener("click", () => {
        for (const item of steps) if (typeof item !== "string") item.setAttribute("aria-pressed", String(item === step));
        clearShiftMarkers();
        markShiftLocation(move.source, move.size, "pickup", "Pick up");
      });
      return step;
    });
    shiftContents.replaceChildren(...(rows.length ? [table(["Lift", "Container", "Action", "Pick up", "Reason"],
      rows.map((move, index) => [
        steps[index], move.container_id, move.action,
        move.source ? shiftLocationLabel(move.source, move.size) : "From staging",
        move.reason ?? "",
      ]))] : []));
  }

  async function startShiftClearance() {
    if (busy || !shiftTargets.length || shiftBusy || waitingForShift()) return;
    const restoreFocus = document.activeElement === shiftAction;
    const targets = shiftTargets.map(({container_id}) => ({container_id}));
    const request = {targets, clearance: null};
    shiftPlan = request;
    shiftBusy = true;
    clearShiftMarkers();
    shiftContents.replaceChildren();
    shiftStatus.textContent = "Calculating lift order…";
    renderShiftQueue();
    try {
      const queueMoves = Boolean(mapOptions.onStageShiftPlan);
      const clearance = await mapOptions.getShiftClearance({targets, queue_moves: queueMoves, lift_on: queueMoves});
      if (shiftPlan !== request || !root.isConnected) return;
      request.clearance = clearance;
      renderShiftClearance(clearance);
    } catch (error) {
      if (shiftPlan === request && root.isConnected) shiftStatus.textContent = error.message || "Could not calculate the lift order.";
    } finally {
      if (shiftPlan === request && root.isConnected) {
        shiftBusy = false;
        renderShiftQueue();
        if (restoreFocus && document.activeElement === document.body) shiftAction.focus({preventScroll: true});
      }
    }
  }

  async function stageShiftPlan() {
    const request = shiftPlan;
    if (busy || shiftBusy || waitingForShift() || !request?.clearance?.plan_id) return;
    shiftBusy = true;
    shiftStatus.textContent = "Staging shift plan…";
    renderShiftQueue();
    try {
      await mapOptions.onStageShiftPlan(request.clearance.plan_id);
      if (shiftPlan !== request || !root.isConnected) return;
      shiftTargets.length = 0;
      invalidateShiftPlan();
      shiftStatus.textContent = "Shift plan staged.";
    } catch (error) {
      if (shiftPlan !== request || !root.isConnected) return;
      shiftBusy = false;
      renderShiftQueue();
      shiftStatus.textContent = error.message || "Could not stage the shift plan.";
    }
  }

  function pairPartner(view, index) {
    return view.tiles[index] === view.tiles[index - 1] ? view.block.stacks[index - 1] : null;
  }

  function matchingPair(view, index) {
    const {block} = view;
    const anchor = block.stacks[index];
    const partner = block.stacks[index - 1];
    if (!anchor.tiers.some(tier => tier.size === "40") || anchor.removed || partner.removed || anchor.capacity !== partner.capacity ||
        anchor.tiers.length !== partner.tiers.length || !anchor.tiers.every((tier, i) => {
          const other = partner.tiers[i];
          return tier.tier === other.tier && tier.size === "40" && other.size === "40" &&
            tier.anchor_slot === anchor.slot && other.anchor_slot === anchor.slot &&
            tier.dummy === other.dummy && tier.container_id === other.container_id;
        })) return null;
    return partner;
  }

  function mergePair(view, index) {
    const {tiles} = view;
    const merged = pairPartner(view, index);
    if (merged) return merged;
    const partner = matchingPair(view, index);
    if (!partner) return null;
    const tile = tiles[index];
    const previous = tiles[index - 1];
    tile.parentElement.colSpan = 2;
    tile.tabIndex = previous.tabIndex === 0 ? 0 : tile.tabIndex;
    if (view.focusIndex === index - 1) view.focusIndex = index;
    if (selection?.view === view && selection.index === index - 1) {
      tile.setAttribute("aria-pressed", "true");
    }
    previous.parentElement.remove();
    tiles[index - 1] = tile;
    return partner;
  }

  function splitPair(view, index) {
    const tile = view.tiles[index];
    tile.parentElement.colSpan = 1;
    tile.parentElement.before(stackCell(view, index - 1));
    view.tiles[index - 1].tabIndex = -1;
    tile.setAttribute("aria-pressed", "false");
  }

  function selectedTile() {
    if (!selection) return null;
    const {view, index, buffer} = selection;
    return buffer ? view.bufferStacks.get(index)?.tile : view.tiles[index];
  }

  function selectTile(tile) {
    const previousTile = selectedTile();
    if (previousTile !== tile) {
      inspectedContainerId = undefined;
      previousTile?.setAttribute("aria-pressed", "false");
    }
    tile.setAttribute("aria-pressed", "true");
  }

  function selectStack(view, index) {
    const {block, tiles} = view;
    const anchor = tiles[index] === tiles[index + 1] ? index + 1 : index;
    const stack = block.stacks[anchor];
    const partner = pairPartner(view, anchor);
    tiles[view.focusIndex].tabIndex = -1;
    tiles[anchor].tabIndex = 0;
    selectTile(tiles[anchor]);
    view.focusIndex = anchor;
    selection = {view, index};
    const placed = placement?.block === block.code &&
      placement.stacks.some(item => item.row === stack.row && item.slot === stack.slot);
    renderInspector(inspector, block, stack, partner, block.stacks[index],
      placed ? placement : null, traceTiles.get(tiles[anchor]));
  }

  function selectBuffer(view, index) {
    const {tile, stack, partner} = view.bufferStacks.get(index);
    selectTile(tile);
    selection = {view, index, buffer: true};
    renderInspector(inspector, view.block, stack, partner, stack, null, null);
  }

  function refreshSelection() {
    const {view, index, buffer} = selection;
    if (buffer) selectBuffer(view, index);
    else selectStack(view, index);
  }

  function selectedLocation() {
    if (selection.buffer) return null;
    const {view, index} = selection;
    const {row, slot} = view.block.stacks[index];
    return {block: view.block.code, row, slot};
  }

  function paintStack(tile, block, stack, partner) {
    tile.classList.toggle("yard-removed", stack.removed);
    const occupied = stack.tiers.length;
    const overcapacity = !stack.buffer && occupied > stack.capacity;
    const occupancy = occupied + "/" + (stack.buffer ? "∞" : stack.capacity);
    const assigned = assignedParameters(stack, partner);
    const names = assigned.map(id => "P" + id);
    const rowLabel = stack.buffer ? "temporary buffer" : "row " + stack.row;
    tile.setAttribute("aria-label", "Block " + block.code + ", " + rowLabel + ", " + slotLabel(stack, partner) + ", " +
      (partner ? "40 ft, " : "") +
      (stack.buffer ? occupied + " occupied, no tier limit" :
        stack.removed ? "removed, " + occupied + " tiers occupied" : occupancy + " tiers occupied") +
      (overcapacity ? ", over capacity" : "") +
      (stack.buffer ? stack.preview ? ", proposed tier " + stack.preview.tier : "" :
        names.length ? ", " + names.join(", ") : ", unassigned") +
      (stack.anomaly ? ", tier gap" : ""));
    tile.replaceChildren();
    if (stack.removed && !occupied) {
      paint(tile, []);
      tile.append(el("strong", "x"));
    } else {
      paint(tile, assigned);
      const count = el("strong", occupancy, occupied ? "yard-count" : "yard-count yard-count-empty");
      if (overcapacity) count.classList.add("yard-overcapacity");
      else if (occupied && !stack.buffer) count.style.color = occupancyColor(occupied / stack.capacity);
      const code = stack.buffer ? stack.preview ? "Proposed · Tier " + stack.preview.tier : "No tier limit" :
        names[0] ? names[0] + (names.length > 1 ? " +" + (names.length - 1) : "") : "-";
      tile.append(count, el("small", code));
    }
    if (stack.anomaly) tile.append(el("span", "!", "yard-gap"));
    if (partner || stack.tiers.some(tier => tier.size === "40")) tile.append(el("span", "40 ft", "yard-pair"));
  }

  function stackCell(view, index) {
    const {block} = view;
    const stack = block.stacks[index];
    const row = stack.row - 1;
    const slot = stack.slot - 1;
    const tile = el("button", undefined, "yard-tile");
    tile.type = "button";
    tile.tabIndex = index === 0 ? 0 : -1;
    tile.setAttribute("aria-pressed", "false");
    tile.addEventListener("click", event => {
      const bounds = tile.getBoundingClientRect();
      const leftHalf = event.detail && pairPartner(view, index) && event.clientX < bounds.left + bounds.width / 2;
      reportStackEdit("");
      selectStack(view, leftHalf ? index - 1 : index);
      mapOptions.onSelectionChange?.();
    });
    tile.addEventListener("keydown", event => {
      const direction = {ArrowLeft:[0,-1], ArrowRight:[0,1], ArrowUp:[-1,0], ArrowDown:[1,0]}[event.key];
      if (!direction) return;
      event.preventDefault();
      const nextRow = row + direction[0];
      const leftOfPair = direction[1] === -1 && pairPartner(view, index);
      const nextSlot = slot + direction[1] - (leftOfPair ? 1 : 0);
      if (nextRow === block.rows && view.bufferStacks.has(nextSlot)) {
        view.bufferStacks.get(nextSlot).tile.focus();
        return;
      }
      if (nextRow < 0 || nextRow >= block.rows || nextSlot < 0 || nextSlot >= block.slots) return;
      const next = nextRow * block.slots + nextSlot;
      reportStackEdit("");
      selectStack(view, next);
      view.tiles[next].focus();
      mapOptions.onSelectionChange?.();
    });
    view.tiles[index] = tile;
    const cell = el("td");
    cell.append(tile);
    return cell;
  }

  const percent = new Intl.NumberFormat(undefined, {style: "percent", maximumFractionDigits: 1});
  function updateBlockEquipment({block, equipment}) {
    const codes = block.equipment_codes ?? [];
    equipment.textContent = "Equipment: " + (codes.join(", ") || "None");
    equipment.title = equipment.textContent;
  }

  function updateBlockDeadSpace({block, deadSpace}, counts = block.dead_space) {
    block.dead_space = counts;
    const entries = Object.entries(counts ?? {});
    deadSpace.replaceChildren(...entries.map(([kind, count]) => el("span", "Dead Space (" + kind + ") " + count)));
    deadSpace.hidden = !entries.length;
  }

  function updateBlockSummary({block, summary, occupancy, compliance}) {
    summary.textContent = block.rows + " rows × " + block.slots + " slots · " + block.tier_limit + " tiers · " +
      block.container_count + " containers · " + block.occupied_tiers + "/" + block.tier_capacity +
      " tier positions occupied";
    occupancy.textContent = "Occupancy rate " + (block.tier_capacity ? percent.format(block.occupied_tiers / block.tier_capacity) : "N/A");
    compliance.textContent = "Parameter compliance " +
      (block.parameter_compliance == null ? "N/A" : percent.format(block.parameter_compliance));
  }

  function bufferTier(location, {container_id, size, fill, grade, operation, weight}) {
    return {...location, container_id, size, fill, grade, operation, weight, anchor_slot: location.slot};
  }

  function paintShiftBuffer(view, preview) {
    const {block, bufferRow, bufferContents, bufferStacks} = view;
    const selectedBuffer = selection?.buffer && selection.view === view;
    const restoreFocus = selectedBuffer && document.activeElement === selectedTile();
    const stacks = new Map();
    for (const tier of preview ? [...bufferContents.values(), preview] : bufferContents.values()) {
      const firstSlot = tier.size === "40" ? tier.slot - 1 : tier.slot;
      if (!stacks.has(firstSlot)) stacks.set(firstSlot, {
        buffer: true, row: tier.row, slot: tier.slot, capacity: null, tiers: [], parameters: [],
      });
      const stack = stacks.get(firstSlot);
      if (tier === preview) stack.preview = tier;
      else stack.tiers.push(tier);
    }
    bufferStacks.clear();
    bufferRow.hidden = stacks.size === 0;
    const label = el("th", "Buffer");
    label.scope = "row";
    label.title = "Temporary buffer · No tier limit";
    bufferRow.replaceChildren(label);
    for (let slot = 1; slot <= block.slots; slot++) {
      const cell = el("td");
      const stack = stacks.get(slot);
      if (stack) {
        const index = stack.slot - 1;
        const partner = stack.slot === slot ? null : {...stack, slot};
        const tile = el("button", undefined, "yard-tile yard-buffer-tile");
        tile.type = "button";
        tile.setAttribute("aria-pressed", "false");
        tile.classList.toggle("yard-buffer-preview", Boolean(stack.preview));
        paintStack(tile, block, stack, partner);
        const entry = {tile, stack, partner};
        bufferStacks.set(index, entry);
        if (partner) {
          bufferStacks.set(slot - 1, entry);
          cell.colSpan = 2;
          slot++;
        }
        function inspectBuffer() {
          if (selectedTile() === tile && tile.getAttribute("aria-pressed") === "true") return;
          reportStackEdit("");
          selectBuffer(view, index);
          mapOptions.onSelectionChange?.();
        }
        tile.addEventListener("focus", inspectBuffer);
        tile.addEventListener("click", inspectBuffer);
        tile.addEventListener("keydown", event => {
          if (event.key === "ArrowUp") {
            event.preventDefault();
            const next = (block.rows - 1) * block.slots + index;
            selectStack(view, next);
            view.tiles[next].focus();
            mapOptions.onSelectionChange?.();
          } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
            event.preventDefault();
            const direction = event.key === "ArrowLeft" ? -1 : 1;
            for (let next = index + direction; next >= 0 && next < block.slots; next += direction) {
              const neighbor = bufferStacks.get(next)?.tile;
              if (neighbor && neighbor !== tile) {
                neighbor.focus();
                break;
              }
            }
          }
        });
        cell.append(tile);
      }
      bufferRow.append(cell);
    }
    if (selectedBuffer) {
      const {index} = selection;
      if (bufferStacks.has(index)) selectBuffer(view, index);
      else selectStack(view, (block.rows - 1) * block.slots + index);
      if (restoreFocus) selectedTile().focus({preventScroll: true});
      mapOptions.onSelectionChange?.();
    }
  }

  const views = [];
  for (const rectangle of rectangles) {
    const {block, left, top, width, height} = rectangle;
    const panel = el("div", undefined, "yard-block");
    panel.style.left = left + "px";
    panel.style.top = top + "px";
    panel.style.width = width + "px";
    panel.style.height = height + "px";
    const heading = el("div", undefined, "yard-block-heading");
    const summary = el("p", undefined, "yard-caption");
    const occupancy = el("p", undefined, "yard-caption");
    const compliance = el("p", undefined, "yard-caption");
    const deadSpace = el("div", undefined, "yard-caption yard-dead-space");
    const equipment = el("p", undefined, "yard-caption");
    block.border_access ??= {above: true, below: true, left: true, right: true};
    block.saved_border_access ??= {...block.border_access};
    if (!Object.hasOwn(block, "saved_stacking_start")) block.saved_stacking_start = block.stacking_start?.override ?? null;
    block.block_priority_multiplier ??= 1;
    block.saved_block_priority_multiplier ??= block.block_priority_multiplier;
    const titleRow = el("div", undefined, "yard-block-title");
    const settings = button("Block " + block.code + " settings", "yard-block-settings-trigger");
    settings.textContent = "Block settings";
    settings.setAttribute("aria-haspopup", "dialog");
    settings.addEventListener("click", () => { if (!busy && !blockSettingsPending) openBlockSettings(block); });
    titleRow.append(el("h4", "Block " + block.code), settings);
    heading.append(titleRow, equipment, summary, occupancy, compliance, deadSpace);
    const grid = el("table", undefined, "yard-grid");
    grid.style.setProperty("--yard-slot-count", block.slots);
    grid.style.setProperty("--yard-row-label-width", yardRowLabelWidth + "px");
    grid.setAttribute("aria-label", "Stack grid for block " + block.code);
    const head = el("thead");
    const columns = el("tr");
    columns.append(el("th", "Row\\Slot"));
    for (let slot = 1; slot <= block.slots; slot++) {
      const label = el("th", two(slot));
      label.scope = "col";
      label.setAttribute("aria-label", "Slot " + two(slot));
      columns.append(label);
    }
    head.append(columns);

    const bufferRow = el("tr", undefined, "yard-buffer-row");
    bufferRow.hidden = true;
    const view = {block, equipment, summary, occupancy, compliance, deadSpace, tiles: [], focusIndex: 0,
      bufferRow, bufferContents: new Map(), bufferStacks: new Map()};
    updateBlockEquipment(view);
    updateBlockSummary(view);
    updateBlockDeadSpace(view);
    const rows = el("tbody");
    for (let row = 0; row < block.rows; row++) {
      const line = el("tr");
      const label = el("th", two(row + 1));
      label.scope = "row";
      line.append(label);
      for (let slot = 0; slot < block.slots; slot++) {
        const index = row * block.slots + slot;
        const stack = block.stacks[index];
        line.append(stackCell(view, index));
        const partner = stack.slot % 2 === 0 ? mergePair(view, index) : null;
        paintStack(view.tiles[index], block, stack, partner);
      }
      rows.append(line);
    }
    rows.append(bufferRow);
    grid.append(head, rows);
    const accessFrame = el("div", undefined, "yard-access-frame");
    accessFrame.append(grid);
    const controls = accessSides.map(([side, label]) => borderSwitch(block, side, label, true));
    borderControls.set(block.id, controls);
    accessFrame.append(...controls.map(control => control.toggle));
    panel.append(heading, accessFrame);
    stage.append(panel);
    views.push(view);
  }

  const initial = views.reduce((current, view) =>
    view.block.occupied_tiers > current.block.occupied_tiers ? view : current);
  selectStack(initial, Math.max(0, initial.block.stacks.findIndex(stack => stack.tiers.length)));

  let fitScale = 1;
  let scale = 1;
  const zoomPercent = new Intl.NumberFormat(undefined, {style: "percent", maximumSignificantDigits: 3});
  function paintZoom(nextScale, keepCenter = false, pointer = null) {
    const frame = viewport.getBoundingClientRect();
    const oldExtent = extent.getBoundingClientRect();
    const frameWidth = viewport.clientWidth * pageScale;
    const frameHeight = viewport.clientHeight * pageScale;
    const targetX = pointer?.x ?? frame.left + frameWidth / 2;
    const targetY = pointer?.y ?? frame.top + frameHeight / 2;
    const currentScale = scale * pageScale;
    const anchorX = !pointer && oldExtent.width <= frameWidth ? width / 2 :
      Math.max(0, Math.min(width, (targetX - oldExtent.left) / currentScale));
    const anchorY = !pointer && oldExtent.height <= frameHeight ? height / 2 :
      Math.max(0, Math.min(height, (targetY - oldExtent.top) / currentScale));
    const minScale = fitScale / 10;
    scale = Math.max(minScale, Math.min(2, nextScale));
    stage.style.transform = "scale(" + scale + ")";
    extent.style.width = Math.ceil(width * scale) + "px";
    extent.style.height = Math.ceil(height * scale) + "px";
    zoomSlider.min = String(minScale * 100);
    zoomSlider.value = String(scale * 100);
    zoomLevel.textContent = zoomPercent.format(scale);
    zoomSlider.setAttribute("aria-valuetext", zoomLevel.textContent);
    zoomOut.disabled = scale <= minScale * (1 + Number.EPSILON);
    zoomIn.disabled = scale >= 2;
    if (keepCenter) {
      const newExtent = extent.getBoundingClientRect();
      viewport.scrollLeft += (newExtent.left - targetX) / pageScale + anchorX * scale;
      viewport.scrollTop += (newExtent.top - targetY) / pageScale + anchorY * scale;
    }
  }
  function resizeMap() {
    const wasAtFit = scale === fitScale;
    if (viewport.clientWidth && viewport.clientHeight) {
      fitScale = Math.min(1, viewport.clientWidth / width, viewport.clientHeight / height);
    }
    paintZoom(wasAtFit ? fitScale : scale);
  }
  zoomOut.addEventListener("click", () => paintZoom(scale / 1.25, true));
  zoomIn.addEventListener("click", () => paintZoom(scale * 1.25, true));
  zoomSlider.addEventListener("input", () => paintZoom(Number(zoomSlider.value) / 100, true));
  viewport.addEventListener("wheel", event => {
    if (!event.altKey || !event.deltaY || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
    event.preventDefault();
    const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? viewport.clientHeight : 1);
    paintZoom(scale * Math.exp(-delta * 0.0015), true, {x: event.clientX, y: event.clientY});
  }, {passive: false});
  let pan = null;
  viewport.addEventListener("pointerdown", event => {
    if (event.button !== 2 || pan) return;
    event.preventDefault();
    pan = {id: event.pointerId, x: event.clientX, y: event.clientY,
      left: viewport.scrollLeft, top: viewport.scrollTop};
    viewport.setPointerCapture(event.pointerId);
    viewport.classList.add("yard-map-panning");
  });
  viewport.addEventListener("pointermove", event => {
    if (event.pointerId !== pan?.id) return;
    event.preventDefault();
    viewport.scrollLeft = pan.left - (event.clientX - pan.x) / pageScale;
    viewport.scrollTop = pan.top - (event.clientY - pan.y) / pageScale;
  });
  function stopPan(event) {
    if (event.pointerId !== pan?.id) return;
    pan = null;
    viewport.classList.remove("yard-map-panning");
    if (viewport.hasPointerCapture(event.pointerId)) viewport.releasePointerCapture(event.pointerId);
  }
  viewport.addEventListener("pointerup", stopPan);
  viewport.addEventListener("pointercancel", stopPan);
  viewport.addEventListener("lostpointercapture", stopPan);
  viewport.addEventListener("contextmenu", event => event.preventDefault());
  function centerSelection() {
    const tile = selectedTile().getBoundingClientRect();
    const frame = viewport.getBoundingClientRect();
    viewport.scrollLeft += (tile.left - frame.left + tile.width / 2) / pageScale - viewport.clientWidth / 2;
    viewport.scrollTop += (tile.top - frame.top + tile.height / 2) / pageScale - viewport.clientHeight / 2;
  }
  if (typeof ResizeObserver === "function") {
    const observer = new ResizeObserver(() => {
      if (viewport.isConnected) resizeMap();
      else observer.disconnect();
    });
    observer.observe(viewport);
  }
  resizeMap();
  header.append(el("p", branchLabel(branch) + " · Compact schematic (distances not to scale)", "yard-caption"));

  function showTrace(trace, {historical = false, placed = null, preserveSelection = false, moveSource = null} = {}) {
    clearShiftMarkers(moveSourceMarkers);
    const destination = trace?.row.shift_move?.destination;
    const buffer = destination?.buffer && trace.row.status === "suggested" ? bufferTier(destination, trace.row) : null;
    for (const view of views) {
      if (view.block.code === buffer?.block || view.bufferContents.size || !view.bufferRow.hidden) {
        paintShiftBuffer(view, view.block.code === buffer?.block ? buffer : null);
      }
    }
    for (const tile of traceTiles.keys()) {
      tile.classList.remove("yard-trace-candidate", "yard-trace-winner",
        "yard-trace-pair", "yard-trace-pair-anchor");
      tile.querySelector(".yard-trace-rank")?.remove();
      tile.removeAttribute("aria-description");
    }
    traceTiles.clear();
    root.classList.toggle("yard-trace-history", historical);
    let target = markPlacement(placed);
    traceKey.hidden = !trace;
    if (!trace) {
      refreshSelection();
      return;
    }

    const {row, calculation, alternate_rank: alternateRank, manual_destination: manual} = trace;
    const liftOn = row.shift_move?.lift_on;
    if (moveSource) {
      const pickup = markShiftLocation(moveSource, row.size, "pickup", "From", moveSourceMarkers);
      if (liftOn) target = pickup;
    }
    const candidates = calculation?.candidates ?? [];
    for (const candidate of candidates) {
      const view = views.find(item => item.block.code === candidate.block);
      const anchor = (candidate.row - 1) * view.block.slots + candidate.slot - 1;
      const anchorTile = view.tiles[anchor];
      const footprint = new Set([anchorTile]);
      if (row.size === "40") footprint.add(view.tiles[anchor - 1]);
      const selected = alternateRank == null ? candidate.selected : candidate.candidate_rank === alternateRank;
      const chosen = !manual && selected && (row.status === "placed" || row.status === "suggested");
      const slots = row.size === "40" ? "Slots " + two(candidate.slot - 1) + "–" + two(candidate.slot) :
        "Slot " + two(candidate.slot);
      const state = chosen ? (row.status === "placed" ? "Placed" : alternateRank == null ? "Suggested placement" : "Alternate selected") :
        candidate.selected ? "Engine recommendation" : "Passed parameter selection";
      const rankLabel = candidate.rank == null ? "" : "Rank " + candidate.rank + " · ";
      const description = rankLabel + slots + " · Tier " + candidate.tier + " · " + (candidate.equipment ?? "No equipment") + " · " + state;
      const breakdown = heuristicRows(candidate, calculation.enabled_multipliers);
      for (const tile of footprint) {
        if (!traceTiles.has(tile)) traceTiles.set(tile, []);
        traceTiles.get(tile).push({chosen, description, breakdown,
          badgeRank: tile === anchorTile ? candidate.rank : null});
        if (footprint.size === 2) tile.classList.add("yard-trace-pair");
      }
      if (footprint.size === 2) anchorTile.classList.add("yard-trace-pair-anchor");
      if (!target || selected) target = {view, anchor};
    }
    if (manual) {
      const view = views.find(item => item.block.code === manual.block);
      const anchor = (manual.row - 1) * view.block.slots + manual.slot - 1;
      const anchorTile = view.tiles[anchor];
      const footprint = new Set([anchorTile]);
      if (row.size === "40") footprint.add(view.tiles[anchor - 1]);
      const description = "Manual " + (row.status === "placed" ? "placement" : "selection") + " · Tier " + manual.tier +
        (manual.equipment ? " · " + manual.equipment : "");
      for (const tile of footprint) {
        if (!traceTiles.has(tile)) traceTiles.set(tile, []);
        traceTiles.get(tile).push({chosen: true, description});
        if (footprint.size === 2) tile.classList.add("yard-trace-pair");
      }
      if (footprint.size === 2) anchorTile.classList.add("yard-trace-pair-anchor");
      target = {view, anchor};
    }
    for (const [tile, entries] of traceTiles) {
      tile.classList.add(entries.some(entry => entry.chosen) ? "yard-trace-winner" : "yard-trace-candidate");
      tile.setAttribute("aria-description", entries.map(entry => entry.description).join(". "));
      const ranks = entries.map(entry => entry.badgeRank).filter(rank => rank != null);
      if (ranks.length) {
        const badge = el("span", "#" + ranks.join(", #"), "yard-trace-rank");
        badge.setAttribute("aria-hidden", "true");
        tile.append(badge);
      }
    }

    const rejected = Object.values(calculation?.rejections ?? {}).reduce((total, count) => total + count, 0);
    const inBuffer = row.shift_move?.destination?.buffer;
    const context = inBuffer ? "Temporary buffer" : liftOn ? "Lift on / delete" : calculation ?
      (calculation.checked - rejected) + " of " + calculation.checked + " locations passed feasibility" :
      "No placement search";
    traceKey.replaceChildren(
      el("strong", (row.status === "suggested" ? "Suggestion #" : "Trace #") + row.position + " · " + (row.container_id || "Missing container ID")),
      el("span", context + (historical ? " · Earlier trace on the current yard" : "")),
      el("span", liftOn ? (moveSource ? "From marks the pickup location" : "Container removed from the yard") :
        manual ? "Purple marks the manual location" : candidates.length ?
        candidates.length + " passed parameter selection · Badges mark the top five · Select a location for its score" +
          (row.status === "suggested" ? (alternateRank == null ? " · Purple marks rank 1" : " · Purple marks the chosen alternate") :
            row.status === "placed" ? " · Purple marks the placement" : "") :
        inBuffer ? "Buffer row is below the block" : "No locations passed parameter selection")
    );
    if (target && !preserveSelection) {
      selectStack(target.view, target.anchor);
      if (scale > fitScale) centerSelection();
    } else {
      refreshSelection();
    }
  }


  function markPlacement(placed) {
    for (const tile of marked) {
      tile.classList.remove("yard-placed");
      tile.querySelector(".yard-placement-badge")?.remove();
      tile.removeAttribute("title");
    }
    marked.clear();
    placement = null;
    if (!placed || placed.buffer) return null;
    const view = views.find(item => item.block.code === placed.block);
    const index = (placed.row - 1) * view.block.slots + placed.slot - 1;
    if (!view.block.stacks[index].tiers.some(tier => tier.tier === placed.tier && tier.container_id === placed.container_id)) {
      return null;
    }
    placement = placed;
    for (const stack of placed.stacks) {
      const tile = view.tiles[(stack.row - 1) * view.block.slots + stack.slot - 1];
      tile.classList.add("yard-placed");
      tile.title = placed.container_id + " placed at tier " + placed.tier;
      marked.add(tile);
    }
    const anchor = view.tiles[index];
    const badge = el("span", "T" + placed.tier, "yard-placement-badge");
    badge.setAttribute("aria-hidden", "true");
    anchor.append(badge);
    return {view, anchor: index};
  }

  function applyEquipmentRelocation(updates) {
    for (const [blockId, update] of Object.entries(updates)) {
      const view = views.find(item => item.block.id === blockId);
      view.block.equipment_codes = update.equipment_codes;
      view.block.rtg_code = update.rtg_code;
      updateBlockEquipment(view);
      updateBlockDeadSpace(view, update.dead_space);
    }
    invalidateShiftPlan();
    if (selection) refreshSelection();
  }

  function refreshEquipmentScope() {
    views.forEach(view => updateBlockDeadSpace(view));
    invalidateShiftPlan();
    if (selection) refreshSelection();
  }

  function applyPlacement(placed, row) {
    const view = views.find(item => item.block.code === placed.block);
    for (const [blockId, codes] of Object.entries(placed.equipment_updates ?? {})) {
      const affected = views.find(item => item.block.id === blockId);
      affected.block.equipment_codes = codes;
      updateBlockEquipment(affected);
    }
    if (placed.buffer) {
      if (placed.removed) view.bufferContents.delete(placed.container_id);
      else view.bufferContents.set(placed.container_id, bufferTier(placed, row));
      paintShiftBuffer(view);
      return;
    }
    const {block, tiles} = view;
    if (placed.dead_space) updateBlockDeadSpace(view, placed.dead_space);
    for (const stack of placed.updated_stacks ?? placed.stacks) {
      const index = (stack.row - 1) * block.slots + stack.slot - 1;
      block.occupied_tiers += stack.tiers.length - block.stacks[index].tiers.length;
      block.tier_capacity += stack.capacity - block.stacks[index].capacity;
      block.stacks[index] = stack;
    }
    refreshShiftTargets();
    invalidateShiftPlan();
    if (placed.container_id && !placed.dummy) {
      block.parameter_compliance = placed.parameter_compliance;
      block.container_count += placed.removed ? -1 : 1 - (placed.displaced?.length ?? 0);
    }
    if (placed.manual) return;
    let repaint = placed.stacks;
    const anchorSlot = placed.slot + (placed.removed ? placed.slot % 2 : 0);
    const anchor = (placed.row - 1) * block.slots + anchorSlot - 1;
    if (placed.removed && anchorSlot <= block.slots) {
      if (pairPartner(view, anchor) && !matchingPair(view, anchor)) splitPair(view, anchor);
      else mergePair(view, anchor);
      repaint = block.stacks.slice(anchor - 1, anchor + 1);
    } else if (placed.stacks.length === 2) {
      mergePair(view, anchor);
    }
    for (const stack of repaint) {
      const index = (stack.row - 1) * block.slots + stack.slot - 1;
      if (tiles[index] !== tiles[index + 1]) paintStack(tiles[index], block, stack, pairPartner(view, index));
    }
    updateBlockSummary(view);
  }
  syncBlockSettingsControls();
  showUnsavedBlockSettings();
  refreshShiftTargets();
  invalidateShiftPlan();
  return {element: root, applyPlacement, applyEquipmentRelocation, refreshEquipmentScope, showTrace, selectedLocation,
    blockSettingsBusy: () => blockSettingsPending,
    setBlockSettingsEditable(editable) { blockSettingsEditable = editable; syncBlockSettingsControls(); }};
}
