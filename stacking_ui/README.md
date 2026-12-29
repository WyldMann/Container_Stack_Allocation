# Container stacking scenario setup

## Share the standalone simulator

Extract the standalone ZIP and open **container-stacking-simulator.html** in Chrome or Microsoft Edge. Keep the
files together. The package includes the Python engine, the interface, and a
snapshot of the stacking CSVs and TOMLs. It runs without a server or a separate
Python or Node.js installation.

Under **Use bundled CSVs**, choose a yard branch from the dropdown. It lists
the branches that have yard blocks in the package. JKT74 is selected by default.
**Save as default** remembers your selection in this browser. **Download bundled CSVs (ZIP)**
saves the nine required input CSVs and `block_settings.csv` for all branches. It
works offline without generating a preview and remains available when replacing
files. Extract the archive to inspect or edit the CSVs, then use **Select CSV
folder** to load them again. Choose **Replace selected
CSVs** to replace individual files or load a TOML under **Input configuration**.
**CSV column mappings** also offers **Load from TOML**. **Save settings** remembers
the current TOML in this browser for future visits to the same page.
**Save as TOML** downloads a copy.
**Save yard CSV** downloads **containers.csv**.
Under **Replace selected CSVs**, use **Select CSV folder** to replace all nine
input files at once. The folder must contain all nine CSVs named in **Input
configuration**. A missing or ambiguous file leaves the previous selection
intact. The bundled TOML already names the standard CSV files.

**Slot adjacency** defaults to **Reject** (`slot_adjacency_mode = "feasibility"`
under `[feasibility]`). Closed **Above** and **Below** borders count as occupied
stacks just outside the block in every slot. Reject disallows any gap.
**Reduce score** (`"heuristic"`) keeps the full score for placements on occupied
stacks or directly beside a stack or closed row border. Ground placements in
this mode use `2 ** (-gap / hl_slot_adjacency)`, where the gap counts intervening
rows to the nearest occupied stack or closed row border in the same slot. A slot
with neither has a zero gap. A 40 ft container uses the larger gap once.
The **Half-influence (rows)** setting (`hl_slot_adjacency = 1.0` under `[heuristic]`)
must be positive. With both row borders open and only row 3 occupied, rows 2–4
score 1× and rows 1 and 5 score 0.5× at that half-influence. A lower score alone cannot
trigger shifts in that parameter group. Other feasibility rules still apply.

**Off** (`"off"`) ignores gaps.
Older TOMLs with `require_slot_adjacency = true` retain Reject and `false` retains
Off. Use only one of the two mode settings. Manual override remains available.

In **Container Weight → Container weight difference**, **Enforce supporting
weight limit** defaults to on (`reject_heavier_on_lighter = true` under
`[feasibility]`). The incoming weight must be at or below **Supporting weight limit
(%)** (`max_support_weight_percent`, default 100) of the weight directly
underneath. Ground placements and unknown weights skip the comparison. Empties
with blank weights use their usual estimates. Manual override warns when a
placement exceeds the limit.

**Score container weight difference** defaults to on (`enable_delta_container_mass = true`
under `[heuristic]`). It ranks eligible placements using the existing score.
The heavier incoming score is editable when scoring is on and the limit is off
or above 100%.

**Equipment access** checks whether equipment can reach a proposed placement
and whether placing the container would cut off access to occupied stacks or
future receiving locations. Loaders and reach stackers use ground access.
When the block's RTG serves the placement, the ground-access checks are
skipped. **Loss of access to occupied stacks** is available under **Equipment
access** and defaults to **Off**. Selecting **Reduce score** enables the weight,
which defaults to 0.1. Turn on
**Advanced Settings** to configure **Unreachable destinations**, which checks
access before placement, and **Loss of access to future receiving locations**,
which defaults to **Off**. Each rule's weight is editable in **Reduce score**
mode. The default unreachable destination multiplier is 0.25.

**Allow reach stackers to access 20 ft containers from the side** is off by
default. Turn it on to allow left and right approaches for 20 ft containers.
In TOML, set `reach_stacker_20ft_side_access = true` under `[feasibility]` to enable it.
The setting applies to destination reachability, access preservation, and manual
equipment selection.

**Ignore Pickup Accessibility** protects the next legal
tier on other occupied stacks when equipment can reach it for placement. This uses
the placement reach limits and the hard placement rules, including enforced
tier capacity, pyramid support, and 40-foot pairing. Turning the switch off
protects pickup access to occupied stacks. The switch uses
`ignore_stacks_without_legal_next_tier` in TOML.

Under **Candidate selection**, **Maximum shifts for a blocked arrival (WIP)** sets how
many yard containers the simulator may move to make room for an inbound container.
It defaults to 0. Enter a positive whole number to enable it (`feasibility.inbound_max_shifts` in TOML).
If a parameter group has no direct placement, the simulator tries relocations for
that group before considering a lower-scoring group.
The simulator shows the moves before confirmation and applies them together with
the inbound placement. The assignment trace lists the completed moves.

Each block has **Above**, **Below**, **Left**, and **Right** border access switches
around its grid. Set them before starting that branch's simulation. Open borders
allow loaders and reach stackers to enter. Above and Below also provide exterior
working space. When side access is enabled, reach stackers (`EQUIPMENT_TYPE = RS`)
can serve 20 ft containers from reachable ground on any of the four sides, including
exterior working space at an open Left or Right border. Other loaders use Above/Below service, and
40 ft containers still need two aligned working positions Above or Below.
Equipment selection checks the selected unit's capability. Forced equipment choices use that
machine's capabilities for both occupied-stack and future receiving access checks. With automatic
equipment selection, access preservation uses the fleet's capabilities.
The switches lock after the first inbound row is processed.
Unlisted blocks default to all four borders open.

Under **Start stacking from** in **Block settings**, **Row** and **Slot** each
have their own **Enable** switch, position, and half-score distance. The switches
start off for each block and the grey fields remain editable. An empty half-score
distance uses two rows or slots. When both switches are on, the placement score is
multiplied by both factors. The slot factor uses the nearer slot of a 40 ft pair.
The heatmap below **Row** and **Slot** multiplies the row preference, slot
preference, and block priority at each position.

Enable **Distance pattern** under Row or Slot to set how its score changes as
distance increases. Enter each interval's length in rows or slots and its
rate. A rate of `1` follows the original decay curve, `0.5` decays at half speed
within the interval, `0` holds the score, and a negative rate flips the interval
left to right. Each interval uses the original curve at its own distance from
the preferred row or slot. The interval sequence repeats for the whole block.
Drag an interval or use its arrows to reorder it. Each preference chart plots
the multiplier used at each row or slot as a dot. The line evaluates the decay
formula between those positions. With a pattern enabled, the solid black line
shows the applied multiplier and the thin dashed line shows the unpatterned
curve. Breaks in the applied line show jumps at interval boundaries.

Block settings lock after the branch processes its first inbound row.

**Block priority multiplier** scales the final heuristic score of each eligible
stack in the block. The default is `1`. A value like `0.5` halves the score and a
value like `2` doubles it. The field accepts finite values of zero or more.

**Save block settings** saves the settings for the selected block. The button
enables when any setting differs from its saved value. Edits to other blocks
stay unsaved and the map shows which blocks still have changes.
Saving also updates the active Block settings CSV input when using uploaded files
or **Select folder CSV**, so **Reset simulator** retains the saved block's settings.
Other blocks return to their input values if their changes have not been saved.

In the standalone package, **Save block settings** remembers the selected block's
settings in this browser. Use **Download saved block settings (CSV)** to export
`saved-block-settings.csv` or **Download bundled CSVs (ZIP)** to get the full
dataset with the saved settings.
The distributed ZIP contains the settings from build time.
To use saved settings in another copy, choose **Replace selected CSVs** and load
the downloaded CSV under **Block settings**. In the desktop launcher,
**Save block settings** updates the configured project CSV.

`block_settings.csv` uses `BLOCK_ID,ABOVE,BELOW,LEFT,RIGHT` with `TRUE` or `FALSE` for each
border. `BLOCK_ID` must match the current `yard_block.csv`. The optional
`STACKING_START_ROW_POSITION`, `STACKING_START_ROW_HALF_DISTANCE`, and
`STACKING_START_ROW_ENABLED` columns store the row preference. `STACKING_START_SLOT_`
columns store the slot preference using the same names. A missing switch value is
off. Legacy `STACKING_START_AXIS` records load into the specified row or slot.
The optional `STACKING_START_ROW_DISTANCE_PATTERN` and
`STACKING_START_SLOT_DISTANCE_PATTERN` columns store each pattern as JSON with
its `enabled` flag and ordered `intervals`.
An axis of `inherit` clears a legacy TOML preference for that block. Older
configurations and CSV folders may still use the `block_accessibility` name.
The optional `BLOCK_PRIORITY_MULTIPLIER` column defaults to `1` when omitted or blank.

**Pyramid stacking** has two independent switches, both on by default:
**Reduce score as the tier gap grows** applies the declining score curve, and
**Reject placements above the tier gap limit** rejects placements beyond
`stacking_safety_maxima`. Turning off
the decrease gives a score multiplier of 1; turning off the bound allows larger
differences at the curve's endpoint score. Turning both off skips the pyramid
rule and keeps its settings for later. The difference is the post-placement height
above the tallest considered neighbor, with ground height zero as the fallback.
The score is 1 through `feasibility.stacking_safety_penalty_start` (default `0`),
then declines linearly to `heuristic.stacking_safety_limit_multiplier` (default
`0.25`) at `feasibility.stacking_safety_maxima` (default `2`). Differences above
the maximum are rejected; the maximum itself remains feasible.

The penalty start must be a whole number from zero to one below the maximum.
The maximum must be a positive whole number, and the multiplier must be between
zero and one. The UI clamps thresholds to this range and keeps the previous
value for blank or fractional entries. The switches save through
`feasibility.stacking_safety_mode`: both on is `combined`, decrease only is
`heuristic`, bound only is `feasibility`, and both off is `off`. Older boolean or mode settings
continue to select their corresponding mode; the old
`heuristic.unsafe_stacking_multiplier` supplies the endpoint multiplier when
the new multiplier is omitted. Heuristic mode now uses the declining curve
instead of the former pass/fail score step.

The switches around the stack square select which neighbor sides provide pyramid
support. **Up** and **Down** default on; **Left** and **Right** default off,
including in older TOMLs that omit these settings. Configure them with
`stacking_safety_neighbor_up`, `stacking_safety_neighbor_down`,
`stacking_safety_neighbor_left`, and `stacking_safety_neighbor_right` under
`[feasibility]`. Up/down follow the previous/next row in the yard grid.
For 40 ft containers, up/down consider both slots along the footprint, and
left/right are outside the complete footprint. At least one enabled neighbor
must support a placement above the isolated-stack height limit. With all four
sides off, that height limit still applies. Turning the pyramid rule off retains
the selected sides for later.

**Container size clustering** rewards same-size stacks and penalizes
different-size stacks. Each panel has separate row and slot controls.

| Control | Row example for reward | Slot example for reward |
| --- | --- | --- |
| Half-influence | `hl_size_cluster_reward_row_distance` | `hl_size_cluster_reward_slot_distance` |
| Strength | `size_cluster_reward_row_bias` | `size_cluster_reward_slot_bias` |
| Smoothing | `size_cluster_reward_row_prior` | `size_cluster_reward_slot_prior` |

Replace `reward` with `penalty` for the different-size controls. A larger
half-influence distance makes distant stacks matter more. Strength scales the
effect. Zero strength removes that direction's contribution. Higher smoothing
makes the effect build more slowly. Strength must be non-negative.
Half-influence and smoothing must be positive.

For each neighbor, the closest footprint gaps determine the row and slot
shares. A stack one row and two slots away contributes one third to rows and
two thirds to slots. A stack in the same row contributes entirely to slots.
Each share is multiplied by `2 ** (-center_distance / half_influence)`
using its own half-influence and the full center-to-center distance in yard
grid units. A matching container directly underneath contributes half a unit
to each direction at distance zero. A 40 ft pair counts as one stack.

For each term, sum the row and slot contributions separately as `R` and
`S`. The exponent is
`row_bias * R / (R + S + row_prior) + slot_bias * S / (R + S + slot_prior)`.
Using the same total in both denominators preserves the previous curve
when both directions have equal settings. The clustering multiplier is
`2 ** ((reward_exponent - penalty_exponent) * size_multiplier)`.
The incoming size selects `size_cluster_20ft_multiplier` (default 0) or
`size_cluster_40ft_multiplier` (default 1). Zero turns clustering off for
that size. Values above 1 strengthen it.

Each panel has two independent limits. For example, the reward uses
`enable_size_cluster_reward_row_cutoff` and `size_cluster_reward_row_distance`
for rows, and `enable_size_cluster_reward_slot_cutoff` and
`size_cluster_reward_slot_distance` for slots. Replace `reward` with
`penalty` for the other panel. A stack must meet **both** enabled limits.
A row limit of 1 and slot limit of 2 include a stack one row away whose
nearest slot is two slots away. Zero rows requires the same row. Zero
slots requires overlapping slot positions. Turning either switch off
removes that limit and keeps its saved value. With both off, distance
decay applies throughout the block.

Use non-negative distances. Reward limits accept decimals, though footprint
gaps are whole numbers. Penalty limits require whole numbers.
The shared graph shows both effects.
Choose the incoming size and preview direction in the graph. Across rows
shows stacks with overlapping slots. Along slots shows stacks in the same
row. The graph marks cutoffs for the selected direction. Its notes compare
the scores at a gap of one in each direction.

Each direction has an enable switch independent of its distance limit.

| Direction | Same-size reward | Different-size penalty |
| --- | --- | --- |
| Row | `enable_size_cluster_reward_row` | `enable_size_cluster_penalty_row` |
| Slot | `enable_size_cluster_reward_slot` | `enable_size_cluster_penalty_slot` |

Turning off a direction removes its score and its distance limit while
preserving the saved values. A diagonal neighbor contributes to a reward or penalty only when both
directions for that term are enabled.
Matching support contributes half a unit to each enabled reward direction.
For example, with only the
row reward enabled, a matching support contributes half a unit. With both
directions off the term contributes a neutral multiplier of 1. Turning off
only the distance limit keeps scoring active throughout that axis.

The project starts with both reward directions on and both penalty directions
off. The previous `enable_size_cluster_reward` and `enable_size_cluster_penalty`
settings supply defaults for missing switches in their respective panels.

Older TOMLs can still use `size_cluster_bias`, `size_cluster_prior`,
`size_cluster_radius`, and `hl_size_cluster_distance` as fallbacks for
omitted reward or penalty settings. The previous per-term half-influence,
strength, smoothing, radius and cutoff settings supply both axes of their
respective terms. Explicit
axis settings take precedence, including zero. These limits describe a
rectangle, so a diagonal stack outside the old circle can now qualify. Scoring always uses the new independent
denominators, so mixed-size neighborhoods can receive different scores
from the former shared-denominator formula.
The legacy `enable_size_cluster` supplies either term's switch when that
term has no explicit switch. Explicit term switches override it independently.

To build a new snapshot from the project root, extract the
[Pyodide 0.27.7 npm archive](https://registry.npmjs.org/pyodide/-/pyodide-0.27.7.tgz).
Save the [Pyodide license](https://github.com/pyodide/pyodide/blob/0.27.7/LICENSE)
as **LICENSE** and the [CPython 3.12 license](https://github.com/python/cpython/blob/3.12/LICENSE)
as **LICENSE-Python** in the extracted **package** directory. Then run:

```powershell
.\.venv\Scripts\python.exe -m stacking_ui.standalone path\to\package output\container-stacking-standalone.zip
```

To preset the standalone filter to JKT64 without adding any other CSVs, run:

```powershell
.\.venv\Scripts\python.exe -m stacking_ui.standalone path\to\package output\container-stacking-standalone.zip --branch-code JKT64
```

Choose **Replace selected CSVs** and select the JKT64 CSV folder before
generating its preview.

To include the current yard CSVs directly in the package and open JKT64 by default:

```powershell
.\.venv\Scripts\python.exe -m stacking_ui.standalone .venv\yard-stacking-pyodide-0.27.7\package output\container-stacking-standalone.zip --data-dir data_container_stacking --branch-code JKT64
```

The data directory must be inside the project and contain the nine CSV filenames
used by the input TOML. The ZIP includes those CSVs, so selecting a folder in the
browser is unnecessary. The current BigYard data lives directly in
`data_container_stacking`; archived CSVs in its subfolders are excluded.

## Project launcher

Double-click `stacking_ui/open_setup.cmd` on Windows, or run the following from
the project root.

```powershell
.\.venv\Scripts\python.exe -m stacking_ui
```

The launcher reads the current project TOML files and opens the setup page
in an Edge window. It uses local Node.js and `playwright-core`, including the
installed Codex runtime when available. Each editor shows its loaded file and offers
**Load from TOML** to replace its contents in the editor.

1. Under **Yard and inbound data**, **Use files in the project folder** is
   selected by default. Use **Input configuration** to load another input TOML
   or edit `branch_code`. Open **Dataset files** to review or edit the configured CSV paths.
   Relative paths start in `config/container_stacking`, and the CSVs must be inside the project.
   Choose **Choose files in the browser** to select the nine UTF-8 CSVs yourself.
   Either source lets you mark a dataset explicitly empty. Open **CSV column
   mappings** below the cards to edit or load a mapping. Use TOML syntax when
   editing text values in either editor.
2. Under **Simulation settings**, edit the prefilled values in **Placement
   settings**. Each editor's **Save** button writes its values to the
   corresponding project TOML.
3. Use **Go to yard preview**, then click **Generate preview**. The top-down map uses a compact schematic layout.
   `POS_X` and `POS_Y` determine the general arrangement, with near-aligned blocks
   grouped into rows and columns and excessive distances replaced by compact gaps.
   Blocks sharing a position form a compact cluster. Original coordinates still
   supply simulation distances, and stack tiles keep their 20 ft proportions.
   Hold **Alt** while scrolling over the map, or use the zoom
   slider or **−** and **+** buttons to adjust its size. Right-click and drag
   to pan the map. Select any stack to inspect
   its tiers and assigned parameters. Stack colors show
   the yard plan, and the numbers show occupied tiers over capacity. **Yard tier
   gaps** lists slots with open gaps. Before starting a branch, **Fill gaps with dummy
   containers** can temporarily fill gaps the simulator can repair safely.
   Select a stack on the yard map and click **Add dummy container** to add one
   temporary tier above its highest occupied tier. An empty stack starts at tier 1.
   Choose **20 ft** to add a single-slot dummy. This size is unavailable above a
   40 ft container or dummy. Choose **40 ft** to add a dummy across a complete
   slot pair with level stack tops and room for another tier. Either slot can
   be selected. Stack details label these tiers **Dummy
   container**. They count as occupied and are excluded from the yard CSV.
   **Remove top container** removes the highest occupied tier after confirmation.
   If that container spans two slots, it must be on top in both slots. Removing
   a real container also removes it from the exported yard CSV.
   **Remove slot** marks the selected empty stack as removed for this preview.
   Occupied stacks cannot be removed until all tiers are empty.
   After a preview loads, **Reset simulator** appears in its header.
   Reset rebuilds the preview using the current data sources and settings. It asks for confirmation
   if the current run has progress or preview edits. **Input and yard issues**
   groups the other errors and warnings with their source files and row numbers.
   Skipped records appear as warnings. You can still run a branch with a usable
   yard and inbound queue.
   The initial
   yard can still be inspected when the inbound CSV is missing. The page also
   shows the incoming containers in a horizontal queue above the map. Click a card or
   Tab into the queue and use **Left Arrow** and **Right Arrow** to browse cards.
   **Home** and **End** jump to either end. Use **Find by container ID** to jump to a match.
   When tabbing into the queue, **Skip to simulation controls** moves focus to the placement controls. **Add container** appends
   a row to the selected branch for this preview. Enter a container ID and select
   20 ft or 40 ft. Open **Container details (optional)** to enter the same cargo,
   routing, vessel, and move-time fields shown on a focused card. Check **Dummy
   container** to have the simulator assign the ID and disable the optional
   details. Placed dummies are excluded from the yard CSV. Use **Edit container**
   on a focused, unprocessed card to update its details for this preview.
   Size, fill, condition, grade, and operation use dropdowns. Condition shows
   **0 / AV** for undamaged and **1 / DM / DMG** for damaged. A blank condition
   in the source data uses the undamaged class for placement. For a queued dummy,
   only the size can be edited. Use **Delete container**
   and confirm to remove an unprocessed row from this preview. Press **Enter** on a
   focused card to reach its actions. Use **Move to front** to make it next in line
   or **Move to end** to put it last. Hold a dragged card near either edge of the
   queue to scroll and release it at the insertion marker. On a focused card,
   press **Alt + Left Arrow** or **Alt + Right Arrow** to move it one place. The simulation
   follows the new order, including changes made between steps. **Save yard CSV**
   opens a Save As dialog for `containers.csv` with the yards in the preview,
   including placements completed so far.
   To queue a pickup, select the target on the yard map, choose **Add to shift plan**,
   then **Start planning** and **Stage shift plan**. The group queues any moves
   needed to reach the target, followed by its **Lift on / delete** card. If the
   target is already accessible, the group contains just the pickup. Execute the
   card or run the queue to remove the target from the simulated yard.
   RTG moves within a group stay in the same slot column. For a group with a
   lift-on order, an RTG, reach stacker (RS), or side loader (SL) first tries
   normal staging, then tries a yard location with the pyramid and weight checks
   relaxed. If neither works, it can use a temporary buffer row below the block.
   Reach stackers and side loaders need an open **Below** border at the buffer
   block and can use another block in the same branch. The buffer has no tier
   limit and a 40 ft container uses both slots. Each temporary placement adds a
   return move order after lift-on. Execute those orders under the normal
   placement rules to return the containers to their original block before the
   queue advances. Clear the buffer before saving a yard CSV.
4. The preview shows the suggested assignment for the current container. On a narrow screen,
   open **More actions** to reach manual input, traces, and run controls.
   Drag another card into the first remaining position to make it current and
   see its suggestion. **Use manual input** accepts coordinates inside the
   yard grid. Select a stack on the map and click **Use selected stack**, or use
   the **Block**, **Row**, **Slot**, and **Tier** dropdowns. **Auto-select open tier** starts on and picks the lowest
   unoccupied tier across the footprint. Turn it off to select a tier directly.
   **Use selected stack** fills in the stack, its lowest open tier, and the preferred
   reachable equipment. It prefers the block's RTG, then the closest loader or
   reach stacker in the block, then one from the nearest block. You can choose
   another reachable option.
   A 40 ft container uses a complete slot pair. The simulator asks for
   confirmation before replacing an occupant in the selected footprint.
   The picker also warns if either stack in the footprint contains a different container size.
   Choose **Equipment** for the selected stack. The block's RTG and any loaders or
   reach stackers that can reach the footprint appear under **Can reach this stack**.
   Ground equipment that cannot reach it appears disabled under **Cannot reach this stack**.
   The simulator selects a sole option automatically and updates the chosen equipment's
   location when the placement is committed. If no equipment can reach the stack,
   **Place using manual input** can still assign the container without equipment.
   **Use engine recommendation**
   returns to the engine's location, which **Place container** commits.
   **View trace** shows the engine recommendation and committed alternate, and
   **Save yard CSV** exports the actual placement. When a row is invalid or has no
   qualifying location, **Skip container** advances the queue. **Run** starts with
   the displayed assignment, then focuses the yard map on the next destination
   during the delay. **Delay (s)** defaults to 1 second. **Run to end** processes
   the queue without a delay. In either mode, select **Pause** to finish the
   current step and stop before the next one. Select **Run** or **Run to end**
   to continue from the next row. Keep the simulator tab visible during either
   run so the browser can keep the device awake. Each placement marks the
   destination on the map with its tier. A 40 ft stack
   spans both slots as one tile. Use **View assignment** to revisit completed
   rows or return to the current suggestion. The current container's map view
   focuses on its rank-1 candidate. Expand **Show calculation details** for the
   rejection reasons, parameter scores, and candidates in yard order.
   The map outlines locations that passed feasibility and parameter selection,
   with the chosen placement in purple and rank badges for the top five.
   Each 40 ft candidate has one outline across both slots. Select an outlined
   tile for the score breakdown and tier. Earlier traces overlay the current
   yard. The map
   becomes the final yard after the last row. Generate a fresh preview to restart.
5. After a branch finishes, use **Compare yard** to load a CSV in the same
   format as `containers.csv`. Select a block and then a slot in the linked
   placement maps to compare tier contents. Compare placements by container ID
   and review occupancy and parameter compliance for the yard and each block.
   Parameter compliance measures real containers only. Dummy tiers still count
   toward occupancy.

Existing draft JSON files work from the project root for batch use.

```powershell
.\.venv\Scripts\python.exe -m stacking_ui "path\to\stacking-scenario-draft.json"
```

Add `--bundle` to also write a ZIP beside the draft with the CSVs and portable TOML.
Folder drafts store the configured paths and read the files when you validate.
Browser-upload drafts include the selected CSV contents.

The launcher reads the project TOMLs on each page load and refreshes untouched
editors before generating a preview. Browser edits and alternate TOMLs stay
in their editors. **Reload project TOMLs** replaces all
three editors with the files on disk.

If you open `stacking_ui/static/index.html` directly, it uses cached defaults.
You can refresh that cache without opening Edge.

```powershell
.\.venv\Scripts\python.exe -m stacking_ui --refresh-defaults
```

Python builds the preview with the existing yard and CSV validation rules. The
launcher keeps the prepared yards in a local Python subprocess and calls
the same placement engine as the command-line program. Each branch advances
independently. In browser-upload mode, the selected uploads supply the CSVs.
Previews are limited to 2,000,000 tier cells per branch.

Each branch starts in filtered CSV order. Reordering applies to that branch
for the current preview. Generating a fresh preview restores CSV order.
Inbound records without branch coordinates
are included in each selected branch, matching the current importer. An
equipment-free yard can run with null equipment and a neutral equipment-distance
multiplier. Mobile equipment assigned to the yard is available before it has a
block location. Its first completed move sets its location in the simulation.
Blocks without equipment are flagged in the
preview. Existing import warnings and errors appear there too.

"Source rows" counts the uploaded records. "Loaded records" counts the result
after branch filtering, grouping, and latest equipment-history selection.

`scenario.prepare_scenario(payload)` returns the populated `Yard` objects and
normalized inputs used by the simulation. `public_preview(result)` converts the
initial state to the browser's review format.

Run the scenario tests with

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_stacking_scenario
```

Check the schematic layout's spacing, alignment, and coordinate preservation with:

```powershell
node --test tests/test_yard_map_layout.cjs
```

Run the inbound queue browser tests from the project root with the launcher's
Edge, Playwright, and Python dependencies.

```powershell
node --test tests/test_inbound_queue.cjs
```
