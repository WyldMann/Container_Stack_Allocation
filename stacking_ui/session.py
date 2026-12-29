"""Handle stacking requests from the desktop launcher and the browser worker."""

from contextlib import redirect_stdout
from copy import copy
from dataclasses import asdict, replace
import base64
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from config.application.config_loader import ConfigurationError
from config.application.heuristic_settings import BlockStackingStart, StackingStartPreference
from config import DEFAULT_STACKING_INPUT_CONFIG_FILE
from config.application.input_config import load_input_config
from entities import ShiftSearchLimitExceeded
from entities.container import DummyContainer
from entities.feasibility.equipment_access import BlockBorderAccessPolicy
from entities.shift_planner import (
    DEFAULT_SHIFT_MAX_MOVES, DEFAULT_SHIFT_MAX_PLACEMENT_CHECKS, DEFAULT_SHIFT_MAX_STATES,
    plan_container_clearance, shift_equipment_for_block,
)
from repository.block_settings import (
    BlockSettings, access_policies, block_settings_csv, parse_block_priority_multiplier, read_block_settings,
    update_block_settings_csv,
)

from .comparison import compare_yard
from .configuration import PROJECT_ROOT, configuration, read_project_tomls, save_project_toml, validate_project_toml
from .scenario import prepare_scenario, public_branch, public_preview, tier_gap_view
from .simulation import Simulation, SimulationError, export_yard_csv, save_yard_csv
from .yard_view import block_dead_space, location_view, stack_view, stacking_start_view


def prepare_draft(draft):
    if not isinstance(draft, dict) or draft.get("version") != 1 or "files" not in draft:
        raise ConfigurationError("Expected a saved stacking scenario draft.")
    return prepare_scenario(draft)


def preview_document(scenario):
    return {"version": 1, "kind": "stacking-preview", **public_preview(scenario)}


def current_block_settings(yard, block_id):
    return BlockSettings(
        yard.border_access_policies.get(block_id, BlockBorderAccessPolicy()),
        yard.stacking_start_by_block.get(block_id),
        yard.block_priority_multipliers.get(block_id, 1.0),
    )


class SimulationSession:
    def __init__(self):
        self.simulation = None
        self.equipment_scope = "yard"
        self.yard_branches = []
        self.shift_plans = {}
        self.shift_clearances = {}

    def request(self, request):
        operation = request.get("op")
        if operation == "project_tomls":
            return read_project_tomls()
        if operation == "save_project_toml":
            return save_project_toml(request.get("key"), request.get("text"), request.get("expected"))
        if operation == "export_toml":
            text = request.get("text")
            path = validate_project_toml(request.get("key"), text)
            return {"name": path.name, "text": text}
        if operation == "yard_csv":
            return export_yard_csv(self.yard_branches)
        if operation == "save_yard_csv":
            return save_yard_csv(self.yard_branches)
        if operation == "update_block_access":
            return self.update_block_access(request)
        if operation == "update_block_stacking_start":
            return self.update_block_stacking_start(request)
        if operation == "update_block_priority_multiplier":
            return self.update_block_priority_multiplier(request)
        if operation in ("save_block_settings", "save_block_access"):
            return self.save_block_settings(request)
        if operation in ("restore_block_settings", "restore_block_access"):
            return self.write_block_settings(read_block_settings(request.get("text", "")))
        if operation in ("block_settings_csv", "block_access_csv"):
            return self.read_block_settings_csv()
        if operation == "bundled_csvs":
            return self.bundled_csvs()
        if operation == "preview":
            scenario = prepare_draft(request.get("draft"))
            self.simulation = Simulation(scenario)
            self.equipment_scope = scenario["equipment_scope"]
            self.shift_plans.clear()
            self.shift_clearances.clear()
            self.yard_branches = [branch for branch in scenario["branches"]
                                  if branch["yard"] is not None and branch["yard"].blocks_by_id]
            for branch in self.yard_branches:
                yard = branch["yard"]
                branch["saved_block_settings"] = {
                    block_id: current_block_settings(yard, block_id)
                    for block_id in yard.blocks_by_id
                }
            preview = preview_document(scenario)
            return {"preview": preview, "simulation": {
                "id": self.simulation.id, "branches": list(self.simulation.branches),
                "equipment_scope": self.equipment_scope,
                "allow_multiple_shifts": self.simulation.allow_multiple_shifts,
                "shift_plan_limits": {
                    "max_moves": DEFAULT_SHIFT_MAX_MOVES, "max_states": DEFAULT_SHIFT_MAX_STATES,
                    "max_placement_checks": DEFAULT_SHIFT_MAX_PLACEMENT_CHECKS,
                },
            }}
        if operation == "suggest" and self.simulation is not None:
            return self.simulation.suggest(
                request.get("id"), request.get("branch"), forced_equipment_code=request.get("forced_equipment_code"),
            )
        if operation == "manual_equipment" and self.simulation is not None:
            return self.simulation.manual_equipment(
                request.get("id"), request.get("branch"), request.get("suggestion_id"), request.get("destination"),
                preferred_first=request.get("preferred_first") is True,
            )
        if operation == "equipment_location" and self.simulation is not None:
            return self.simulation.equipment_location(request.get("id"), request.get("branch"), request.get("equipment"))
        if operation == "update_equipment_scope":
            return self.update_equipment_scope(request.get("id"), request.get("scope"))
        if operation == "relocate_equipment" and self.simulation is not None:
            branch = request.get("branch")
            result = self.simulation.relocate_equipment(request.get("id"), branch, request.get("equipment"),
                                                        request.get("block_id"), request.get("row"), request.get("slot"))
            self.shift_plans.pop(branch, None)
            self.shift_clearances.pop(branch, None)
            return result
        if operation == "container_pickup_access":
            yard = self._yard_for_pickup(request)
            plan = yard.planContainerShift(request.get("container_id"), max_moves=0)
            return {"accessible": plan is not None}
        if operation == "container_shift_plan":
            return self.container_shift_plan(request)
        if operation == "stage_container_shift_plan":
            code = request.get("branch")
            self._yard_for_pickup(request)
            deferred = request.get("deferred") is True
            plans = self.shift_clearances if deferred else self.shift_plans
            planned = plans.get(code)
            if planned is None or planned[0] != request.get("plan_id"):
                raise SimulationError("Calculate the current lift order first." if deferred
                                      else "Find staging locations for the current shift plan first.")
            staged = self.simulation.stage_shift_plan(request.get("id"), code, planned[1], deferred=planned[2])
            del plans[code]
            return staged
        if operation == "container_shift_clearance":
            return self.container_shift_clearance(request)
        if operation == "step" and self.simulation is not None:
            equipment = {"forced_equipment_code": request["forced_equipment_code"]} if "forced_equipment_code" in request else {}
            return self.simulation.step(request.get("id"), request.get("branch"), request.get("position"),
                                        request.get("suggestion_id"), request.get("alternate_rank"),
                                        request.get("manual_destination"), skip=request.get("skip", False), **equipment)
        if operation == "reorder_queue" and self.simulation is not None:
            return self.simulation.reorder_queue(request.get("id"), request.get("branch"), request.get("order"))
        if operation == "add_queue_row" and self.simulation is not None:
            return self.simulation.add_queue_row(request.get("id"), request.get("branch"), request.get("container_id"),
                                                 request.get("size"), request.get("dummy"), request.get("details"))
        if operation == "edit_queue_row" and self.simulation is not None:
            return self.simulation.edit_queue_row(request.get("id"), request.get("branch"), request.get("input_position"),
                                                 request.get("container_id"), request.get("size"), request.get("details"))
        if operation == "delete_queue_row" and self.simulation is not None:
            return self.simulation.delete_queue_row(request.get("id"), request.get("branch"), request.get("input_position"))
        if operation == "repair_tier_gaps":
            return self.repair_tier_gaps(request.get("id"), request.get("branch"))
        if operation in ("add_stack_dummy", "remove_stack_top", "remove_stack_slot", "queue_container_move"):
            return self.edit_stack(request, operation)
        if operation == "compare_yard":
            return self.compare_completed_yard(request)
        raise SimulationError("Generate a preview before running the simulation.")

    def update_equipment_scope(self, simulation_id, scope):
        simulation = self.simulation
        if simulation is None or simulation_id != simulation.id:
            raise SimulationError("Generate a fresh preview before changing equipment scope.")
        if scope not in ("yard", "block"):
            raise SimulationError("Choose whole-yard or assigned-block equipment scope.")
        if scope == self.equipment_scope:
            return {"equipment_scope": scope, "dead_space": {}}
        if simulation.has_pending_shifts():
            raise SimulationError("Finish staged shifts before changing equipment scope.")

        dead_space = {}
        for branch in self.yard_branches:
            yard = copy(branch["yard"])
            yard.equipment_scope = scope
            dead_space[branch["branch_code"]] = {
                block_id: block_dead_space(yard, block) for block_id, block in yard.blocks_by_id.items()
            }
        for branch in self.yard_branches:
            branch["yard"].equipment_scope = scope
            simulation.invalidate_suggestion(branch["branch_code"])
        self.equipment_scope = scope
        self.shift_plans.clear()
        self.shift_clearances.clear()
        return {"equipment_scope": scope, "dead_space": dead_space}

    def _yard_for_pickup(self, request):
        if self.simulation is None or request.get("id") != self.simulation.id:
            raise SimulationError("Generate a fresh preview before checking pickup access.")
        branch = next((item for item in self.yard_branches if item["branch_code"] == request.get("branch")), None)
        if branch is None:
            raise SimulationError("Select a branch with a yard.")
        return branch["yard"]

    @staticmethod
    def _shift_targets(yard, request):
        entries = request.get("targets")
        if not isinstance(entries, list) or not entries:
            raise SimulationError("Add at least one container to the shift plan.")
        targets = {}
        for entry in entries:
            if not isinstance(entry, dict):
                raise SimulationError("Supply a valid shift target.")
            container_id = entry.get("container_id")
            pickup = entry.get("pickup_equipment_code")
            if (not isinstance(container_id, str) or container_id not in yard.containers
                    or (pickup is not None and not isinstance(pickup, str))):
                raise SimulationError("Supply a container in this yard and a valid pickup equipment choice.")
            if container_id in targets:
                raise SimulationError("Add each target container only once.")
            if pickup is not None:
                yard._resolve_forced_equipment(pickup)
            targets[container_id] = pickup
        return targets

    def container_shift_clearance(self, request):
        yard = self._yard_for_pickup(request)
        code = request.get("branch")
        deferred = request.get("queue_moves") is True
        lift_on = deferred and request.get("lift_on") is True
        if deferred:
            entries = request.get("targets")
            self.simulation.check_shift_available(code, len(entries) if isinstance(entries, list) else 0)
        yard = self.simulation.projected_shift_yard(code, yard)
        targets = self._shift_targets(yard, request)
        clearances, failed = plan_container_clearance(yard, list(targets.items()), retrieve_targets=not deferred or lift_on)
        ordered = []
        for pickup in clearances:
            container = yard.containers[pickup.container_id]
            ordered.append({
                "container_id": pickup.container_id,
                "source": location_view(yard, pickup.source) if pickup.source is not None else None,
                "size": container.getContSize(),
                "equipment": pickup.equipment_code,
                "moves": [{
                    "container_id": lift.container_id, "size": yard.containers[lift.container_id].getContSize(),
                    "source": location_view(yard, lift.source), "equipment": lift.equipment_code, "reason": lift.reason,
                } for lift in pickup.lifts],
            })
        result = {"status": "ready" if failed is None else "no_plan", "targets": ordered, "failed_target": failed}
        if deferred:
            self.shift_clearances.pop(code, None)
            for target in ordered:
                target.pop("equipment")
                for move in target["moves"]:
                    move.pop("equipment")
            if failed is None and code in self.simulation.branches and (lift_on or any(target["moves"] for target in ordered)):
                plan_id = uuid4().hex
                staged_targets = [dict(target, lift_on=True) for target in ordered] if lift_on else ordered
                self.shift_clearances[code] = (plan_id, staged_targets, True)
                result["plan_id"] = plan_id
        return result

    def container_shift_plan(self, request):
        yard = self._yard_for_pickup(request)
        if "targets" not in request:
            return self._staged_shift_plan(yard, request)
        code = request.get("branch")
        projected = self.simulation.projected_shift_yard(code, yard, copy_always=True)
        targets = self._shift_targets(projected, request)
        choices = request.get("move_equipment", [])
        if not isinstance(choices, list) or any(
            not isinstance(choice, dict) or not isinstance(choice.get("target_container_id"), str)
            or choice["target_container_id"] not in targets for choice in choices
        ):
            raise SimulationError("Supply a target for each shift equipment choice.")
        results = []
        queue_moves = request.get("queue_moves") is True
        protected = ({target: machine for target, machine in self.simulation.queued_shift_pickups(code).items()
                      if machine is not None and target in projected.containers} if queue_moves else {})
        for container_id, pickup in targets.items():
            choices_for_target = [choice for choice in choices if choice["target_container_id"] == container_id]
            target_request = request | {"container_id": container_id, "pickup_equipment_code": pickup,
                                        "move_equipment": choices_for_target}
            result = self._staged_shift_plan(projected, target_request, apply=True,
                                             retrieve_target=not queue_moves, protected_pickups=protected,
                                             rtg_same_slot=True)
            if result["status"] != "ready":
                return result | {"failed_target": container_id}
            results.append(result | {"container_id": container_id})
            if queue_moves and result["moves"]:
                protected[container_id] = result["equipment"]
        response = {"status": "ready", "targets": results}
        self.shift_plans.pop(code, None)
        if code in self.simulation.branches and any(target["moves"] for target in results):
            plan_id = uuid4().hex
            self.shift_plans[code] = (plan_id, results, False)
            response["plan_id"] = plan_id
        return response

    @staticmethod
    def _staged_shift_plan(yard, request, *, apply=False, retrieve_target=True, protected_pickups=None, rtg_same_slot=False):
        container_id = request.get("container_id")
        pickup_equipment_code = request.get("pickup_equipment_code")
        max_moves = request.get("max_moves", DEFAULT_SHIFT_MAX_MOVES)
        max_states = request.get("max_states", DEFAULT_SHIFT_MAX_STATES)
        max_placement_checks = request.get("max_placement_checks", DEFAULT_SHIFT_MAX_PLACEMENT_CHECKS)
        choices = request.get("move_equipment", [])
        if not isinstance(choices, list):
            raise SimulationError("Supply equipment choices for individual shift moves.")
        overrides = {}
        for choice in choices:
            if (not isinstance(choice, dict) or not isinstance(choice.get("container_id"), str)
                    or type(choice.get("occurrence")) is not int or not isinstance(choice.get("equipment_code"), str)):
                raise SimulationError("Choose a container, move occurrence, and equipment code for each shift override.")
            key = (choice["container_id"], choice["occurrence"])
            if key in overrides:
                raise SimulationError("Choose one machine for each shift move.")
            overrides[key] = choice["equipment_code"]
        search_trace = {}
        limit = None
        try:
            plan = yard.planContainerShift(container_id, move_equipment=overrides, pickup_equipment_code=pickup_equipment_code,
                                           max_moves=max_moves, max_states=max_states, trace=search_trace,
                                            max_placement_checks=max_placement_checks, protected_pickups=protected_pickups,
                                            rtg_same_slot=rtg_same_slot)
        except ShiftSearchLimitExceeded as error:
            limit = {"kind": error.kind, "value": max_placement_checks if error.kind == "placements" else max_states}
            plan = None
        except RecursionError:
            limit = {"kind": "depth"}
            plan = None
        target = yard.containers[container_id]
        branch_id, block_code, row, slot, tier = target.getCoordsInt()
        target_block = yard.getBlockByCode(branch_id, block_code)
        pickup_codes = sorted(machine.getCode() for machine in shift_equipment_for_block(yard, target_block))
        if plan is None:
            if limit is None and search_trace.get("move_limit_hit"):
                limit = {"kind": "moves", "value": max_moves}
            if limit is not None:
                return {"status": "search_limit", "limit": limit, "pickup_equipment_codes": pickup_codes}
            return {"status": "no_plan", "pickup_equipment_codes": pickup_codes}
        moves = []
        occurrences = {}
        default_move = plan.default_move_equipment_code or plan.equipment_code
        for move in plan.moves:
            move_id = move.container_id
            occurrence = occurrences.get(move_id, 0) + 1
            occurrences[move_id] = occurrence
            source = yard.getBlockByID(move.source[0])
            equipment_codes = sorted(machine.getCode() for machine in shift_equipment_for_block(yard, source))
            equipment = move.equipment_code or plan.equipment_code
            recommended = default_move if (move_id, occurrence) in overrides else equipment
            moves.append({
                "container_id": move_id, "occurrence": occurrence, "size": yard.containers[move_id].getContSize(),
                "equipment": equipment, "equipment_codes": equipment_codes,
                "recommended_equipment": recommended if recommended in equipment_codes else None,
                "source": location_view(yard, move.source), "destination": location_view(yard, move.destination),
                "equipment_only": move.equipment_only,
            })
        result = {"status": "ready", "equipment": plan.equipment_code, "pickup_equipment_codes": pickup_codes,
                  "moves": moves}
        if apply:
            for move in plan.moves:
                block_id, source_row, source_slot, source_tier = move.source
                container, _ = yard.removeTopContainer(yard.getBlockByID(block_id), source_row, source_slot,
                                                      source_tier, move.container_id)
                machine = yard._resolve_forced_equipment(move.equipment_code or plan.equipment_code)
                yard.placeContainer(container, move.destination, machine, equipment_only=move.equipment_only)
            if retrieve_target:
                yard.removeTopContainer(target_block, row, slot, tier, target.getId())
                pickup = yard._resolve_forced_equipment(plan.equipment_code)
                yard.moveEquipment(pickup, (target_block.getId(), row, slot))
            result.update(source=location_view(yard, (target_block.getId(), row, slot, tier)),
                          size=target.getContSize())
        return result

    def update_block_access(self, request):
        simulation = self.simulation
        code = request.get("branch")
        if simulation is None or request.get("id") != simulation.id:
            raise SimulationError("Generate a fresh preview before changing block access.")
        branch = next((item for item in self.yard_branches if item["branch_code"] == code), None)
        if branch is None:
            raise SimulationError("Select a branch with a yard.")
        if code in simulation.last_steps:
            raise SimulationError("Block access is locked after this branch starts. Generate a fresh preview to change it.")
        records = request.get("policies")
        if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
            raise SimulationError("Supply block border access records.")
        policies = access_policies(records)
        yard = branch["yard"]
        if set(policies) - set(yard.blocks_by_id):
            raise SimulationError("Block border access refers to an unknown block in this branch.")
        yard.border_access_policies.update(policies)
        simulation.invalidate_suggestion(code)
        return {
            block_id: {**asdict(policy), "dead_space": block_dead_space(yard, yard.getBlockByID(block_id))}
            for block_id, policy in policies.items()
        }

    def _editable_block(self, request, setting):
        simulation = self.simulation
        code = request.get("branch")
        if simulation is None or request.get("id") != simulation.id:
            raise SimulationError(f"Generate a fresh preview before changing {setting.lower()}.")
        if not isinstance(code, str):
            raise SimulationError("Select a branch with a yard.")
        if code in simulation.last_steps:
            raise SimulationError(f"{setting} is locked after this branch starts. Generate a fresh preview to change it.")
        branch = next((item for item in self.yard_branches if item["branch_code"] == code), None)
        block_id = request.get("block_id")
        block = branch["yard"].blocks_by_id.get(block_id) if branch is not None and isinstance(block_id, str) else None
        if block is None:
            raise SimulationError("Select a block in this branch.")
        return branch["yard"], block

    def update_block_stacking_start(self, request):
        yard, block = self._editable_block(request, "Stacking start")
        block_id = block.getId()
        raw = request.get("preference")
        try:
            preference = StackingStartPreference(**raw) if raw is not None else None
        except (TypeError, ValueError, OverflowError) as error:
            raise SimulationError(str(error)) from error
        error = yard.stackingStartError(block, preference)
        if error:
            raise SimulationError(error)
        previous = yard.stackingStartForBlock(block)
        if preference is None:
            yard.stacking_start_by_block.pop(block_id, None)
        elif preference.axis == "off":
            yard.stacking_start_by_block[block_id] = BlockStackingStart()
        else:
            start = yard.stacking_start_by_block.get(block_id, BlockStackingStart())
            yard.stacking_start_by_block[block_id] = replace(start, **{preference.axis: preference})
        if yard.stackingStartForBlock(block) != previous:
            self.simulation.invalidate_suggestion(request["branch"])
        return stacking_start_view(yard, block)

    def update_block_priority_multiplier(self, request):
        yard, block = self._editable_block(request, "Block priority multiplier")
        try:
            multiplier = parse_block_priority_multiplier(request.get("block_priority_multiplier"))
        except ValueError as error:
            raise SimulationError(str(error)) from error
        block_id = block.getId()
        if multiplier != yard.block_priority_multipliers.get(block_id, 1.0):
            yard.block_priority_multipliers[block_id] = multiplier
            self.simulation.invalidate_suggestion(request["branch"])
        return multiplier

    def block_settings_path(self):
        settings = load_input_config(DEFAULT_STACKING_INPUT_CONFIG_FILE)
        path = settings.get("csv_files", {}).get(
            "block_settings", PROJECT_ROOT / "data_container_stacking" / "block_settings.csv")
        if not path.is_relative_to(PROJECT_ROOT) or path.suffix.lower() != ".csv":
            raise SimulationError("Choose a block settings CSV inside the project.")
        return path

    def read_block_settings_csv(self):
        path = self.block_settings_path()
        try:
            with path.open(encoding="utf-8", newline="") as stream:
                text = stream.read()
        except FileNotFoundError:
            text = block_settings_csv({})
        return {"name": path.name, "text": text}

    def write_block_settings(self, settings):
        path = self.block_settings_path()
        text = block_settings_csv(settings)
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, encoding="utf-8", mode="w", newline="", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(text)
                stream.close()
                temporary.replace(path)
            finally:
                stream.close()
                temporary.unlink(missing_ok=True)
        return {"name": path.name, "text": text}

    def save_block_settings(self, request):
        if self.simulation is None or request.get("id") != self.simulation.id:
            raise SimulationError("Generate a fresh preview before saving block settings.")
        branch = next((item for item in self.yard_branches if item["branch_code"] == request.get("branch")), None)
        block_id = request.get("block_id")
        if branch is None or not isinstance(block_id, str) or block_id not in branch["yard"].blocks_by_id:
            raise SimulationError("Select a known block in this branch to save its settings.")
        existing_csv = self.read_block_settings_csv()
        current = current_block_settings(branch["yard"], block_id)
        original = branch["saved_block_settings"][block_id]
        settings = read_block_settings(existing_csv["text"])
        previous = settings.get(block_id)
        start = current.stacking_start
        if start is None and (original.stacking_start is not None or (previous and previous.stacking_start is not None)):
            start = "inherit"
        settings[block_id] = replace(current, stacking_start=start)
        input_csv = None
        if "input_csv" in request:
            _, _, profiles, _ = configuration({"mapping_toml": request.get("mapping_toml")})
            input_csv = update_block_settings_csv(
                request["input_csv"], block_id, settings[block_id], profiles["block_settings"].columns,
            )
        saved = self.write_block_settings(settings) if current != original else existing_csv
        branch["saved_block_settings"][block_id] = current
        if input_csv is not None:
            saved = {**saved, "input_csv": input_csv}
        return saved

    def bundled_csvs(self):
        paths = load_input_config(DEFAULT_STACKING_INPUT_CONFIG_FILE)["csv_files"]
        paths.setdefault("block_settings", self.block_settings_path())
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            for path in sorted(set(paths.values())):
                if not path.is_relative_to(PROJECT_ROOT):
                    raise SimulationError("Bundled CSV paths must stay inside the project.")
                name = path.relative_to(PROJECT_ROOT).as_posix()
                if path == self.block_settings_path() and not path.exists():
                    archive.writestr(name, block_settings_csv({}))
                else:
                    archive.write(path, name)
        return {"name": "bundled-csvs.zip", "base64": base64.b64encode(buffer.getvalue()).decode("ascii")}

    def repair_tier_gaps(self, simulation_id, branch_code):
        if self.simulation is None or simulation_id != self.simulation.id:
            raise SimulationError("Generate a fresh preview before repairing tier gaps.")
        branch = next((item for item in self.yard_branches if item["branch_code"] == branch_code), None)
        if branch is None:
            raise SimulationError("This branch has no yard to repair.")
        if branch_code in self.simulation.last_steps:
            raise SimulationError("Generate a fresh preview to repair tier gaps before running the queue.")
        if not branch.get("tier_gap_repair_attempted"):
            yard = branch["yard"]
            yard.fillDummyContainer()
            yard.anomalyCheck()
            self.simulation.invalidate_suggestion(branch_code)
            branch["tier_gap_repair_attempted"] = True
        return public_branch(branch)

    def edit_stack(self, request, operation):
        simulation = self.simulation
        code = request.get("branch")
        if simulation is None or request.get("id") != simulation.id:
            raise SimulationError("Generate a fresh preview before editing the yard.")
        branch = next((item for item in self.yard_branches if item["branch_code"] == code), None)
        if branch is None:
            raise SimulationError("Select a branch with a yard.")
        yard = branch["yard"]
        block_code = request.get("block")
        block = next((item for item in yard.blocks_by_id.values() if item.getCode() == block_code), None)
        row, slot = request.get("row"), request.get("slot")
        rows = block.getSlots() if block is not None else []
        if (type(row) is not int or type(slot) is not int
                or not 1 <= row <= len(rows) or not 1 <= slot <= len(rows[row - 1])):
            raise SimulationError("Select a stack inside the yard grid.")
        edit_slots = {slot}
        if operation == "add_stack_dummy" and request.get("size") == "40":
            edit_slots.add(slot + 1 if slot % 2 else slot - 1)
        for shift in branch.get("temporary_shifts", ()):
            location = shift.order["destination"]
            if not location.get("buffer") and (location["block"], location["row"]) == (block_code, row):
                anchor = location["slot"]
                staged_slots = (anchor - 1, anchor) if shift.container.getContSize() == "40" else (anchor,)
                if edit_slots.intersection(staged_slots):
                    raise SimulationError("Finish the temporary shift return before editing this stack.")
            if request.get("container_id") == shift.order["target"]:
                raise SimulationError("Use the queued lift-on order for this temporary shift's target.")
        queued = None
        if operation == "remove_stack_slot":
            stack = rows[row - 1][slot - 1]
            if stack.occupiedHeight():
                raise SimulationError("Only an empty stack can be removed.")
            if stack.getMode() == "X":
                raise SimulationError("This slot is already removed.")
            stack.makeVoid()
            footprint = [stack]
            edit = {}
        elif operation in ("remove_stack_top", "queue_container_move"):
            tier = request.get("tier")
            container_id = request.get("container_id")
            if type(tier) is not int or tier < 1 or (container_id is not None and not isinstance(container_id, str)):
                raise SimulationError("Select the top container to remove.")
            tier -= 1
            if operation == "queue_container_move":
                queued, top, footprint = simulation.queue_container_move(
                    request.get("id"), code, block, row - 1, slot - 1, tier, container_id,
                )
            else:
                top, footprint = yard.removeTopContainer(block, row - 1, slot - 1, tier, container_id)
            edit = {"tier": tier + 1, "removed": True, "dummy": isinstance(top, DummyContainer),
                    "container_id": container_id, "parameter_compliance": block.parameterCompliance()}
        else:
            size = request.get("size")
            if size not in (None, "20", "40"):
                raise SimulationError("Choose 20 ft or 40 ft for a dummy container.")
            tier, footprint = yard.addDummyOnTop(
                block, row - 1, slot - 1, pair=size == "40",
                reserved_ids={item["container_id"] for item in branch["queue"]},
            )
            edit = {"tier": tier + 1, "dummy": True, "container_id": footprint[0].getContainerOrRaise(tier).getId()}
        if queued is None:
            simulation.invalidate_suggestion(code)
        counts, gaps = tier_gap_view(yard)
        stacks = [stack_view(stack, row, stack.getCoords()[2] + 1) for stack in footprint]
        return {
            "placement": {"block": block_code, "row": row, "slot": stacks[-1]["slot"], "stacks": stacks,
                          "dead_space": block_dead_space(yard, block), **edit},
            "counts": counts, "tier_gaps": gaps,
            **({"row": queued} if queued is not None else {}),
        }

    def compare_completed_yard(self, request):
        simulation = self.simulation
        branch_code = request.get("branch")
        if simulation is None or request.get("id") != simulation.id:
            raise SimulationError("Finish the current simulation before comparing yards.")
        if not isinstance(branch_code, str) or branch_code not in simulation.branches:
            raise SimulationError("Select a branch with a completed simulation.")
        branch = simulation.branches[branch_code]
        last_step = simulation.last_steps.get(branch_code)
        if last_step is None or last_step["row"]["position"] != len(branch["queue"]):
            raise SimulationError("Finish the inbound queue before comparing yards.")
        return compare_yard(branch, request.get("name"), request.get("text"))

    def handle_json(self, text):
        try:
            with redirect_stdout(sys.stderr):
                response = {"result": self.request(json.loads(text))}
        except (ValueError, OSError) as error:
            response = {"error": str(error)}
        return json.dumps(response, allow_nan=False)
