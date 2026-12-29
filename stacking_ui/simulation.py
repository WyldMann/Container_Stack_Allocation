"""Advance a prepared yard one inbound CSV row at a time."""

import csv
from copy import deepcopy
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from itertools import takewhile
from io import StringIO
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from entities import Container, Loader, RTG
from entities.bad_yard_data import PlacementRejected
from entities.container import DummyContainer, InboundDummyContainer
from entities.feasibility import PlacementFeasibility, PlacementProposal
from entities.feasibility.equipment_access import BlockBorderAccessPolicy, ReceivingLocation
from entities.shift_planner import (
    DEFAULT_SHIFT_MAX_STATES, ShiftSearchLimitExceeded, _shift_target, plan_inbound_shifts, rtg_lane, shift_equipment_for_block,
)
from filewriter import ContainerFileWriter
from repository.branch_repository import BranchDirectory
from utils import parse_optional_finite_float, strGeneralize

from .scenario import inbound_queue_row
from .yard_view import block_dead_space, block_equipment_codes, location_view, stack_view, stacking_start_view

USE_CURRENT_SUGGESTION = object()


CONTAINER_EXPORT_COLUMNS = {
    "container_id": "CONTNO", "branch_id": "BRANCH", "block_code": "BLOK",
    "row_no": "ROW", "slot_no": "SLOT", "tier_no": "TIER", "principal": "PRINCIPAL",
    "container_condition": "DMG_FLAG", "container_fill": "FULLMT",
    "operation_type": "OPERATION_TYPE", "container_size": "CONTSIZE",
    "container_grade": "CONT_GRADE", "pol": "POL", "pot": "POT", "pod": "POD",
    "vessel_operator": "VESSEL_OPERATOR", "vessel": "VESSEL", "voyage": "VOYAGE",
    "weight": "WEIGHT", "move_time": "MOVE_TIME",
}
INBOUND_DETAIL_CODES = (
    "container_fill", "container_condition", "container_grade", "operation_type", "principal",
    "pol", "pot", "pod", "vessel", "voyage", "vessel_operator",
)


class SimulationError(ValueError):
    """The request cannot be completed with the current simulation state."""


@dataclass(frozen=True)
class TemporaryShift:
    container: Container
    order: dict


@contextmanager
def _relaxed_staging(yard):
    feasibility = yard.feasibility
    settings = feasibility.settings
    pyramid_mode = settings.effective_stacking_safety_mode
    heavy_mode = settings.heavy_container_start_mode
    yard.feasibility = PlacementFeasibility(replace(
        settings, stacking_safety_mode="heuristic" if pyramid_mode in ("heuristic", "combined") else "off",
        reject_heavier_on_lighter=False,
        heavy_container_start_mode="off" if heavy_mode == "feasibility" else heavy_mode,
    ))
    try:
        yield
    finally:
        yard.feasibility = feasibility


def _require_rtg_lane(equipment, order):
    if isinstance(equipment, RTG):
        source, destination = order["source"], order["destination"]
        if (source["block"], source["slot"]) != (destination["block"], destination["slot"]):
            raise SimulationError("An RTG shift must stay in the same block and slot column.")


def _can_stage_temporarily(equipment):
    return isinstance(equipment, RTG) or isinstance(equipment, Loader) and equipment.equipment_type in ("RS", "SL")


def _queue_container_id(value, used_ids):
    if not isinstance(value, str) or not value.strip():
        raise SimulationError("Enter a container ID.")
    container_id = strGeneralize(value.strip())
    if container_id in used_ids:
        raise SimulationError("That container ID is already in the yard or inbound queue.")
    return container_id


def _queue_details(details):
    if details is None:
        return {}
    if not isinstance(details, dict) or any(not isinstance(value, str) for value in details.values()):
        raise SimulationError("Enter container details as text or numbers in the form.")
    fields = {field: strGeneralize(details[field].strip()) for field in INBOUND_DETAIL_CODES if field in details}
    fields.update({field: details[field].strip() for field in ("weight", "move_time") if field in details})
    if fields.get("container_fill", "") not in ("", "F", "E"):
        raise SimulationError("Choose Full or Empty, or leave that field blank.")
    if fields.get("weight") and parse_optional_finite_float(fields["weight"]) is None:
        raise SimulationError("Enter a finite weight.")
    return fields


def _queue_container(record):
    try:
        return Container(**record)
    except (ValueError, OverflowError, OSError) as error:
        raise SimulationError("Enter a valid move time, such as YYYY-MM-DD HH:MM.") from error


def _yard_move_record(container):
    return {
        "container_id": container.getId(), "container_size": container.getContSize(),
        "container_fill": container.getContFill(), "container_grade": container.getContGrade(),
        "container_condition": container.getContCondition(), "operation_type": container.getOpType(),
        "principal": container.getPrincipal(), "pol": container.getPol(), "pot": container.getPot(),
        "pod": container.getPod(), "vessel": container.getVessel(), "voyage": container.getVoyage(),
        "vessel_operator": container.getVesselOperator(), "move_time": container.getMoveTimeRaw(),
        "weight": container.getWeightRaw(),
    }


def _place_shift(yard, container, proposal, equipment, *, equipment_only):
    block = yard.getBlockByID(proposal.block_id)
    loader = equipment if isinstance(equipment, Loader) else None
    feasible = yard.feasibility.evaluate(
        container, block, proposal.row_index, proposal.slot_index,
        border_policy=yard.border_access_policies.get(block.getId()),
        loader=loader, forced_loader=loader if equipment_only else None,
        twenty_foot_side_access=yard.hasReachStacker(block), require_destination_access=True,
    )
    if feasible.coordinates != proposal.coordinates:
        raise SimulationError(f"{container.getId()} can no longer use its planned staging slot.")
    yard.placeContainer(container, proposal.coordinates, equipment, equipment_only=equipment_only)


def _apply_shift_order(yard, container_id, order):
    container = yard.containers.get(container_id)
    if container is None:
        raise SimulationError(f"{container_id} is missing from the planned pickup.")
    branch, code, row, slot, tier = container.getCoordsInt()
    source = {"block": code, "row": row + 1, "slot": slot + 1, "tier": tier + 1}
    equipment = yard._resolve_forced_equipment(order["equipment"])
    equipment_only = order.get("equipment_only", False)
    if source != order["source"] or yard.planContainerShift(container_id, equipment.getCode(), max_moves=0) is None:
        raise SimulationError(f"{container_id} is no longer accessible at its planned pickup.")
    source_block = yard.getBlockByCode(branch, code)
    location = order["destination"]
    block = yard.getBlockByCode(branch, location["block"])
    coordinates = (block.getId(), location["row"] - 1, location["slot"] - 1, location["tier"] - 1)
    from_proposal = PlacementProposal(source_block.getId(), row, slot, tier, container.getContSize())
    proposal = PlacementProposal(*coordinates, container.getContSize())
    equipment_block = yard.blocks_by_id.get(equipment.getCoords()[0])
    stacks = [yard.getStack(*position) for position in (*from_proposal.footprint, *proposal.footprint)]
    try:
        with yard._placementTransaction(container, stacks, (equipment, equipment_block, block)):
            _, footprint = yard.removeTopContainer(source_block, row, slot, tier, container_id)
            _place_shift(yard, container, proposal, equipment, equipment_only=equipment_only)
    except (ValueError, KeyError, IndexError) as error:
        yard.anomalyCheck()
        raise SimulationError(str(error)) from error
    source_placement = _pickup_view(yard, source_block, source, footprint, container)
    placement = _placement_view(yard, container, proposal, equipment)
    if equipment_block is not block:
        placement["equipment_updates"] = {
            item.getId(): block_equipment_codes(item) for item in (equipment_block, block) if item is not None
        }
    return source_placement, placement


def _pickup_view(yard, block, source, footprint, container):
    return {**source, "stacks": [stack_view(stack, source["row"], stack.getCoords()[2] + 1) for stack in footprint],
            "removed": True, "container_id": container.getId(), "dead_space": block_dead_space(yard, block),
            **({"dummy": True} if isinstance(container, DummyContainer) else {}),
            "parameter_compliance": block.parameterCompliance()}


def _inbound_shift_orders(yard, moves):
    return [{
        "container_id": move.container_id,
        "size": yard.containers[move.container_id].getContSize(),
        "source": location_view(yard, move.source),
        "destination": location_view(yard, move.destination),
        "equipment": move.equipment_code,
        "equipment_only": move.equipment_only,
    } for move in moves]


def _pickup_machines(yard, block, proposal):
    stacks = [yard.getStack(*position) for position in proposal.footprint]
    if any(stack.occupiedHeight() != proposal.tier_index + 1 for stack in stacks):
        return []
    rule = yard.feasibility.equipment_access
    settings = yard.feasibility.settings
    policy = yard.border_access_policies.get(block.getId(), BlockBorderAccessPolicy())
    position = ReceivingLocation(proposal.row_index, proposal.slot_index, proposal.container_size)
    machines = shift_equipment_for_block(yard, block)
    ground = rule._reachable_ground(block, policy) if any(isinstance(m, Loader) for m in machines) else set()
    return [machine for machine in machines if isinstance(machine, RTG) or rule._can_serve(
        block, position, ground, policy,
        twenty_foot_side_access=machine.is_reach_stacker and settings.reach_stacker_20ft_side_access,
        reach_stacker_jump_limits=rule._pickup_limits(settings.reach_stacker_jump_limits) if machine.is_reach_stacker else None,
    )]


def _apply_lift_on(yard, container_id, order):
    container = yard.containers.get(container_id)
    if container is None:
        raise SimulationError(f"{container_id} is missing from the planned pickup.")
    block, source = _shift_target(yard, container_id)
    location = location_view(yard, source.coordinates)
    machine = yard._resolve_forced_equipment(order["equipment"])
    if location != order["source"] or machine not in _pickup_machines(yard, block, source):
        raise SimulationError(f"{container_id} is no longer accessible at its planned pickup.")
    equipment_block = yard.blocks_by_id.get(machine.getCoords()[0])
    stacks = [yard.getStack(*position) for position in source.footprint]
    try:
        with yard._placementTransaction(container, stacks, (machine, equipment_block, block)):
            _, footprint = yard.removeTopContainer(block, *source.coordinates[1:], container_id)
            yard.moveEquipment(machine, source.coordinates[:3])
    except (ValueError, KeyError, IndexError) as error:
        yard.anomalyCheck()
        raise SimulationError(str(error)) from error
    placement = _pickup_view(yard, block, location, footprint, container)
    if equipment_block is not block:
        placement["equipment_updates"] = {
            item.getId(): block_equipment_codes(item) for item in (equipment_block, block) if item is not None
        }
    return placement


def _can_access_buffer(yard, block, equipment):
    if isinstance(equipment, RTG):
        return block.getRTG() is equipment
    policy = yard.border_access_policies.get(block.getId(), BlockBorderAccessPolicy())
    return yard.loaderCanWorkInBlock(equipment, block) and policy.below


def _buffer_destinations(yard, source, container, temporary, equipment):
    branch = container.getCoordsInt()[0]
    origin = yard.getBlockByCode(branch, source["block"])
    blocks = [origin]
    if isinstance(equipment, Loader):
        blocks.extend(block for block in yard.blocks_by_id.values() if block is not origin and block.getBranch() == branch)
    size = container.getContSize()
    for block in blocks:
        if not _can_access_buffer(yard, block, equipment):
            continue
        slots = [source["slot"]]
        if isinstance(equipment, Loader):
            width = len(block.getSlots()[-1])
            stride = 2 if size == "40" else 1
            slots = sorted(range(stride, width + 1, stride), key=lambda slot: abs(slot - source["slot"]))
        occupied = []
        for shift in temporary:
            location = shift.order["destination"]
            if location.get("buffer") and location["block"] == block.getCode():
                anchor = location["slot"]
                footprint = {anchor - 1, anchor} if shift.container.getContSize() == "40" else {anchor}
                occupied.append((footprint, location["tier"]))
        for slot in slots:
            footprint = {slot - 1, slot} if size == "40" else {slot}
            tier = 1
            for other, height in occupied:
                if footprint == other:
                    tier = max(tier, height + 1)
                elif footprint & other:
                    break
            else:
                yield {"block": block.getCode(), "row": len(block.getSlots()) + 1,
                       "slot": slot, "tier": tier, "buffer": True}


def _apply_temporary_shift(yard, container_id, order, temporary):
    container = yard.containers[container_id]
    equipment = yard._resolve_forced_equipment(order["equipment"])
    _require_rtg_lane(equipment, order)
    destination = order["destination"]
    if destination.get("buffer"):
        if destination not in _buffer_destinations(yard, order["source"], container, temporary, equipment):
            raise SimulationError("The temporary buffer changed. Calculate the move again.")
        source = _apply_lift_on(yard, container_id, order)
        pickup_block = yard.getBlockByID(equipment.getCoords()[0])
        buffer_block = yard.getBlockByCode(container.getCoordsInt()[0], destination["block"])
        yard.moveEquipment(equipment, (buffer_block.getId(), destination["row"] - 1, destination["slot"] - 1))
        placement = {**destination, "container_id": container_id, "size": container.getContSize(),
                     "equipment": equipment.getCode()}
        if pickup_block is not buffer_block:
            placement["equipment_updates"] = {block.getId(): block_equipment_codes(block) for block in (pickup_block, buffer_block)}
    else:
        with _relaxed_staging(yard):
            source, placement = _apply_shift_order(yard, container_id, order)
    return source, placement, TemporaryShift(container, order)


def _apply_shift_return(yard, shift, order):
    equipment = yard._resolve_forced_equipment(order["equipment"])
    _require_rtg_lane(equipment, order)
    container_id = shift.container.getId()
    if not order["source"].get("buffer"):
        return _apply_shift_order(yard, container_id, order)
    destination = order["destination"]
    source = {**order["source"], "removed": True, "container_id": container_id}
    branch = shift.container.getCoordsInt()[0]
    buffer_block = yard.getBlockByCode(branch, source["block"])
    if not _can_access_buffer(yard, buffer_block, equipment):
        raise SimulationError(f"{equipment.getCode()} can no longer reach the temporary buffer.")
    block = yard.getBlockByCode(branch, destination["block"])
    proposal = PlacementProposal(block.getId(), destination["row"] - 1, destination["slot"] - 1,
                                 destination["tier"] - 1, shift.container.getContSize())
    container = deepcopy(shift.container)
    equipment_block = yard.blocks_by_id.get(equipment.getCoords()[0])
    _place_shift(yard, container, proposal, equipment, equipment_only=True)
    placement = _placement_view(yard, container, proposal, equipment)
    if equipment_block is not block:
        placement["equipment_updates"] = {
            item.getId(): block_equipment_codes(item) for item in (equipment_block, block) if item is not None
        }
    return source, placement


def _plan_shift_returns(yard, temporary):
    """Find fully feasible returns in reverse staging order so buffer piles can be unloaded."""
    states_left = DEFAULT_SHIFT_MAX_STATES

    def search(working, index):
        nonlocal states_left
        if index < 0:
            return []
        if not states_left:
            raise SimulationError("The temporary shift return search reached its work limit.")
        states_left -= 1
        shift = temporary[index]
        source = shift.order["destination"]
        container_id = shift.container.getId()
        machine = working._resolve_forced_equipment(shift.order["equipment"])
        block = working.getBlockByCode(shift.container.getCoordsInt()[0], source["block"])
        row, slot = source["row"] - 1, source["slot"] - 1
        lifted = deepcopy(working)
        if source.get("buffer"):
            if not _can_access_buffer(working, block, machine):
                return None
            container = shift.container
        else:
            proposal = PlacementProposal(block.getId(), row, slot, source["tier"] - 1, shift.container.getContSize())
            if machine not in _pickup_machines(working, block, proposal):
                return None
            container, _ = lifted.removeTopContainer(lifted.getBlockByID(block.getId()), row, slot,
                                                     proposal.tier_index, container_id)
        origin = working.getBlockByCode(shift.container.getCoordsInt()[0], shift.order["source"]["block"])
        locations = rtg_lane(block, slot) if isinstance(machine, RTG) else {origin.getId(): None}
        for group in lifted._rankedAssignments(
            container, forced_equipment=lifted._resolve_forced_equipment(machine.getCode()), source=(block.getId(), row, slot),
            equipment_only=True, candidate_locations=locations,
        ):
            for coordinates in group.getCoords():
                order = {"container_id": container_id, "size": container.getContSize(), "source": source,
                         "destination": location_view(working, coordinates), "equipment": machine.getCode(),
                         "equipment_only": True}
                projected = deepcopy(working)
                try:
                    _apply_shift_return(projected, shift, order)
                except (PlacementRejected, SimulationError):
                    continue
                suffix = search(projected, index - 1)
                if suffix is not None:
                    return [order, *suffix]
        return None

    return search(yard, len(temporary) - 1)


def _preserves_lift_order(yard, destination, container, later, pickups):
    block_id = destination[0]
    proposal = PlacementProposal(*destination, container.getContSize())
    # Only the block receiving this container can lose access because of the set-down.
    with ExitStack() as restore:
        for position in proposal.footprint:
            stack = yard.getStack(*position)
            contents, mode = stack.getContainers().copy(), stack.getMode()
            restore.callback(stack.setMode, mode)
            restore.callback(stack.containers.__setitem__, slice(None), contents)
            stack.addContainer(container, proposal.tier_index, allow_overcapacity=True)
        for item, target, staged_here in later:
            if staged_here:
                item = yard.getBlockByID(block_id), proposal
            if item is not None:
                block, source = item
                if block.getId() == block_id:
                    if not _pickup_machines(yard, block, source):
                        return False
                    for position in source.footprint:
                        stack = yard.getStack(*position)
                        restore.callback(stack.replaceContainer, stack.getContainer(source.tier_index), source.tier_index)
                        stack.removeContainer(source.tier_index)
            if target is not None:
                block, source, equipment = target
                if block.getId() == block_id and not any(
                    equipment is None or machine.getCode() == equipment for machine in _pickup_machines(yard, block, source)
                ):
                    return False
        return all(block.getId() != block_id or any(
            equipment is None or machine.getCode() == equipment for machine in _pickup_machines(yard, block, source)
        ) for block, source, equipment in pickups)


def export_yard_csv(branches):
    if not branches:
        raise SimulationError("Generate a preview with a yard before saving containers.csv.")
    if any(shift.order["destination"].get("buffer") for branch in branches for shift in branch.get("temporary_shifts", ())):
        raise SimulationError("Finish the lift-on and buffer returns before saving containers.csv.")
    # Keep the prepared yard's mapping even if the project settings change later.
    profile = branches[0]["container_profile"]
    columns = {field: profile.columns.get(field, field) for field in CONTAINER_EXPORT_COLUMNS}
    headers = {column.strip().casefold(): column for column in columns.values()}
    for column in profile.filter_columns.values():
        headers.setdefault(column.strip().casefold(), column)
    buffer = StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(headers.values()))
    writer.writeheader()
    for branch in branches:
        directory = BranchDirectory(branch["inputs"]["terminal_branches"])
        branch_codes = directory.codes_by_id if profile.branch_kind == "code" else None
        container_writer = ContainerFileWriter("containers.csv", branch_codes=branch_codes)
        identity = directory.by_code[branch["branch_code"]]
        for record in container_writer.buildRows(branch["yard"]):
            row = {columns[field]: record[source] for field, source in CONTAINER_EXPORT_COLUMNS.items()}
            for field, column in profile.filter_columns.items():
                row[headers[column.strip().casefold()]] = identity[field]
            writer.writerow(row)
    return buffer.getvalue()


def save_yard_csv(branches):
    content = export_yard_csv(branches)
    try:
        from tkinter import TclError, Tk, filedialog
    except ImportError as error:
        raise SimulationError("Saving the yard CSV requires Python's Tk file dialog.") from error

    try:
        window = Tk()
        try:
            window.withdraw()
            window.attributes("-topmost", True)
            filename = filedialog.asksaveasfilename(
                parent=window, title="Save yard CSV", initialfile="containers.csv",
                defaultextension=".csv", filetypes=[("CSV files", "*.csv")],
            )
        finally:
            window.destroy()
    except TclError as error:
        raise SimulationError(f"Could not open the Save yard CSV dialog. {error}") from error
    if not filename:
        return None

    path = Path(filename)
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        temporary.write_text(content, encoding="utf-8", newline="")
        temporary.replace(path)
    return str(path)


def _number(value):
    return value if value is not None and isfinite(value) else None


def _manual_proposal(yard, size, destination):
    coordinates = {"block", "row", "slot", "tier"}
    if not isinstance(destination, dict) or destination.keys() - {"equipment"} != coordinates:
        raise SimulationError("Choose a block, row, slot, and tier.")
    block = next((block for block in yard.blocks_by_id.values() if block.getCode() == destination["block"]), None)
    indices = [destination[key] for key in ("row", "slot", "tier")]
    if block is None or any(type(index) is not int or index < 1 for index in indices):
        raise SimulationError("Choose a coordinate inside the yard grid.")
    row, slot, tier = (index - 1 for index in indices)
    if row >= len(block.getSlots()) or slot >= len(block.getSlots()[row]) or tier >= block.max_tier:
        raise SimulationError("Choose a coordinate inside the yard grid.")
    try:
        return PlacementProposal(block.getId(), row, slot, tier, size)
    except ValueError as error:
        raise SimulationError("Choose a complete 40 ft slot pair inside the yard grid.") from error


def _manual_equipment(yard, proposal, code):
    if code is None:
        if not yard.manualPlacementEquipment(proposal):
            return None
    else:
        block = yard.getBlockByID(proposal.block_id)
        for equipment in (block.getRTG(), *yard.loadersForBlock(block)):
            if equipment is not None and equipment.getCode() == code:
                return equipment
    raise SimulationError("Choose equipment available for the selected stack.")


def _placement_view(yard, container, proposal, equipment):
    block = yard.getBlockByID(proposal.block_id)
    return {
        **location_view(yard, proposal.coordinates),
        "container_id": container.getId(),
        "equipment": equipment.getCode() if equipment is not None else None,
        **({"dummy": True} if isinstance(container, DummyContainer) else {}),
        "parameter_compliance": block.parameterCompliance(),
        "dead_space": block_dead_space(yard, block),
        "stacks": [
            stack_view(yard.getStack(block_id, row, slot), row + 1, slot + 1)
            for block_id, row, slot in proposal.footprint
        ],
    }


def _inbound_container(branch, row):
    if row.get("yard_dummy"):
        return DummyContainer(container_id=row["container_id"], spans_pair=row["size"] == "40")
    container_type = InboundDummyContainer if row.get("dummy") else Container
    return container_type(**branch["inputs"]["inbound_containers"][row["input_position"] - 1])


def _calculation(yard, search, result):
    settings = yard.feasibility.settings
    prioritize_current_access = settings.prioritize_current_access
    destination_mode = settings.effective_destination_access_mode
    occupied_mode = settings.effective_occupied_access_mode
    score_destination = destination_mode == "heuristic"
    prioritize_destination = settings.prioritize_destination_access
    future_mode = settings.effective_future_access_mode
    candidates = result.sorted_candidate_evaluations if result is not None else []
    winner = candidates[0] if candidates else None
    winning_key = winner.ranking_key(prioritize_current_access, prioritize_destination) if winner else None
    ranked_by_location = {candidate.coordinates: (rank, candidate) for rank, candidate in enumerate(candidates, 1)}
    stacking_starts = {}
    qualified = []
    for coordinates in search["candidate_coordinates"]:
        rank, candidate = ranked_by_location[coordinates]
        access = candidate.equipment_access
        block_id = coordinates[0]
        if block_id not in stacking_starts:
            stacking_starts[block_id] = stacking_start_view(yard, yard.getBlockByID(block_id))["effective"]
        qualified.append({
            **location_view(yard, coordinates),
            "selected": candidate is winner,
            "rank": rank if rank <= 5 else None,
            "candidate_rank": rank,
            "parameters": [parameter.getId() for parameter in candidate.parameters],
            "equipment": candidate.equipment.getCode() if candidate.equipment is not None else None,
            "distance": _number(candidate.distance),
            "equipment_outside_block": candidate.distance == float("inf"),
            "mass_difference": _number(candidate.delta_container_mass),
            "mass_multiplier": _number(yard.model.deltaContainerMass(candidate.delta_container_mass)),
            "heavy_container_multiplier": candidate.heavy_container_multiplier,
            "slot_adjacency_multiplier": candidate.slot_adjacency_multiplier,
            "distance_multiplier": _number(yard.model.equipmentDistance(candidate.distance)),
            "cluster_multiplier": _number(candidate.size_cluster_multiplier),
            "destination_accessible": access.destination_accessible if access and destination_mode != "off" else None,
            "isolated_occupied_locations": len(access.isolated_occupied_locations) if access and occupied_mode != "off" else None,
            "isolated_future_locations": (
                len(access.isolated_locations) if access and future_mode != "off" else None
            ),
            "occupied_access_multiplier": candidate.occupied_access_multiplier,
            "destination_access_multiplier": candidate.destination_access_multiplier,
            "future_access_multiplier": candidate.future_access_multiplier,
            "stacking_safety_multiplier": candidate.stacking_safety_multiplier,
            "capacity_multiplier": candidate.capacity_multiplier,
            "overcapacity_tiers": candidate.overcapacity_tiers,
            "stacking_start_multiplier": candidate.stacking_start_multiplier,
            "stacking_start_row_multiplier": candidate.stacking_start_row_multiplier,
            "stacking_start_slot_multiplier": candidate.stacking_start_slot_multiplier,
            "block_priority_multiplier": candidate.block_priority_multiplier,
            "stacking_start": stacking_starts[block_id],
            "score": _number(candidate.evaluation_score),
        })
    return {
        "reject_heavier_on_lighter": settings.reject_heavier_on_lighter,
        "max_support_weight_percent": settings.max_support_weight_percent,
        "checked": search["checked"],
        "rejections": search["rejections"],
        "parameter_scores": [
            {"id": parameter_id, "name": yard.parameters[parameter_id].getName(), "score": _number(score)}
            for parameter_id, score in search["parameter_scores"].items()
        ],
        "max_parameter_score": _number(search["max_parameter_score"]),
        "candidate_count": len(qualified),
        "winning_score_ties": sum(candidate.ranking_key(prioritize_current_access, prioritize_destination) == winning_key
                                  for candidate in candidates),
        "prioritize_current_access": prioritize_current_access,
        "prioritize_destination_access": prioritize_destination,
        "enabled_multipliers": [
            name for name, enabled in (
                ("mass_multiplier", yard.model.enable_delta_container_mass),
                ("slot_adjacency_multiplier", settings.slot_adjacency_mode == "heuristic"),
                ("heavy_container_multiplier", settings.heavy_container_start_mode == "heuristic"
                 and result is not None and yard.feasibility.is_heavy_container(result.container)),
                ("distance_multiplier", yard.model.enable_equipment_distance and yard.hasEquipment()),
                ("cluster_multiplier", yard.model.enable_size_cluster),
                ("destination_access_multiplier", score_destination),
                ("occupied_access_multiplier", occupied_mode == "heuristic"),
                ("future_access_multiplier", future_mode == "heuristic"),
                ("stacking_safety_multiplier", settings.effective_stacking_safety_mode == "heuristic"),
                ("capacity_multiplier", settings.stack_capacity_mode == "heuristic"),
                ("stacking_start_row_multiplier", any(start["row"] is not None for start in stacking_starts.values())),
                ("stacking_start_slot_multiplier", any(start["slot"] is not None for start in stacking_starts.values())),
                ("block_priority_multiplier", any(candidate.block_priority_multiplier != 1.0 for candidate in candidates)),
            )
            if enabled
        ],
        "candidates": qualified,
    }


class Simulation:
    def __init__(self, scenario):
        self.id = uuid4().hex
        self.branches = {}
        self.allow_multiple_shifts = False
        self.last_steps = {}
        self._suggestions = {}
        if any(problem["severity"] == "error" and problem["dataset"] != "inbound_containers"
               for problem in scenario["issues"]):
            return
        for branch in scenario["branches"]:
            yard = branch["yard"]
            if (yard is not None and yard.blocks_by_id
                    and not any(problem["severity"] == "error" and problem["dataset"] != "inbound_containers"
                                for problem in branch["issues"])):
                self.branches[branch["branch_code"]] = branch

    def _active_branch(self, simulation_id, branch_code):
        if simulation_id != self.id:
            raise SimulationError("Generate a new preview to start a simulation.")
        if not isinstance(branch_code, str) or branch_code not in self.branches:
            raise SimulationError("This branch has no runnable inbound queue.")
        return self.branches[branch_code]

    def _processed(self, branch_code):
        step = self.last_steps.get(branch_code)
        return step["row"]["position"] if step else 0

    def _pending_shift_orders(self, branch_code):
        branch = self.branches.get(branch_code)
        return list(takewhile(lambda row: "shift_move" in row,
                              branch["queue"][self._processed(branch_code):])) if branch else []

    def has_pending_shifts(self):
        return any(branch.get("temporary_shifts") or self._pending_shift_orders(code)
                   for code, branch in self.branches.items())

    def projected_shift_yard(self, branch_code, yard, *, copy_always=False):
        pending = self._pending_shift_orders(branch_code)
        working = deepcopy(yard) if pending or copy_always else yard
        lifted = set()
        for row in pending:
            order = row["shift_move"]
            container_id = row["container_id"]
            if order.get("return_after_lift_on"):
                continue
            if order.get("deferred"):
                if order.get("lift_on") and container_id in lifted:
                    continue
                block, source = _shift_target(working, container_id)
                working.removeTopContainer(block, *source.coordinates[1:], container_id)
                lifted.add(container_id)
            else:
                _apply_shift_order(working, container_id, order)
        return working

    def queued_shift_pickups(self, branch_code):
        return {row["shift_move"]["target"]: row["shift_move"].get("pickup")
                for row in self._pending_shift_orders(branch_code)}

    def check_shift_available(self, branch_code, target_count):
        if self.branches.get(branch_code, {}).get("temporary_shifts"):
            raise SimulationError("Finish the lift-on and temporary shift returns before planning another shift.")
        if self.allow_multiple_shifts:
            return
        if target_count > 1:
            raise SimulationError("Choose one container for the shift plan.")
        if self._pending_shift_orders(branch_code):
            raise SimulationError("Finish the staged shift before planning another.")

    def stage_shift_plan(self, simulation_id, branch_code, targets, *, deferred=False):
        branch = self._active_branch(simulation_id, branch_code)
        self.check_shift_available(branch_code, sum(bool(target["moves"] or target.get("lift_on")) for target in targets))
        working = self.projected_shift_yard(branch_code, branch["yard"], copy_always=True)
        # A later target may already be lifted as a blocker when we stage its pickup.
        lift_targets = {target["container_id"]: working.containers.get(target["container_id"])
                        for target in targets if target.get("lift_on")}
        queue = branch["queue"]
        records = branch["inputs"].get("inbound_containers", [])
        processed = self._processed(branch_code)
        insertion = processed + len(self._pending_shift_orders(branch_code))
        orders, new_records = [], []
        group_count = 0
        lift_ons = 0
        for target in targets:
            moves = target["moves"]
            lift_on = target.get("lift_on", False)
            if not moves and not lift_on:
                continue
            group_count += 1
            lift_ons += int(lift_on)
            group = uuid4().hex
            for index, move in enumerate([*moves, None] if lift_on else moves, 1):
                pickup = move is None
                container_id = target["container_id"] if pickup else move["container_id"]
                container = lift_targets[container_id] if pickup else working.containers.get(container_id)
                if container is None:
                    raise SimulationError(f"{container_id} is missing from the yard. Calculate the lift order again.")
                record = _yard_move_record(container)
                if deferred:
                    details = {"deferred": True}
                    if pickup:
                        details["lift_on"] = True
                    if container_id in working.containers:
                        block, source = _shift_target(working, container_id)
                        if not _pickup_machines(working, block, source):
                            raise SimulationError(f"{container_id} can no longer be lifted in this order. Calculate the lift order again.")
                        details["initial_source"] = location_view(working, source.coordinates)
                        working.removeTopContainer(block, *source.coordinates[1:], container_id)
                else:
                    _apply_shift_order(working, container_id, move)
                    details = {"source": move["source"], "destination": move["destination"], "equipment": move["equipment"],
                               "equipment_only": move.get("equipment_only", False), "pickup": target["equipment"]}
                new_records.append(record)
                row = inbound_queue_row(record, insertion + len(new_records), len(records) + len(new_records),
                                        weight=container.getWeight())
                row.update(yard_move=True, dummy=isinstance(container, (DummyContainer, InboundDummyContainer)), shift_move={
                    "id": group, "target": target["container_id"],
                    "index": index, "total": len(moves), **details,
                })
                orders.append(row)
        if not orders:
            raise SimulationError("The shift plan has no move orders to stage.")
        pickups = self.queued_shift_pickups(branch_code) | {
            target["container_id"]: target.get("equipment") for target in targets if target["moves"]
        }
        for container_id, equipment in (() if deferred else pickups.items()):
            if (container_id in working.containers
                    and working.planContainerShift(container_id, equipment, max_moves=0) is None):
                raise SimulationError(f"The staged moves would block pickup of {container_id}. Find staging locations again.")

        tail = [dict(row, position=position) for position, row in enumerate(queue[insertion:], insertion + len(orders) + 1)]
        queue[insertion:] = [*orders, *tail]
        records.extend(new_records)
        branch["inputs"]["inbound_containers"] = records
        branch["summary"]["inbound_containers"] = len(queue)
        branch["summary"]["valid_inbound"] += len(orders)
        self.invalidate_suggestion(branch_code)
        return {"pending_queue": queue[processed:], "moves": len(orders) - lift_ons, "lift_ons": lift_ons, "groups": group_count}

    def add_queue_row(self, simulation_id, branch_code, container_id, size, dummy, details=None):
        branch = self._active_branch(simulation_id, branch_code)
        if size not in ("20", "40"):
            raise SimulationError("Choose a container size of 20 or 40 ft.")
        if type(dummy) is not bool:
            raise SimulationError("Choose whether this is a dummy container.")
        queue = branch["queue"]
        existing_records = branch["inputs"].get("inbound_containers", ())
        input_position = len(existing_records) + 1
        used_ids = branch["yard"].containers.keys() | {row["container_id"] for row in queue}
        if dummy:
            number = input_position
            container_id = f"DUMMY-INBOUND-{number}"
            while container_id in used_ids:
                number += 1
                container_id = f"DUMMY-INBOUND-{number}"
        else:
            container_id = _queue_container_id(container_id, used_ids)

        record = dict.fromkeys((*INBOUND_DETAIL_CODES, "weight", "move_time"), "")
        record.update(_queue_details(details), container_id=container_id, container_size=size)
        container = _queue_container(record)

        row = inbound_queue_row(record, len(queue) + 1, input_position, weight=container.getWeight())
        row.update(manual=True, dummy=dummy)
        branch["inputs"].setdefault("inbound_containers", []).append(record)
        queue.append(row)
        summary = branch["summary"]
        summary["inbound_containers"] = len(queue)
        summary["valid_inbound"] = summary.get("valid_inbound", 0) + 1
        return row

    def queue_container_move(self, simulation_id, branch_code, block, row, slot, tier, container_id):
        branch = self._active_branch(simulation_id, branch_code)
        yard = branch["yard"]
        if yard.planContainerShift(container_id, max_moves=0) is None:
            raise SimulationError("This container is not accessible for pickup.")
        container = yard.containers[container_id]
        record = _yard_move_record(container)
        queue = branch["queue"]
        previous = self.last_steps.get(branch_code)
        processed = previous["row"]["position"] if previous else 0
        locked = self._pending_shift_orders(branch_code)
        if any(item["container_id"] == container_id for item in locked):
            raise SimulationError("This container already has a locked move order.")
        processed += len(locked)
        pending = queue[processed:]
        existing = next((item for item in pending if item["container_id"] == container_id), None)
        records = branch["inputs"].get("inbound_containers", [])
        input_position = existing["input_position"] if existing else len(records) + 1
        queued = inbound_queue_row(record, processed + 1, input_position, weight=container.getWeight())
        queued.update(yard_move=True, dummy=isinstance(container, (DummyContainer, InboundDummyContainer)))
        if isinstance(container, DummyContainer):
            queued["yard_dummy"] = True
        tail = [dict(item, position=position) for position, item in enumerate(
            (item for item in pending if item is not existing), processed + 2
        )]

        # Validate and remove the full footprint before changing the queue.
        top, footprint = yard.removeTopContainer(block, row, slot, tier, container_id)
        if existing:
            records[input_position - 1] = record
            branch["yard_conflicts"].discard(input_position)
        else:
            records.append(record)
            branch["inputs"]["inbound_containers"] = records
        queue[processed:] = [queued, *tail]
        summary = branch["summary"]
        summary["inbound_containers"] = len(queue)
        summary["valid_inbound"] = summary.get("valid_inbound", 0) + int(not existing or existing["status"] != "pending")
        self.invalidate_suggestion(branch_code)
        return queued, top, footprint

    def edit_queue_row(self, simulation_id, branch_code, input_position, container_id, size, details=None):
        branch = self._active_branch(simulation_id, branch_code)
        queue = branch["queue"]
        if type(input_position) is not int:
            raise SimulationError("Select an inbound row to edit.")
        row = next((row for row in queue if row["input_position"] == input_position), None)
        if row is None:
            raise SimulationError("Select an inbound row to edit.")
        previous = self.last_steps.get(branch_code)
        processed = previous["row"]["position"] if previous else 0
        position = row["position"]
        if position <= processed:
            raise SimulationError("Processed containers cannot be edited.")
        if "shift_move" in row:
            raise SimulationError("Staged move orders are locked.")
        if size not in ("20", "40"):
            raise SimulationError("Choose a container size of 20 or 40 ft.")

        records = branch["inputs"]["inbound_containers"]
        record = dict(records[input_position - 1], container_size=size)
        if not row.get("dummy"):
            used_ids = branch["yard"].containers.keys()
            # A valid row can retain its ID even if a later duplicate was rejected at import.
            if row["status"] != "pending" or row["container_id"] != container_id:
                used_ids = used_ids | {other["container_id"] for other in queue if other is not row}
            record.update(_queue_details(details), container_id=_queue_container_id(container_id, used_ids))
        container = _queue_container(record)
        updated = row | inbound_queue_row(record, position, input_position,
                                          weight=container.getWeight(), sources=row["sources"])
        records[input_position - 1] = record
        queue[position - 1] = updated
        branch["yard_conflicts"].discard(input_position)
        branch["summary"]["valid_inbound"] += row["status"] != "pending"
        if position == processed + 1:
            self.invalidate_suggestion(branch_code)
        return updated

    def reorder_queue(self, simulation_id, branch_code, order):
        branch = self._active_branch(simulation_id, branch_code)
        queue = branch["queue"]
        previous = self.last_steps.get(branch_code)
        processed = previous["row"]["position"] if previous else 0
        remaining = {row["input_position"]: row for row in queue[processed:]}
        if (not isinstance(order, list) or len(order) != len(remaining)
                or any(type(key) is not int for key in order) or set(order) != remaining.keys()):
            raise SimulationError("The new order must include each remaining inbound row exactly once.")
        lock = [row["input_position"] for row in self._pending_shift_orders(branch_code)]
        if order[:len(lock)] != lock:
            raise SimulationError("Staged move orders stay at the front in their original order.")
        if order and order[0] != queue[processed]["input_position"]:
            self.invalidate_suggestion(branch_code)
        queue[processed:] = [dict(remaining[key], position=position)
                             for position, key in enumerate(order, processed + 1)]

    def delete_queue_row(self, simulation_id, branch_code, input_position):
        branch = self._active_branch(simulation_id, branch_code)
        records = branch["inputs"].get("inbound_containers", ())
        if type(input_position) is not int or not 1 <= input_position <= len(records):
            raise SimulationError("Select an inbound row to delete.")
        previous = self.last_steps.get(branch_code)
        processed = previous["row"]["position"] if previous else 0
        queue = branch["queue"]
        for index, row in enumerate(queue):
            if row["input_position"] != input_position:
                continue
            if index < processed:
                raise SimulationError("Processed containers cannot be deleted from the queue.")
            if "shift_move" in row:
                raise SimulationError("Staged move orders are locked.")
            queue.pop(index)
            for position in range(index, len(queue)):
                queue[position]["position"] = position + 1
            branch["summary"]["inbound_containers"] -= 1
            branch["summary"]["valid_inbound"] -= row["status"] == "pending"
            if index == processed:
                self.invalidate_suggestion(branch_code)
            return

    def invalidate_suggestion(self, branch_code):
        self._suggestions.pop(branch_code, None)

    def equipment_location(self, simulation_id, branch_code, equipment_code):
        yard = self._active_branch(simulation_id, branch_code)["yard"]
        equipment = yard._resolve_forced_equipment(equipment_code)
        block_id, row, slot = equipment.getCoords()
        if not block_id:
            return None
        return {"block_id": block_id, "block": yard.getBlockByID(block_id).getCode(), "row": row + 1, "slot": slot + 1}

    def relocate_equipment(self, simulation_id, branch_code, equipment_code, block_id, row, slot):
        yard = self._active_branch(simulation_id, branch_code)["yard"]
        if not isinstance(block_id, str) or block_id not in yard.blocks_by_id:
            raise SimulationError("Select a destination block in this yard.")
        if type(row) is not int or type(slot) is not int:
            raise SimulationError("Equipment row and slot must be integers.")
        grid = yard.getBlockByID(block_id).getSlots()
        if not 1 <= row <= len(grid):
            raise SimulationError(f"Row must be between 1 and {len(grid)} for the destination block.")
        slot_count = len(grid[row - 1])
        if not 1 <= slot <= slot_count:
            raise SimulationError(f"Slot must be between 1 and {slot_count} for the destination block.")
        equipment = yard._resolve_forced_equipment(equipment_code)
        source_id = equipment.getCoords()[0]
        yard.moveEquipment(equipment, (block_id, row - 1, slot - 1), explicit_relocation=True)
        self.invalidate_suggestion(branch_code)
        updates = {}
        for affected_id in {source_id, block_id} - {""}:
            block = yard.getBlockByID(affected_id)
            rtg = block.getRTG()
            updates[affected_id] = {
                "equipment_codes": block_equipment_codes(block),
                "rtg_code": rtg.getCode() if rtg is not None else None,
                "dead_space": block_dead_space(yard, block),
            }
        return {"equipment": equipment.getCode(), "blocks": updates}

    @staticmethod
    def _queue_shift_return(branch, shift, position):
        queue = branch["queue"]
        order = shift.order
        lift_on = next((index for index, row in enumerate(queue[position:], position)
                        if row.get("shift_move", {}).get("lift_on") and row["shift_move"]["id"] == order["id"]), None)
        if lift_on is None:
            raise SimulationError("Queue the target's lift-on before staging this temporary move.")
        # The most recently staged container returns first, directly after lift-on.
        insertion = lift_on + 1
        records = branch["inputs"].setdefault("inbound_containers", [])
        record = _yard_move_record(shift.container)
        row = inbound_queue_row(record, insertion + 1, len(records) + 1, weight=shift.container.getWeight())
        row.update(yard_move=True, dummy=isinstance(shift.container, (DummyContainer, InboundDummyContainer)), shift_move={
            "id": order["id"], "target": order["target"], "return_after_lift_on": True,
            "source": order["destination"], "equipment": order["equipment"],
        })
        tail = [dict(entry, position=index) for index, entry in enumerate(queue[insertion:], insertion + 2)]
        queue[insertion:] = [row, *tail]
        records.append(record)
        branch["summary"]["inbound_containers"] = len(queue)
        branch["summary"]["valid_inbound"] += 1

    @staticmethod
    def _update_return_destinations(branch, position, returns):
        queue = branch["queue"]
        for index, order in enumerate(returns, position):
            row = queue[index]
            queue[index] = dict(row, shift_move=dict(row["shift_move"], destination=order["destination"]))

    @staticmethod
    def _suggest_shift_return(branch, row):
        move = dict(row["shift_move"])
        row["shift_move"] = move
        suggestion = {"suggestion_id": uuid4().hex, "row": row, "calculation": None,
                      "forced_equipment_code": None, "recommended_equipment": move["equipment"]}
        temporary = branch.get("temporary_shifts", ())
        if not temporary or temporary[-1].container.getId() != row["container_id"]:
            row["reason"] = "The temporary staging order has changed."
            return suggestion
        returns = _plan_shift_returns(branch["yard"], temporary)
        if returns is None:
            row["reason"] = "No fully feasible return was found for the temporarily staged containers."
            return suggestion
        move.update(returns[0])
        suggestion["shift_returns"] = returns[1:]
        row["status"] = "suggested"
        return suggestion

    def _suggest_shift(self, branch, row, forced_code):
        yard = deepcopy(branch["yard"])
        move = dict(row["shift_move"])
        suggestion = {"suggestion_id": uuid4().hex, "row": row, "calculation": None,
                      "forced_equipment_code": forced_code, "recommended_equipment": None}
        row["shift_move"] = move
        container_id = row["container_id"]
        if container_id not in yard.containers:
            row["reason"] = f"{container_id} is missing from the yard."
            return suggestion, None
        block, source = _shift_target(yard, container_id)
        move["source"] = location_view(yard, source.coordinates)
        available = _pickup_machines(yard, block, source)
        recommendation = available[0] if available else None
        machines = available
        if forced_code is not None:
            selected = yard._resolve_forced_equipment(forced_code)
            machines = [machine for machine in available if machine is selected]
        suggestion["recommended_equipment"] = recommendation.getCode() if recommendation else None
        if not machines:
            row["reason"] = (f"{forced_code} cannot lift {container_id} at its current location." if forced_code else
                             f"No available equipment can lift {container_id} at its current location.")
            return suggestion, None
        if move.get("lift_on"):
            move["equipment"] = machines[0].getCode()
            if temporary := branch.get("temporary_shifts"):
                _apply_lift_on(yard, container_id, move)
                returns = _plan_shift_returns(yard, temporary)
                if returns is None:
                    row["reason"] = "No fully feasible return was found for the temporarily staged containers."
                    move.pop("equipment")
                    return suggestion, None
                suggestion["shift_returns"] = returns
            row["status"] = "suggested"
            return suggestion, None

        pending = [entry for entry in self._pending_shift_orders(branch["branch_code"])[1:]
                   if not entry["shift_move"].get("return_after_lift_on")]
        lift_on = next((entry for entry in pending if entry["shift_move"].get("lift_on")
                        and entry["shift_move"]["id"] == move["id"]), None)
        temporary = branch.get("temporary_shifts", ())
        future = []
        lifted = {container_id}
        for entry in pending:
            order = entry["shift_move"]
            entry_id = entry["container_id"]
            item = _shift_target(yard, entry_id) if entry_id in yard.containers and entry_id not in lifted else None
            # A pickup for the current container will use the candidate staging location.
            future.append((item, order["target"] if order["index"] == order["total"] else None, order.get("pickup"),
                           order.get("lift_on") and entry_id == container_id))
            lifted.add(entry_id)
        protected = {}
        for entry in takewhile(lambda entry: "shift_move" in entry, reversed(branch["queue"][:row["position"]])):
            order = entry.get("shift_move")
            if (order and not order.get("return_after_lift_on") and order["index"] == order["total"]
                    and order["target"] in yard.containers):
                protected[order["target"]] = order.get("pickup")
        # A target that is itself due to move will be checked when its own lift comes up.
        unprotected = {entry["container_id"] for entry in pending} | {container_id}
        pickups = [(*_shift_target(yard, target_id), code) for target_id, code in protected.items()
                   if target_id not in unprotected]
        later = [(item, (*_shift_target(yard, target_id), code) if target_id in yard.containers
                  and target_id not in unprotected else None, staged_here) for item, target_id, code, staged_here in future]
        reserved = {position for item, _, _ in later if item is not None for position in item[1].footprint}
        temporary_footprints = set()
        for shift in temporary:
            if not shift.order["destination"].get("buffer"):
                _, staged = _shift_target(yard, shift.container.getId())
                temporary_footprints.update(staged.footprint)
        container, _ = yard.removeTopContainer(block, *source.coordinates[1:], container_id)
        tested = {}
        equipment_only = forced_code is not None
        strict_feasibility = yard.feasibility
        return_blocked = False

        def can_return(machine, destination, *, contingency):
            nonlocal return_blocked
            if lift_on is None or (not contingency and not temporary):
                return True
            # Prove a way to finish this group, using the buffer for any blockers still to lift.
            projected = deepcopy(yard)
            projected.feasibility = strict_feasibility
            staged = deepcopy(container)
            order = {**move, "destination": destination, "equipment": machine.getCode()}
            destination_id = yard.getBlockIDbyCode(staged.getCoordsInt()[0], destination["block"])
            destination_stack = (destination_id, destination["row"] - 1, destination["slot"] - 1)
            if not destination.get("buffer"):
                proposal = PlacementProposal(*destination_stack, destination["tier"] - 1,
                                             staged.getContSize())
                projected._commitPlacement(staged, proposal)
            projected.moveEquipment(projected._resolve_forced_equipment(machine.getCode()), destination_stack)
            returns = [*temporary]
            if contingency:
                returns.append(TemporaryShift(staged, order))
            for entry in takewhile(lambda entry: entry is not lift_on, pending):
                blocker_id = entry["container_id"]
                blocker = projected.containers[blocker_id]
                blocker_block, blocker_source = _shift_target(projected, blocker_id)
                pickup_location = location_view(projected, blocker_source.coordinates)
                future_move = next((
                    (equipment, buffer) for equipment in _pickup_machines(projected, blocker_block, blocker_source)
                    if _can_stage_temporarily(equipment)
                    for buffer in _buffer_destinations(projected, pickup_location, blocker, returns, equipment)
                ), None)
                if future_move is None:
                    return_blocked = True
                    return False
                equipment, buffer = future_move
                projected.removeTopContainer(blocker_block, *blocker_source.coordinates[1:], blocker_id)
                buffer_id = projected.getBlockIDbyCode(blocker_block.getBranch(), buffer["block"])
                projected.moveEquipment(equipment, (buffer_id, buffer["row"] - 1, buffer["slot"] - 1))
                returns.append(TemporaryShift(blocker, {"equipment": equipment.getCode(), "source": pickup_location,
                                                       "destination": buffer}))
            target_id = lift_on["container_id"]
            target_block, pickup = _shift_target(projected, target_id)
            if not _pickup_machines(projected, target_block, pickup):
                return_blocked = True
                return False
            projected.removeTopContainer(target_block, *pickup.coordinates[1:], target_id)
            if _plan_shift_returns(projected, returns) is None:
                return_blocked = True
                return False
            return True

        def rank(machine, *, contingency=False):
            locations = rtg_lane(block, source.slot_index) if isinstance(machine, RTG) else None
            for result in yard._rankedAssignments(
                container, forced_equipment=machine, source=source.coordinates[:3], equipment_only=equipment_only or contingency,
                candidate_locations=locations,
            ):
                candidates = []
                for candidate in result.sorted_candidate_evaluations:
                    coordinates = candidate.coordinates
                    proposal = PlacementProposal(*coordinates, container.getContSize())
                    if not contingency and temporary_footprints.intersection(proposal.footprint):
                        continue
                    if coordinates not in tested:
                        tested[coordinates] = not reserved.intersection(proposal.footprint) and _preserves_lift_order(
                            yard, coordinates, container, later, pickups,
                        )
                    if tested[coordinates] and can_return(machine, location_view(yard, coordinates), contingency=contingency):
                        candidates.append(candidate)
                if candidates:
                    return replace(result, sorted_candidate_evaluations=candidates)
            return None

        for machine in machines:
            result = rank(machine)
            contingency = False
            destination = None
            if result is None and lift_on is not None and _can_stage_temporarily(machine):
                contingency = True
                with _relaxed_staging(yard):
                    result = rank(machine, contingency=True)
                if result is None:
                    destination = next((buffer for buffer in _buffer_destinations(yard, move["source"], container, temporary, machine)
                                        if can_return(machine, buffer, contingency=True)), None)
            if result is None and destination is None:
                continue
            row["status"] = "suggested"
            move.update(equipment=machine.getCode(), equipment_only=equipment_only or contingency,
                        destination=destination if result is None else location_view(yard, result.getBestCoordinate()))
            if contingency:
                move["temporary"] = True
            if forced_code is None:
                suggestion["recommended_equipment"] = machine.getCode()
            if result is not None:
                search = {"checked": sum(len(slots) for block in yard.blocks_by_id.values() for slots in block.getSlots()),
                          "rejections": {}, "parameter_scores": result.parameter_scores,
                          "max_parameter_score": result.max_parameter_score, "candidate_coordinates": result.getCoords()}
                suggestion["calculation"] = _calculation(yard, search, result)
            return suggestion, result
        row["reason"] = ("No temporary staging plan leaves a fully feasible return after lift-on." if return_blocked else
                         f"No staging location keeps the lift order open for {container_id}.")
        return suggestion, None

    def suggest(self, simulation_id, branch_code, *, forced_equipment_code=None):
        branch = self._active_branch(simulation_id, branch_code)
        cached = self._suggestions.get(branch_code)
        previous_suggestion = cached[0] if cached is not None else None
        if previous_suggestion is not None and previous_suggestion["forced_equipment_code"] == forced_equipment_code:
            return previous_suggestion
        previous = self.last_steps.get(branch_code)
        index = previous["row"]["position"] if previous else 0
        if index == len(branch["queue"]):
            return None
        row = dict(branch["queue"][index])
        if row.get("shift_move", {}).get("return_after_lift_on"):
            suggestion = self._suggest_shift_return(branch, row)
            self._suggestions[branch_code] = (suggestion, None)
            return suggestion
        if row.get("shift_move", {}).get("deferred"):
            suggestion, result = self._suggest_shift(branch, row, forced_equipment_code)
            if forced_equipment_code is not None and previous_suggestion is not None:
                suggestion["recommended_equipment"] = previous_suggestion["recommended_equipment"]
            self._suggestions[branch_code] = (suggestion, result)
            return suggestion
        if move := row.get("shift_move"):
            suggestion = {
                "suggestion_id": uuid4().hex, "row": dict(row, status="suggested"), "calculation": None,
                "forced_equipment_code": None, "recommended_equipment": move["equipment"],
            }
            self._suggestions[branch_code] = (suggestion, None)
            return suggestion
        yard = branch["yard"]
        if (row["input_position"] in branch.get("yard_conflicts", ())
                and row["container_id"] not in yard.containers):
            row.update(status="pending", reason=None)
        suggestion = {
            "suggestion_id": uuid4().hex, "row": row, "calculation": None,
            "forced_equipment_code": forced_equipment_code, "recommended_equipment": None,
        }
        result = None
        if row["status"] == "pending":
            container = _inbound_container(branch, row)
            search = {}
            try:
                result = yard.assignContainer(container, trace=search, forced_equipment_code=forced_equipment_code)
            except PlacementRejected as error:
                if forced_equipment_code is not None:
                    raise SimulationError(str(error)) from error
                row.update(status="unplaced", reason=str(error))
            else:
                calculation_yard = yard
                limit = yard.feasibility.settings.inbound_max_shifts
                attempts = []
                groups = sorted(search["parameter_group_sizes"], reverse=True) if limit and yard.hasEquipment() else []
                for score in groups:
                    if result is not None and score <= result.max_parameter_score:
                        break
                    attempt = {"score": score, "status": "no_plan"}
                    attempts.append(attempt)
                    try:
                        moves = plan_inbound_shifts(
                            yard, container, limit, forced_equipment_code=forced_equipment_code, parameter_score=score,
                        )
                    except ShiftSearchLimitExceeded:
                        attempt["status"] = "work_limit"
                        continue
                    if not moves:
                        continue
                    orders = _inbound_shift_orders(yard, moves)
                    projected = deepcopy(yard)
                    for order in orders:
                        _apply_shift_order(projected, order["container_id"], order)
                    projected_search = {}
                    projected_result = projected.assignContainer(
                        container, trace=projected_search, forced_equipment_code=forced_equipment_code, parameter_score=score,
                    )
                    if projected_result is not None:
                        attempt["status"] = "plan_found"
                        suggestion["inbound_shifts"] = orders
                        result, search, calculation_yard = projected_result, projected_search, projected
                        break
                if forced_equipment_code is not None and previous_suggestion is not None:
                    suggestion["recommended_equipment"] = previous_suggestion["recommended_equipment"]
                else:
                    recommended = result if forced_equipment_code is None else yard.assignContainer(container)
                    equipment = recommended.getBestEquipment() if recommended is not None else None
                    if equipment is not None:
                        suggestion["recommended_equipment"] = equipment.getCode()
                suggestion["calculation"] = _calculation(calculation_yard, search, result)
                if attempts:
                    suggestion["calculation"]["parameter_shift_attempts"] = attempts
                if result is None:
                    reason = (f"No stack qualified for {forced_equipment_code} under the current placement rules."
                              if forced_equipment_code is not None else
                              "No stack qualified under the current placement rules.")
                    if any(attempt["status"] == "work_limit" for attempt in attempts):
                        reason += " The relocation search reached its work limit."
                    elif attempts:
                        reason += f" No relocation plan was found within {limit} shifts."
                    row.update(status="unplaced", reason=reason)
                else:
                    row["status"] = "suggested"
        self._suggestions[branch_code] = (suggestion, result)
        return suggestion

    def _current_suggestion(self, simulation_id, branch_code):
        cached = self._suggestions.get(branch_code)
        return cached[0] if cached is not None else self.suggest(simulation_id, branch_code)

    def manual_equipment(self, simulation_id, branch_code, suggestion_id, destination, *, preferred_first=False):
        yard = self._active_branch(simulation_id, branch_code)["yard"]
        suggestion = self._current_suggestion(simulation_id, branch_code)
        if suggestion is None or suggestion_id != suggestion["suggestion_id"]:
            raise SimulationError("The current suggestion has changed.")
        if suggestion["calculation"] is None:
            raise SimulationError("Choose a valid inbound container.")
        proposal = _manual_proposal(yard, suggestion["row"]["size"], destination)
        equipment = yard.manualPlacementEquipment(proposal, preferred_first=preferred_first)
        return [item.getCode() for item in equipment]

    def step(
        self, simulation_id, branch_code, position, suggestion_id=None, alternate_rank=None, manual_destination=None,
        *, forced_equipment_code=USE_CURRENT_SUGGESTION, skip=False,
    ):
        branch = self._active_branch(simulation_id, branch_code)
        manual = manual_destination is not None
        choose_equipment = forced_equipment_code is not USE_CURRENT_SUGGESTION
        if type(position) is not int:
            raise SimulationError("An inbound queue position is required.")
        if type(skip) is not bool or (skip and (manual or alternate_rank is not None or choose_equipment)):
            raise SimulationError("Choose either to skip or to place the current inbound container.")
        if alternate_rank is not None and (type(alternate_rank) is not int or alternate_rank < 2 or not suggestion_id):
            raise SimulationError("Choose an alternate location from the current assignment.")
        if manual and (not suggestion_id or alternate_rank is not None):
            raise SimulationError("Choose one manual location for the current container.")
        if choose_equipment and suggestion_id is not None:
            raise SimulationError("Choose equipment before confirming the assignment.")

        previous = self.last_steps.get(branch_code)
        if previous and position == previous["row"]["position"]:
            if suggestion_id is not None and suggestion_id != previous["suggestion_id"]:
                raise SimulationError("The current suggestion has changed.")
            if skip != previous.get("skipped", False):
                raise SimulationError("This container has already been processed.")
            if alternate_rank is not None and alternate_rank != previous.get("alternate_rank"):
                raise SimulationError("This container has already been processed at a different location.")
            if manual and manual_destination != previous.get("manual_destination"):
                raise SimulationError("This container has already been processed at a different location.")
            previous_move = previous["row"].get("shift_move")
            if (choose_equipment and (not previous_move or previous_move.get("deferred"))
                    and forced_equipment_code != previous["forced_equipment_code"]):
                raise SimulationError("This container has already been processed with a different equipment choice.")
            return previous
        next_position = previous["row"]["position"] + 1 if previous else 1
        if position != next_position or position > len(branch["queue"]):
            raise SimulationError("That row is outside the next step of this simulation.")

        if choose_equipment:
            suggestion = self.suggest(simulation_id, branch_code, forced_equipment_code=forced_equipment_code)
        else:
            suggestion = self._current_suggestion(simulation_id, branch_code)
        if suggestion_id is not None and suggestion_id != suggestion["suggestion_id"]:
            raise SimulationError("The current suggestion has changed.")
        row = dict(suggestion["row"])
        outcome = {**suggestion, "row": row, "placement": None}
        if skip:
            if row.get("shift_move"):
                raise SimulationError("Only inbound containers can be skipped.")
            if row["status"] == "suggested":
                row.update(status="unplaced", reason="Skipped by user.")
            outcome.pop("inbound_shifts", None)
            outcome["skipped"] = True
            self.last_steps[branch_code] = outcome
            self.invalidate_suggestion(branch_code)
            return outcome
        result = self._suggestions[branch_code][1]
        yard = branch["yard"]
        source_id = None
        if move := row.get("shift_move"):
            if manual or alternate_rank is not None:
                raise SimulationError("Use the planned pickup for this lift-on order." if move.get("lift_on") else
                                      "Use the planned equipment and destination for this move order.")
            if row["status"] != "suggested":
                raise SimulationError(row["reason"])
            temporary = branch.get("temporary_shifts", ())
            if move.get("lift_on"):
                outcome["source_placement"] = _apply_lift_on(yard, row["container_id"], move)
                if returns := suggestion.get("shift_returns"):
                    self._update_return_destinations(branch, position, returns)
                    outcome["pending_queue"] = branch["queue"][position:]
                row["status"] = "removed"
            elif move.get("return_after_lift_on"):
                working = deepcopy(yard)
                try:
                    source, placement = _apply_shift_return(working, temporary[-1], move)
                except (ValueError, KeyError, IndexError) as error:
                    self.invalidate_suggestion(branch_code)
                    raise SimulationError(str(error)) from error
                branch["yard"] = working
                if len(temporary) > 1:
                    branch["temporary_shifts"] = temporary[:-1]
                    self._update_return_destinations(branch, position, suggestion["shift_returns"])
                    outcome["pending_queue"] = branch["queue"][position:]
                else:
                    branch.pop("temporary_shifts")
                outcome.update(placement=placement, source_placement=source)
                row["status"] = "placed"
            elif move.get("temporary"):
                working = deepcopy(yard)
                try:
                    source, placement, staged = _apply_temporary_shift(working, row["container_id"], move, temporary)
                except (ValueError, KeyError, IndexError) as error:
                    self.invalidate_suggestion(branch_code)
                    raise SimulationError(str(error)) from error
                self._queue_shift_return(branch, staged, position)
                branch["yard"] = working
                branch["temporary_shifts"] = [*temporary, staged]
                outcome.update(placement=placement, source_placement=source, pending_queue=branch["queue"][position:])
                row["status"] = "placed"
            else:
                _require_rtg_lane(yard._resolve_forced_equipment(move["equipment"]), move)
                source, placement = _apply_shift_order(yard, row["container_id"], move)
                outcome.update(placement=placement, source_placement=source)
                row["status"] = "placed"
            self.last_steps[branch_code] = outcome
            self.invalidate_suggestion(branch_code)
            return outcome
        if alternate_rank is not None and (result is None or alternate_rank > len(result.sorted_candidate_evaluations)):
            raise SimulationError("Choose an alternate location from the current assignment.")
        if manual:
            if suggestion["calculation"] is None:
                raise SimulationError("Choose a valid inbound container.")
            container = result.container if result is not None else _inbound_container(branch, row)
            if outcome.pop("inbound_shifts", None):
                search = {}
                direct = yard.assignContainer(container, trace=search, forced_equipment_code=suggestion["forced_equipment_code"])
                outcome["calculation"] = _calculation(yard, search, direct)
            proposal = _manual_proposal(yard, container.getContSize(), manual_destination)
            equipment = (_manual_equipment(yard, proposal, manual_destination["equipment"])
                         if "equipment" in manual_destination else None)
            source_id = equipment.getCoords()[0] if equipment is not None else None
            try:
                updates, displaced = yard.placeContainerManually(container, proposal, equipment)
            except PlacementRejected as error:
                raise SimulationError(str(error)) from error
            outcome["manual_destination"] = dict(manual_destination)
            outcome["placement"] = {
                **_placement_view(yard, container, proposal, equipment),
                "updated_stacks": [stack_view(stack, stack.getCoords()[1] + 1, stack.getCoords()[2] + 1) for stack in updates],
                "displaced": displaced,
                "manual": True,
            }
            row["status"] = "placed"
        elif result is not None:
            candidate = result.sorted_candidate_evaluations[alternate_rank - 1] if alternate_rank else result.getBestCandidate()
            coordinates = candidate.coordinates
            equipment = candidate.equipment
            shift_orders = suggestion.get("inbound_shifts", ())
            shift_updates = []
            if shift_orders:
                # Publish the yard only after every relocation and the inbound set-down succeed.
                yard = deepcopy(yard)
                try:
                    for order in shift_orders:
                        shift_updates.extend(_apply_shift_order(yard, order["container_id"], order))
                except SimulationError:
                    self.invalidate_suggestion(branch_code)
                    raise
                if equipment is not None:
                    equipment = yard._resolve_forced_equipment(equipment.getCode())
            source_id = equipment.getCoords()[0] if equipment is not None else None
            try:
                yard.placeContainer(result.container, coordinates, equipment, equipment_only=result.equipment_only)
            except PlacementRejected as error:
                if alternate_rank is not None or shift_orders:
                    self.invalidate_suggestion(branch_code)
                    raise SimulationError(str(error)) from error
                row.update(status="unplaced", reason=str(error))
            else:
                row["status"] = "placed"
                if alternate_rank is not None:
                    outcome["alternate_rank"] = alternate_rank
                proposal = PlacementProposal(*coordinates, result.container.getContSize())
                outcome["placement"] = _placement_view(yard, result.container, proposal, equipment)
                if shift_orders:
                    outcome["shift_placements"] = shift_updates
        if source_id is not None and outcome["placement"] is not None and source_id != proposal.block_id:
            outcome["placement"]["equipment_updates"] = {
                block_id: block_equipment_codes(yard.getBlockByID(block_id))
                for block_id in (source_id, proposal.block_id) if block_id
            }
        if "shift_placements" in outcome:
            branch["yard"] = yard
        self.last_steps[branch_code] = outcome
        self.invalidate_suggestion(branch_code)
        return outcome
