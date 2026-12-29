"""Search for container relocations on a detached copy of the yard layout."""

from __future__ import annotations

from collections.abc import Iterator, Set
from contextlib import ExitStack, contextmanager
from copy import copy, deepcopy
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from .block import Block
from .container import Container, DummyContainer
from .equipment import Equipment, Loader, RTG
from .feasibility.equipment_access import BlockBorderAccessPolicy, Position, ReceivingLocation
from .feasibility.placement_proposal import PlacementCoordinates, PlacementProposal
from .stack import Stack

if TYPE_CHECKING:
    from .yard import Yard

DEFAULT_SHIFT_MAX_MOVES = 100
DEFAULT_SHIFT_MAX_STATES = 5000
DEFAULT_SHIFT_MAX_PLACEMENT_CHECKS = 50000


@dataclass(frozen=True)
class ContainerShiftMove:
    container_id: str
    source: PlacementCoordinates
    destination: PlacementCoordinates
    equipment_code: str | None = None  # Inherit the plan's equipment when unset.
    equipment_only: bool = False


@dataclass(frozen=True)
class ContainerShiftPlan:
    target_container_id: str
    equipment_code: str
    moves: tuple[ContainerShiftMove, ...]
    default_move_equipment_code: str | None = None


@dataclass(frozen=True)
class ContainerClearanceLift:
    container_id: str
    source: PlacementCoordinates
    equipment_code: str
    reason: str


@dataclass(frozen=True)
class ContainerClearance:
    container_id: str
    source: PlacementCoordinates | None
    equipment_code: str | None
    lifts: tuple[ContainerClearanceLift, ...] = ()


class ShiftSearchLimitExceeded(RuntimeError):
    """The layout search exhausted its state or placement-check budget."""

    def __init__(self, message: str = "", *, kind: str = "states") -> None:
        super().__init__(message)
        self.kind = kind


def _shift_target(yard: Yard, container_id: str) -> tuple[Block, PlacementProposal]:
    if not isinstance(container_id, str) or not container_id.strip():
        raise ValueError("Container ID must be a non-empty string.")
    container = yard.containers.get(container_id)
    if container is None:
        raise ValueError(f"Container {container_id!r} is not registered in this yard.")
    try:
        branch, code, row, slot, tier = container.getCoordsInt()
        block = yard.getBlockByCode(branch, code)
        target = PlacementProposal(block.getId(), row, slot, tier, container.getContSize())
        if any(yard.getStack(*position).getContainer(tier) is not container for position in target.footprint):
            raise ValueError("Container does not occupy its recorded footprint.")
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise ValueError(f"Container {container_id!r} has an invalid yard location.") from error
    return block, target


def plan_container_clearance(
    yard: Yard, targets: list[tuple[str, str | None]], *, retrieve_targets: bool = True,
) -> tuple[list[ContainerClearance], str | None]:
    """Return a pickup order with every lift removed from a private yard layout."""
    working = deepcopy(yard)
    clearances = []
    lifted = set()
    for container_id, pickup_code in targets:
        if container_id in lifted:
            # An earlier pickup required this container to be staged.
            clearances.append(ContainerClearance(container_id, None, None))
            continue
        block, target = _shift_target(working, container_id)
        equipment = shift_equipment_for_block(working, block)
        if pickup_code is not None:
            selected = working._resolve_forced_equipment(pickup_code)
            pickups = [selected] if selected in equipment else []
        else:
            pickups = _preferred_equipment(block, equipment)
        if not pickups:
            return clearances, container_id
        planner = _ShiftPlanner(working, block, target, container_id, 0, 0, {}, pickups, None)
        order = planner.clearance_order()
        if order is None:
            return clearances, container_id
        pickup, lifts = order
        for lift in lifts:
            container = working.containers[lift.container_id]
            planner._remove(PlacementProposal(*lift.source, container.getContSize()))
            lifted.add(lift.container_id)
        if retrieve_targets:
            planner._remove(target)
        clearances.append(ContainerClearance(container_id, target.coordinates, pickup.getCode(), lifts))
    return clearances, None


def plan_container_shift(
    yard: Yard, container_id: str, equipment_code: str | None, max_moves: int, max_states: int,
    *, move_equipment: dict[tuple[str, int], str] | None = None, pickup_equipment_code: str | None = None,
    trace: dict | None = None, max_placement_checks: int = DEFAULT_SHIFT_MAX_PLACEMENT_CHECKS,
    protected_pickups: dict[str, str] | None = None, rtg_same_slot: bool = False,
) -> ContainerShiftPlan | None:
    if type(max_moves) is not int or max_moves < 0:
        raise ValueError("max_moves must be a non-negative integer.")
    if type(max_states) is not int or max_states < 1:
        raise ValueError("max_states must be a positive integer.")
    if type(max_placement_checks) is not int or max_placement_checks < 1:
        raise ValueError("max_placement_checks must be a positive integer.")
    if trace is not None:
        trace["move_limit_hit"] = False

    block, target = _shift_target(yard, container_id)

    overrides = {}
    for (move_id, occurrence), code in (move_equipment or {}).items():
        if move_id == container_id or move_id not in yard.containers or type(occurrence) is not int or occurrence < 1:
            raise ValueError("Choose equipment for a valid shift move.")
        equipment = yard._resolve_forced_equipment(code)
        source_id = equipment.getCoords()[0]
        branch_id = yard.getBlockByID(source_id).getBranch() if source_id else equipment.yard_branch
        if branch_id != block.getBranch():
            raise ValueError("Shift equipment must be in the target container's branch.")
        overrides[move_id, occurrence] = equipment

    target_equipment = shift_equipment_for_block(yard, block)
    forced_equipment = yard._resolve_forced_equipment(equipment_code) if equipment_code is not None else None
    if not target_equipment or (forced_equipment is not None and forced_equipment not in target_equipment):
        return None
    if pickup_equipment_code is not None:
        pickup = yard._resolve_forced_equipment(pickup_equipment_code)
        if pickup not in target_equipment:
            return None
        pickups = [pickup]
    elif forced_equipment is not None:
        pickups = [forced_equipment]
    else:
        pickups = _preferred_equipment(block, target_equipment)

    planner = _ShiftPlanner(yard, block, target, container_id, max_states, max_placement_checks,
                            overrides, pickups, forced_equipment, rtg_same_slot)
    for protected_id, code in (protected_pickups or {}).items():
        _, proposal = _shift_target(yard, protected_id)
        planner.protected_ids.add(protected_id)
        planner.protected_pickups.setdefault(proposal.block_id, []).append((proposal, yard._resolve_forced_equipment(code)))
    visited = {}
    blockers = planner.blockers()
    lower_bound = len(blockers | (planner._forced_ground_corridor() or set()))
    for moves_allowed in range(min(lower_bound, max_moves), max_moves + 1):
        planner.depth_cutoff = False
        found = planner.search(moves_allowed, {}, {}, visited)
        if found is not None:
            pickup, moves = found
            return _make_plan(container_id, pickup, moves, overrides)
        if not planner.depth_cutoff:
            # Increasing the depth cannot help when no path was cut short.
            break
    if trace is not None:
        trace["move_limit_hit"] = planner.depth_cutoff
    return None


def _make_plan(
    container_id: str, pickup: Equipment, moves: tuple[ContainerShiftMove, ...],
    overrides: dict[tuple[str, int], Equipment],
) -> ContainerShiftPlan:
    pickup_code = pickup.getCode()
    occurrences: dict[str, int] = {}
    default_move = None
    for move in moves:
        occurrence = occurrences.get(move.container_id, 0) + 1
        occurrences[move.container_id] = occurrence
        if default_move is None and (move.container_id, occurrence) not in overrides:
            default_move = move.equipment_code
    moves = tuple(replace(move, equipment_code=None) if move.equipment_code == pickup_code else move
                  for move in moves)
    return ContainerShiftPlan(container_id, pickup_code, moves, None if default_move == pickup_code else default_move)


def plan_inbound_shifts(
    yard: Yard, container: Container, max_moves: int, *, forced_equipment_code: str | None = None,
    parameter_score: float | None = None,
) -> tuple[ContainerShiftMove, ...] | None:
    """Find the fewest relocations that allow a previously unplaceable arrival."""
    if max_moves == 0 or not yard.hasEquipment():
        return None
    planner = _InboundShiftSearch(deepcopy(yard), container, forced_equipment_code, parameter_score)
    for limit in range(1, max_moves + 1):
        planner.depth_cutoff = False
        found = planner.search(limit, {}, False, {})
        if found is not None:
            return found
        if not planner.depth_cutoff:
            break
    return None


def shift_equipment_for_block(yard: Yard, block: Block) -> list[Equipment]:
    """List equipment that can work in the block, before checking a specific pickup."""
    policy = yard.border_access_policies.get(block.getId(), BlockBorderAccessPolicy())
    has_ground_entry = policy.above or policy.below or policy.left or policy.right
    candidates = []
    rtg = block.getRTG()
    if rtg is not None and rtg.getCoords()[0] == block.getId():
        candidates.append(rtg)
    if has_ground_entry:
        for loader in yard.loadersForBlock(block):
            source_id = loader.getCoords()[0]
            if not source_id and loader.yard_branch == block.getBranch():
                candidates.append(loader)
            elif source := yard.blocks_by_id.get(source_id):
                if source.getBranch() == block.getBranch() and source.getLoaders().count(loader) == 1:
                    candidates.append(loader)
    return candidates


def _preferred_equipment(block: Block, candidates: list[Equipment]) -> list[Equipment]:
    profiles: dict[str, Equipment] = {}
    for machine in candidates:
        if isinstance(machine, RTG):
            profiles["rtg"] = machine
        else:
            profile = "reach_stacker" if machine.is_reach_stacker else "loader"
            # Equipment with the same capabilities can use the same modeled routes.
            prior = profiles.get(profile)
            source_id = machine.getCoords()[0]
            key = (source_id != block.getId(), not source_id, machine.getCode())
            prior_source_id = prior.getCoords()[0] if prior is not None else ""
            if prior is None or key < (prior_source_id != block.getId(), not prior_source_id, prior.getCode()):
                profiles[profile] = machine
    return list(profiles.values())


def rtg_lane(block: Block, slot: int) -> dict[str, list[tuple[int, int]]]:
    return {block.getId(): [(row, slot) for row, stacks in enumerate(block.getSlots()) if slot < len(stacks)]}


class _RelocationSearch:
    def __init__(
        self, yard: Yard, blocks: dict[str, Block], max_states: int, max_placement_checks: int,
        forced_equipment: Equipment | None = None,
    ) -> None:
        self.yard = yard
        self.blocks = blocks
        self.states_left = max_states
        self.placement_checks_left = max_placement_checks
        self.feasibility = yard.feasibility
        self.rule = self.feasibility.equipment_access
        self.available_equipment = {block_id: shift_equipment_for_block(yard, block)
                                    for block_id, block in blocks.items()}
        self.relocation_equipment = {
            block_id: (_preferred_equipment(blocks[block_id], machines) if forced_equipment is None
                       else [machine for machine in machines if machine is forced_equipment])
            for block_id, machines in self.available_equipment.items()
        }
        self.layout_detached = False

    def _detach_layout(self) -> None:
        # Current-access checks only read the layout. Copy it before the first simulated lift.
        for block_id, block in self.blocks.items():
            snapshot = copy(block)
            snapshot.slots = [[copy(stack) for stack in row] for row in block.getSlots()]
            for _, _, stack in snapshot.iterStacks(slot_wise=False):
                stack.containers = stack.getContainers().copy()
            self.blocks[block_id] = snapshot
        # Rank assignments against the simulated stacks using the live assignment settings.
        self.assignment_yard = copy(self.yard)
        self.assignment_yard.blocks_by_id = self.blocks
        self.assignment_yard.blocks_by_code = {
            (block.getBranch(), block.getCode()): block for block in self.blocks.values()
        }
        branch_ids = {block.getBranch() for block in self.blocks.values()}
        self.assignment_yard.master_loaders = [
            loader for loader in self.yard.master_loaders
            if loader.getCoords()[0] in self.blocks
            or (not loader.getCoords()[0] and loader.yard_branch in branch_ids)
        ]
        self.layout_detached = True

    def _footprint(self, proposal: PlacementProposal) -> list[Stack]:
        return [self.blocks[block_id].getStack(row, slot) for block_id, row, slot in proposal.footprint]

    def _policy(self, block_id: str) -> BlockBorderAccessPolicy:
        return self.yard.border_access_policies.get(block_id, BlockBorderAccessPolicy())

    def _ground_pickup(
        self, machine: Loader, proposal: PlacementProposal, reachable: Set[Position],
    ) -> bool:
        settings = self.feasibility.settings
        limits = settings.reach_stacker_jump_limits if machine.is_reach_stacker else None
        return self.rule._can_serve(
            self.blocks[proposal.block_id],
            ReceivingLocation(proposal.row_index, proposal.slot_index, proposal.container_size),
            reachable, self._policy(proposal.block_id),
            twenty_foot_side_access=machine.is_reach_stacker and settings.reach_stacker_20ft_side_access,
            reach_stacker_jump_limits=self.rule._pickup_limits(limits),
        )

    def _is_top(self, container: Container, source: PlacementProposal) -> bool:
        return all(stack.occupiedHeight() == source.tier_index + 1 and stack.getContainer(source.tier_index) is container
                   for stack in self._footprint(source))

    def _movable_tops(self, block: Block) -> Iterator[tuple[Container, PlacementProposal]]:
        for row, slot, stack in block.iterStacks(slot_wise=False):
            tier = stack.occupiedHeight() - 1
            if tier < 0:
                continue
            container = stack.getContainerOrRaise(tier)
            size = container.getContSize()
            if (self.yard.containers.get(container.getId()) is not container or size not in ("20", "40")
                    or (size == "40" and stack.getEven())):
                continue
            proposal = PlacementProposal(block.getId(), row, slot, tier, size)
            if self._is_top(container, proposal):
                yield container, proposal

    def _remove(self, source: PlacementProposal) -> None:
        for stack in self._footprint(source):
            stack.removeContainer(source.tier_index)
            if stack.getMode() != "X":
                stack.setMode(self.yard._stackMode(stack.getContainers()))

    @contextmanager
    def _lift(self, container: Container, source: PlacementProposal) -> Iterator[None]:
        stacks = self._footprint(source)
        modes = [stack.getMode() for stack in stacks]
        try:
            self._remove(source)
            yield
        finally:
            for stack, mode in zip(stacks, modes):
                stack.replaceContainer(container, source.tier_index)
                stack.setMode(mode)

    def _destinations(
        self, machine: Equipment, container: Container, source: PlacementProposal, *, equipment_only: bool,
        rtg_same_slot: bool = False,
    ) -> Iterator[PlacementProposal]:
        locations = rtg_lane(self.blocks[source.block_id], source.slot_index) if rtg_same_slot and isinstance(machine, RTG) else None
        for assignment in self.assignment_yard._rankedAssignments(
            container, forced_equipment=machine, source=source.coordinates[:3],
            equipment_only=equipment_only, before_placement_check=self._count_placement_check, candidate_locations=locations,
        ):
            for coordinate in assignment.getCoords():
                yield PlacementProposal(*coordinate, source.container_size)

    def _count_placement_check(self) -> None:
        if self.placement_checks_left == 0:
            raise ShiftSearchLimitExceeded("Container shift search reached max_placement_checks.", kind="placements")
        self.placement_checks_left -= 1

    @contextmanager
    def _stage(self, container: Container, destination: PlacementProposal) -> Iterator[None]:
        stacks = self._footprint(destination)
        snapshots = [(stack, stack.getContainers().copy(), stack.getMode()) for stack in stacks]
        try:
            for stack in stacks:
                stack.addContainer(container, destination.tier_index,
                                   allow_overcapacity=destination.tier_index >= stack.getMaxTier())
            yield
        finally:
            for stack, contents, mode in snapshots:
                stack.containers[:] = contents
                stack.setMode(mode)

    def _reachable_pickups(
        self, block: Block, candidates: list[tuple[Container, PlacementProposal, list[Equipment]]],
    ) -> Iterator[tuple[Container, PlacementProposal, list[Equipment]]]:
        ground = None
        for container, proposal, machines in candidates:
            reachable = []
            for equipment in machines:
                if isinstance(equipment, Loader):
                    if ground is None:
                        ground = self.rule._reachable_ground(block, self._policy(block.getId()))
                    if not self._ground_pickup(equipment, proposal, ground):
                        continue
                reachable.append(equipment)
            if reachable:
                yield container, proposal, reachable


class _InboundShiftSearch(_RelocationSearch):
    def __init__(
        self, yard: Yard, container: Container, forced_equipment_code: str | None, parameter_score: float | None,
    ) -> None:
        super().__init__(yard, yard.blocks_by_id, DEFAULT_SHIFT_MAX_STATES, DEFAULT_SHIFT_MAX_PLACEMENT_CHECKS)
        self.assignment_yard = yard
        self.incoming = container
        self.parameter_score = parameter_score
        self.inbound_equipment = yard._resolve_forced_equipment(forced_equipment_code) if forced_equipment_code else None
        self.depth_cutoff = False
        self.original_locations: dict[Container, PlacementCoordinates] = {}

    def _pickups(self) -> Iterator[tuple[Container, PlacementProposal, list[Equipment]]]:
        # A cheap upper bound avoids scanning every destination for a container
        # heavier than all available supports in its branch.
        support_limits = self._staging_support_limits() if self.feasibility.settings.reject_heavier_on_lighter else None
        groups = []
        for block_id, block in self.blocks.items():
            machines = self.relocation_equipment[block_id]
            if not machines:
                continue
            candidates = []
            for container, proposal in self._movable_tops(block):
                weight = container.getWeight()
                if (support_limits is not None and weight is not None and
                        weight > support_limits.get((block.getBranch(), container.getContSize()), float("-inf"))):
                    continue
                candidates.append((container, proposal, machines))
            groups.extend(self._reachable_pickups(block, candidates))
        # Prefer a lift that frees a ground position when both plans take the same number of moves.
        yield from sorted(groups, key=lambda item: item[1].tier_index)

    def _staging_support_limits(self) -> dict[tuple[str, str], float]:
        settings = self.feasibility.settings
        overcapacity = settings.stack_capacity_mode != "feasibility"
        limits = {}
        for block in self.blocks.values():
            for _, _, stack in block.iterStacks(slot_wise=False):
                tier = stack.availableTierInt(allow_overcapacity=overcapacity)
                if tier is None:
                    continue
                mode = stack.getMode()
                support = stack.getTopContainer() if tier else None
                weight = support.getWeight() if support is not None else None
                limit = float("inf") if weight is None else weight
                if settings.max_support_weight_percent != 100:
                    limit = limit * settings.max_support_weight_percent / 100
                for size in ("20", "40"):
                    if mode in ("0", size) and (size == "20" or not stack.getEven()):
                        key = block.getBranch(), size
                        limits[key] = max(limits.get(key, float("-inf")), limit)
        return limits

    @contextmanager
    def _set_down(self, container: Container, destination: PlacementProposal, equipment: Equipment) -> Iterator[None]:
        prior = equipment.getCoords()
        prior_block = self.blocks.get(prior[0])
        next_block = self.blocks[destination.block_id]
        memberships = [(block, list(block.getLoaders())) for block in {prior_block, next_block} if block is not None]
        with self._stage(container, destination):
            try:
                self.yard.moveEquipment(equipment, destination.coordinates[:3])
                yield
            finally:
                equipment.coordinates = prior
                for block, loaders in memberships:
                    block.getLoaders()[:] = loaders

    def _receiving_locations(
        self, changes: dict[Container, PlacementCoordinates], loader_moved: bool,
    ) -> dict[str, list[tuple[int, int]] | None]:
        """Find where placement can change from the original, infeasible layout."""
        changed = {
            position for container, destination in changes.items()
            for coordinates in (self.original_locations[container], destination)
            for position in PlacementProposal(*coordinates, container.getContSize()).footprint
        }
        locations_by_block = {}
        tallied = {}
        incoming_40ft = self.incoming.getContSize() == "40"
        for block_id, row, slot in changed:
            block = self.blocks[block_id]
            if isinstance(self.inbound_equipment, RTG) and block.getRTG() is not self.inbound_equipment:
                continue
            if block.getRTG() is None or isinstance(self.inbound_equipment, Loader):
                locations_by_block[block_id] = None
                continue
            # A change can affect its receiving slot's adjacency across every row, plus the
            # neighboring footprints that might use this stack for pyramid support.
            stacks = block.getSlots()
            anchor, stride = (slot | 1, 2) if incoming_40ft else (slot, 1)
            positions = tallied.setdefault(block_id, set())
            positions.update((r, anchor) for r, slots in enumerate(stacks) if anchor < len(slots))
            positions.update((row, adjacent) for adjacent in (anchor - stride, anchor + stride)
                             if 0 <= adjacent < len(stacks[row]))
        if loader_moved and not isinstance(self.inbound_equipment, RTG):
            for block_id, block in self.blocks.items():
                if block.getRTG() is None or isinstance(self.inbound_equipment, Loader):
                    locations_by_block[block_id] = None
        slot_wise = self.yard.model.settings.scan_order == "slot_wise"
        locations_by_block.update({
            block_id: sorted(positions, key=lambda pair: (pair[1], pair[0]) if slot_wise else pair)
            for block_id, positions in tallied.items()
        })
        return locations_by_block

    def search(
        self, remaining: int, changes: dict[Container, PlacementCoordinates], loader_moved: bool, visited: dict,
    ) -> tuple[ContainerShiftMove, ...] | None:
        # Loader positions can change which machine the inbound assignment selects.
        key = frozenset(changes.items()), tuple(loader.getCoords() for loader in self.yard.master_loaders)
        if visited.get(key, -1) >= remaining:
            return None
        if self.states_left == 0:
            raise ShiftSearchLimitExceeded("Inbound shift search reached max_states.")
        visited[key] = remaining
        self.states_left -= 1
        if (changes or loader_moved) and next(self.yard._rankedAssignments(
            self.incoming, forced_equipment=self.inbound_equipment, equipment_only=self.inbound_equipment is not None,
            before_placement_check=self._count_placement_check,
            candidate_locations=self._receiving_locations(changes, loader_moved),
            parameter_score=self.parameter_score,
        ), None) is not None:
            return ()
        if remaining == 0:
            self.depth_cutoff = True
            return None
        for container, source, machines in self._pickups():
            original = self.original_locations.setdefault(container, source.coordinates)
            with self._lift(container, source):
                for machine in machines:
                    for destination in self._destinations(machine, container, source, equipment_only=True):
                        updated = changes.copy()
                        if destination.coordinates == original:
                            updated.pop(container, None)
                        else:
                            updated[container] = destination.coordinates
                        with self._set_down(container, destination, machine):
                            suffix = self.search(remaining - 1, updated, loader_moved or isinstance(machine, Loader), visited)
                        if suffix is not None:
                            return (ContainerShiftMove(container.getId(), source.coordinates, destination.coordinates,
                                                       machine.getCode(), equipment_only=True), *suffix)
        return None


class _ShiftPlanner(_RelocationSearch):
    def __init__(
        self, yard: Yard, target_block: Block, target: PlacementProposal, container_id: str, max_states: int,
        max_placement_checks: int, move_equipment: dict[tuple[str, int], Equipment],
        pickup_equipment: list[Equipment], forced_equipment: Equipment | None, rtg_same_slot: bool = False,
    ) -> None:
        blocks = {block.getId(): block for block in yard.blocks_by_id.values()
                  if block.getBranch() == target_block.getBranch()}
        super().__init__(yard, blocks, max_states, max_placement_checks, forced_equipment)
        self.target = target
        self.target_id = container_id
        self.depth_cutoff = False
        self.move_equipment = move_equipment
        self.equipment_only = forced_equipment is not None
        self.rtg_same_slot = rtg_same_slot
        self.pickup_equipment = pickup_equipment
        self.required_occurrences: dict[str, int] = {}
        for move_id, occurrence in move_equipment:
            self.required_occurrences[move_id] = max(occurrence, self.required_occurrences.get(move_id, 0))
        self.block_order = sorted(blocks, key=lambda block_id: (block_id != target.block_id, block_id))
        self.target_stacks = self._footprint(target)
        self.original_locations: dict[Container, PlacementCoordinates] = {}
        self.protected_ids: set[str] = set()
        self.protected_pickups: dict[str, list[tuple[PlacementProposal, Equipment]]] = {}

    def _detach_layout(self) -> None:
        super()._detach_layout()
        self.target_stacks = self._footprint(self.target)

    def blockers(self) -> set[Container]:
        return {
            container for stack in self.target_stacks
            for container in stack.getContainers()[self.target.tier_index + 1:]
            if container is not None
        }

    def _target_pickup(self) -> Equipment | None:
        block_id = self.target.block_id
        ground = None
        for machine in self.pickup_equipment:
            if isinstance(machine, RTG):
                return machine
            if ground is None:
                ground = self.rule._reachable_ground(self.blocks[block_id], self._policy(block_id))
            if self._ground_pickup(machine, self.target, ground):
                return machine
        return None

    def _required_pickups(self, machine: Equipment, above: set[Container]) -> Iterator[set[Container]]:
        """Bound each approach by the containers that must leave its working line."""
        if isinstance(machine, RTG):
            yield above
            return

        corridor = self._forced_ground_corridor()
        if corridor is not None:
            yield above | corridor
            return

        block_id = self.target.block_id
        rows = self.blocks[block_id].getSlots()
        settings = self.feasibility.settings
        use_sides = (machine.is_reach_stacker and self.target.container_size == "20"
                     and settings.reach_stacker_20ft_side_access)
        # Pickup jumps require the intervening stacks to fit below the target.
        # Ignore obstructions farther along the approach to keep the bound conservative.
        tier = self.target.tier_index
        height = (min(tier, settings.reach_stacker_jump_max_intervening_height)
                  if machine.is_reach_stacker and tier + 1 <= settings.reach_stacker_jump_max_target_height else 0)
        for row_step, slot_step, open_border in self.rule._approaches(self._policy(block_id), use_sides):
            row = self.target.row_index + row_step
            slots = tuple(slot + slot_step for _, _, slot in self.target.footprint)
            if 0 <= row < len(rows) and all(0 <= slot < len(rows[row]) for slot in slots):
                yield above | {
                    container for slot in slots for container in rows[row][slot].getContainers()[height:]
                    if container is not None
                }
            elif open_border:
                yield above

    def _forced_ground_corridor(self) -> set[Container] | None:
        """Find consecutive stacks that must empty before a closed-end ground pickup."""
        target = self.target
        block = self.blocks[target.block_id]
        policy = self._policy(target.block_id)
        if (target.container_size != "20" or target.tier_index != 0 or block.getRTG() is not None
                or self.feasibility.settings.reach_stacker_20ft_side_access or policy.left or policy.right):
            return None
        rows = block.getSlots()
        if policy.above and not policy.below and target.row_index == len(rows) - 1:
            preceding = range(target.row_index - 1, -1, -1)
        elif policy.below and not policy.above and target.row_index == 0:
            preceding = range(1, len(rows))
        else:
            return None
        required = set()
        for row in preceding:
            stack = rows[row][target.slot_index]
            if stack.occupiedHeight() == 0:
                break
            required.update(container for container in stack.getContainers() if container is not None)
            if stack.getContainer(0) is None:
                # Elevated containers may be picked over the next stack if the base is absent.
                break
        return required

    def _pickups(
        self, blockers: set[Container], required: set[Container] | None, progress: dict[str, int],
        *, target_block_only: bool = False, entry_first: bool = False,
    ) -> Iterator[tuple[Container, PlacementProposal, list[Equipment]]]:
        for block_id in (self.target.block_id,) if target_block_only else self.block_order:
            available = self.available_equipment[block_id]
            default_machines = self.relocation_equipment[block_id]
            if not available or (not default_machines and not self.move_equipment):
                continue
            block = self.blocks[block_id]
            candidates = []
            for container, proposal in self._movable_tops(block):
                if (container.getId() == self.target_id or container.getId() in self.protected_ids
                        or (required is not None and container not in required)):
                    continue
                move_id = container.getId()
                override = self.move_equipment.get((move_id, progress.get(move_id, 0) + 1))
                machines = [override] if override is not None else default_machines
                if not machines or (override is not None and override not in available):
                    continue
                candidates.append((container, proposal, machines))
            if not candidates:
                continue

            # Try vertical blockers first, then stacks near the target's approach.
            if entry_first:
                candidates.sort(key=lambda item: -abs(item[1].row_index - self.target.row_index))
            else:
                candidates.sort(key=lambda item: (
                    item[0] not in blockers,
                    abs(item[1].row_index - self.target.row_index) + abs(item[1].slot_index - self.target.slot_index),
                ))
            yield from self._reachable_pickups(block, candidates)

    def _approach_clearances(self, blockers: set[Container]) -> list[set[Container]]:
        # An available RTG needs only the vertical blockers removed.
        machines = self.pickup_equipment[:1] if isinstance(self.pickup_equipment[0], RTG) else self.pickup_equipment
        return [needed for machine in machines for needed in self._required_pickups(machine, blockers)
                if not any(isinstance(item, DummyContainer) and item.is_placeholder for item in needed)]

    def clearance_order(self) -> tuple[Equipment, tuple[ContainerClearanceLift, ...]] | None:
        """Find a lift order while testing pickup access only."""
        initial = self._approach_clearances(self.blockers())
        if not initial:
            return None
        mandatory = set.intersection(*initial)
        lifts = []
        with ExitStack() as simulated:
            while True:
                blockers = self.blockers()
                if not blockers and (pickup := self._target_pickup()) is not None:
                    break
                approaches = self._approach_clearances(blockers)
                if not approaches:
                    return None
                minimum = min(map(len, approaches))
                preferred = set().union(*(needed for needed in approaches if len(needed) == minimum))
                candidate = next(self._pickups(blockers, preferred, {}, target_block_only=True,
                                               entry_first=bool(self._forced_ground_corridor())), None)
                if candidate is None:
                    candidate = next(self._pickups(blockers, None, {}, target_block_only=True), None)
                if candidate is None:
                    return None
                container, source, machines = candidate
                reason = "Above target" if container in blockers else "Clear pickup approach"
                lifts.append(ContainerClearanceLift(container.getId(), source.coordinates, machines[0].getCode(), reason))
                simulated.enter_context(self._lift(container, source))

        # Remove any optional lifts the first pass made while opening an indirect approach.
        for index in reversed(range(len(lifts))):
            if self.yard.containers[lifts[index].container_id] in mandatory:
                continue
            trial = lifts[:index] + lifts[index + 1:]
            if (available := self._replay_clearance(trial)) is not None:
                pickup, lifts = available
        return pickup, tuple(lifts)

    def _replay_clearance(
        self, lifts: list[ContainerClearanceLift],
    ) -> tuple[Equipment, list[ContainerClearanceLift]] | None:
        block_id = self.target.block_id
        machines = self.relocation_equipment[block_id]
        replayed = []
        with ExitStack() as simulated:
            for lift in lifts:
                container = self.yard.containers[lift.container_id]
                source = PlacementProposal(*lift.source, container.getContSize())
                if not self._is_top(container, source):
                    return None
                machine = machines[0]
                if not isinstance(machine, RTG):
                    ground = self.rule._reachable_ground(self.blocks[block_id], self._policy(block_id))
                    machine = next((item for item in machines if self._ground_pickup(item, source, ground)), None)
                    if machine is None:
                        return None
                replayed.append(replace(lift, equipment_code=machine.getCode()))
                simulated.enter_context(self._lift(container, source))
            if not self.blockers() and (pickup := self._target_pickup()) is not None:
                return pickup, replayed
        return None

    def _preserves_pickups(self, destination: PlacementProposal) -> bool:
        pickups = self.protected_pickups.get(destination.block_id, ())
        ground = None
        for proposal, equipment in pickups:
            if destination.tier_index > proposal.tier_index and any(
                position in proposal.footprint for position in destination.footprint
            ):
                return False
            if isinstance(equipment, Loader):
                if ground is None:
                    block_id = destination.block_id
                    ground = self.rule._reachable_ground(self.blocks[block_id], self._policy(block_id))
                if not self._ground_pickup(equipment, proposal, ground):
                    return False
        return True

    def search(
        self, remaining: int, changes: dict[Container, PlacementCoordinates], progress: dict[str, int],
        visited: dict[tuple[frozenset[tuple[Container, PlacementCoordinates]], frozenset[tuple[str, int]]], int],
    ) -> tuple[Equipment, tuple[ContainerShiftMove, ...]] | None:
        blockers = self.blockers()
        overrides_left = sum(occurrence - progress.get(move_id, 0)
                             for move_id, occurrence in self.required_occurrences.items())
        if not blockers and not overrides_left and (pickup := self._target_pickup()) is not None:
            return pickup, ()
        approaches = self._approach_clearances(blockers)
        if not approaches:
            return None
        if not remaining or overrides_left > remaining:
            self.depth_cutoff = True
            return None
        within_budget = [needed for needed in approaches if len(needed) <= remaining]
        if len(within_budget) < len(approaches):
            self.depth_cutoff = True
        if not within_budget:
            return None
        # With no spare moves, every lift must clear one of the required containers.
        required = set().union(*within_budget) if all(len(needed) == remaining for needed in within_budget) else None
        if required is not None:
            self.depth_cutoff = True

        # Include completed equipment choices so backtracking cannot skip a requested move.
        key = frozenset(changes.items()), frozenset(progress.items())
        if visited.get(key, -1) >= remaining:
            return None
        if self.states_left == 0:
            raise ShiftSearchLimitExceeded("Container shift search reached max_states.")
        visited[key] = remaining
        self.states_left -= 1

        if not self.layout_detached:
            self._detach_layout()
        for container, source, machines in self._pickups(blockers, required, progress):
            original = self.original_locations.setdefault(container, source.coordinates)
            move_id = container.getId()
            occurrence = progress.get(move_id, 0) + 1
            equipment_only = self.equipment_only or (move_id, occurrence) in self.move_equipment
            next_progress = progress | {move_id: occurrence} if occurrence <= self.required_occurrences.get(move_id, 0) else progress
            with self._lift(container, source):
                # Adding a container cannot open pickup access at the target. On
                # the last move, the lift must therefore expose it before staging.
                if remaining == 1 and (self.blockers() or self._target_pickup() is None):
                    self.depth_cutoff = True
                    continue
                tried_destinations = set()
                for equipment in machines:
                    for destination in self._destinations(
                        equipment, container, source, equipment_only=equipment_only, rtg_same_slot=self.rtg_same_slot,
                    ):
                        if destination in tried_destinations:
                            continue
                        tried_destinations.add(destination)
                        updated = changes.copy()
                        if destination.coordinates == original:
                            del updated[container]
                        else:
                            updated[container] = destination.coordinates
                        with self._stage(container, destination):
                            if not self._preserves_pickups(destination):
                                continue
                            suffix = self.search(remaining - 1, updated, next_progress, visited)
                        if suffix is not None:
                            pickup, moves = suffix
                            move = ContainerShiftMove(
                                move_id, source.coordinates, destination.coordinates, equipment.getCode(),
                                equipment_only=equipment_only,
                            )
                            return pickup, (move, *moves)
        return None
