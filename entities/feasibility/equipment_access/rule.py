from collections import deque
from collections.abc import Iterable, Iterator, Set
from dataclasses import replace
from types import MappingProxyType

from ...block import Block
from ..placement_proposal import PlacementProposal
from .context import EquipmentAccessContext
from .models import (
    EquipmentAccessResult,
    BlockBorderAccessPolicy,
    Position,
    ReceivingLocation,
)


class EquipmentAccessRule:
    """Check ground equipment access and new isolation without modifying a block.

    Assumes contiguous stacks and a proposal that has already passed
    basic placement checks. Movement uses a single-cell grid model;
    vehicle dimensions and turning clearance are not modeled.
    """

    def __init__(self, *, allow_overcapacity: bool = False) -> None:
        self.allow_overcapacity = allow_overcapacity

    def inaccessible_tiers(
        self, block: Block, policy: BlockBorderAccessPolicy,
        *, overhead: bool = False, twenty_foot_side_access: bool = False,
        reach_stacker_jump_limits: tuple[int, int, int] | None = None,
    ) -> int:
        """Count vacant tier positions a machine cannot fill from the current layout."""
        rows = block.getSlots()
        vacancies = sum(
            stack.getContainers()[:stack.getMaxTier()].count(None) for row in rows for stack in row
        )
        if not vacancies:
            return 0

        ground = self._ground_positions(block) if not overhead else frozenset()
        row_lengths = tuple(map(len, rows))
        reachable = self._search_ground(row_lengths, ground, policy)
        fillable: dict[Position, int] = {}
        for location in self._receiving_locations(block):
            row, slot = location.row_index, location.slot_index
            footprint = ((row, slot),) if location.container_size == "20" else ((row, slot - 1), (row, slot))
            height = rows[row][slot].occupiedHeight()
            capacity = min(rows[r][s].getMaxTier() for r, s in footprint)
            if height >= capacity:
                continue
            limit = capacity if overhead else self._receiving_tier_limit(
                block, location, policy, ground, reachable, row_lengths, footprint, height, capacity,
                twenty_foot_side_access=twenty_foot_side_access,
                reach_stacker_jump_limits=reach_stacker_jump_limits,
            )
            for position in footprint:
                # An empty slot can be reachable as part of either size footprint.
                fillable[position] = max(fillable.get(position, 0), limit - height)
        return vacancies - sum(fillable.values())

    def _receiving_tier_limit(
        self, block, location, policy, ground, reachable, row_lengths, footprint, height, capacity,
        *, twenty_foot_side_access, reach_stacker_jump_limits,
    ) -> int:
        access = {"twenty_foot_side_access": twenty_foot_side_access, "receiving": True}
        if self._can_serve(block, location, frozenset(), policy, **access):
            return capacity
        if not self._can_serve(block, location, reachable, policy, **access,
                               reach_stacker_jump_limits=reach_stacker_jump_limits):
            return height
        if height + 1 == capacity:
            return capacity

        first_placement = None
        if height == 0:
            # Once the first tier is filled, the footprint stops being drivable ground.
            reachable = self._search_ground(row_lengths, ground, policy, frozenset(footprint))
            first_placement = PlacementProposal(
                block.getId(), location.row_index, location.slot_index, 0, location.container_size,
            )
        if self._can_serve(block, location, reachable, policy, **access):
            return capacity
        if reach_stacker_jump_limits is None or (first_placement is not None and not self._can_serve(
            block, location, reachable, policy, **access, proposal=first_placement,
            reach_stacker_jump_limits=reach_stacker_jump_limits,
        )):
            return height + 1
        # Clearance improves as the target grows, up to the absolute target tier y.
        return min(capacity, reach_stacker_jump_limits[1])

    def prepare_context(
        self, block: Block, policy: BlockBorderAccessPolicy,
        *, twenty_foot_side_access: bool = False,
        reach_stacker_jump_limits: tuple[int, int, int] | None = None,
        occupied_access_for_placement: bool = False,
    ) -> EquipmentAccessContext:
        """Prepare baseline data; reuse only while the block remains unchanged."""
        rows = block.getSlots()
        row_lengths = tuple(len(slots) for slots in rows)
        ground = self._ground_positions(block)
        children: dict[Position, set[Position]] = {}
        reachable = self._search_ground(row_lengths, ground, policy, children=children)
        receiving = frozenset(self._receiving_locations(block))
        accessible = frozenset(
            location for location in receiving
            if self._can_serve(block, location, reachable, policy,
                               twenty_foot_side_access=twenty_foot_side_access,
                               reach_stacker_jump_limits=reach_stacker_jump_limits, receiving=True)
        )
        occupied = self._occupied_locations(block, ground)
        protected_occupied = receiving.intersection(occupied) if occupied_access_for_placement else occupied
        occupied_jump_limits = (reach_stacker_jump_limits if occupied_access_for_placement
                                else self._pickup_limits(reach_stacker_jump_limits))
        accessible_occupied = frozenset(
            location for location in protected_occupied
            if self._can_serve(block, location, reachable, policy,
                               twenty_foot_side_access=twenty_foot_side_access,
                               reach_stacker_jump_limits=occupied_jump_limits,
                               receiving=occupied_access_for_placement)
        )
        return EquipmentAccessContext(
            block, policy, row_lengths, ground, reachable, receiving, accessible,
            accessible_occupied, self.allow_overcapacity, twenty_foot_side_access,
            reach_stacker_jump_limits, occupied_access_for_placement,
            MappingProxyType({position: frozenset(items) for position, items in children.items()}),
        )

    def can_grow_support(
        self, context: EquipmentAccessContext, support: ReceivingLocation, height: int, target: ReceivingLocation,
    ) -> bool:
        """Check whether this support can grow without taking away the target's approach."""
        if support not in context.accessible_locations:
            return False

        block = context.block
        grown = PlacementProposal(block.getId(), support.row_index, support.slot_index, height - 1,
                                  support.container_size)
        if not context.allow_overcapacity and any(
            block.getStack(row, slot).getMaxTier() < height for _, row, slot in grown.footprint
        ):
            return False

        blocked = frozenset((row, slot) for _, row, slot in grown.footprint if (row, slot) in context.ground)
        reachable = self._reachable_after(context, blocked) if blocked else context.reachable_ground
        access = {
            "receiving": True,
            "twenty_foot_side_access": context.twenty_foot_side_access,
            "reach_stacker_jump_limits": context.reach_stacker_jump_limits,
        }
        if not self._can_serve(block, target, reachable, context.policy, proposal=grown, **access):
            return False

        # The first tier was checked in the baseline. All later tiers share the
        # projected ground network, but each must clear the equipment's reach limits.
        current_height = block.getStack(support.row_index, support.slot_index).occupiedHeight()
        return all(
            self._can_serve(block, support, reachable, context.policy,
                            proposal=replace(grown, tier_index=tier_below), **access)
            for tier_below in range(current_height, height - 1)
        )

    def evaluate(
        self,
        block: Block,
        proposal: PlacementProposal,
        policy: BlockBorderAccessPolicy,
        *,
        context: EquipmentAccessContext | None = None,
        preserve_future_access: bool = True,
        preserve_occupied_access: bool = True,
        require_destination_access: bool = False,
        twenty_foot_side_access: bool = False,
        destination_side_access: bool | None = None,
        reach_stacker_jump_limits: tuple[int, int, int] | None = None,
        destination_can_jump: bool = True,
        occupied_access_for_placement: bool = False,
    ) -> EquipmentAccessResult:
        """Compare access before and after placement using the supplied capabilities."""
        self._validate_proposal(block, proposal)
        if context is None:
            context = self.prepare_context(
                block, policy, twenty_foot_side_access=twenty_foot_side_access,
                reach_stacker_jump_limits=reach_stacker_jump_limits,
                occupied_access_for_placement=occupied_access_for_placement,
            )
        elif (context.block is not block or context.policy != policy
              or context.allow_overcapacity != self.allow_overcapacity
              or context.twenty_foot_side_access != twenty_foot_side_access
              or context.reach_stacker_jump_limits != reach_stacker_jump_limits
              or context.occupied_access_for_placement != occupied_access_for_placement):
            raise ValueError("Equipment access context belongs to a different block, policy, or capability profile.")

        destination = ReceivingLocation(proposal.row_index, proposal.slot_index, proposal.container_size)
        destination_accessible = self._can_serve(
            block, destination, context.reachable_ground, policy,
            twenty_foot_side_access=(twenty_foot_side_access if destination_side_access is None
                                    else destination_side_access),
            reach_stacker_jump_limits=reach_stacker_jump_limits if destination_can_jump else None,
            receiving=True,
        )
        if ((require_destination_access and not destination_accessible)
                or not (preserve_occupied_access or preserve_future_access)):
            return EquipmentAccessResult(destination_accessible=destination_accessible)

        blocked = frozenset(
            (row_index, slot_index) for _, row_index, slot_index in proposal.footprint
            if (row_index, slot_index) in context.ground
        )
        if not blocked and reach_stacker_jump_limits is None:
            return EquipmentAccessResult(destination_accessible=destination_accessible)

        reachable_after = self._reachable_after(context, blocked) if blocked else context.reachable_ground
        lost_ground = context.reachable_ground - reachable_after if blocked else frozenset()
        ground_affected = self._affected_locations(lost_ground, distance=2 if reach_stacker_jump_limits else 1)
        affected = ground_affected
        if reach_stacker_jump_limits is not None:
            height_changes = ((row, slot) for _, row, slot in proposal.footprint)
            affected = affected | self._affected_locations(height_changes, distance=1)
        occupied = frozenset()
        if preserve_occupied_access:
            occupied = context.accessible_occupied_locations & affected
        receiving = context.accessible_locations & affected if preserve_future_access else frozenset()
        if receiving or (occupied and occupied_access_for_placement):
            removed, _ = self._receiving_changes(block, proposal, context)
            receiving = receiving - removed
            if occupied_access_for_placement:
                # The placement uses the destination's current receiving opportunity.
                occupied = occupied - removed - {destination}

        def lost_access(locations, jump_limits=None, *, receiving=False):
            return sorted(
                (location for location in locations
                 if not self._can_serve(block, location, reachable_after, policy,
                                        twenty_foot_side_access=twenty_foot_side_access,
                                        reach_stacker_jump_limits=jump_limits, proposal=proposal,
                                        receiving=receiving)),
                key=lambda location: (location.row_index, location.slot_index, location.container_size),
            )

        if reach_stacker_jump_limits is None:
            isolated = lost_access(occupied | receiving)
            isolated_occupied = tuple(location for location in isolated if location in occupied)
            isolated_receiving = tuple(location for location in isolated if location in receiving)
        else:
            occupied_jump_limits = (reach_stacker_jump_limits if occupied_access_for_placement
                                    else self._pickup_limits(reach_stacker_jump_limits))
            isolated_occupied = tuple(lost_access(
                occupied, occupied_jump_limits, receiving=occupied_access_for_placement,
            ))
            isolated_receiving = tuple(lost_access(receiving, reach_stacker_jump_limits, receiving=True))
        return EquipmentAccessResult(
            isolated_locations=isolated_receiving,
            destination_accessible=destination_accessible,
            isolated_occupied_locations=isolated_occupied,
        )

    @staticmethod
    def _pickup_limits(jump_limits: tuple[int, int, int] | None) -> tuple[int, int, int] | None:
        return None if jump_limits is None else (jump_limits[0], jump_limits[1], 0)

    @staticmethod
    def _affected_locations(positions: Iterable[Position], *, distance: int) -> set[ReceivingLocation]:
        """Find locations that could use a changed cell in their footprint or approach."""
        locations = set()
        for row, slot in positions:
            pair_anchor = slot if slot % 2 else slot + 1
            for offset in range(-distance, distance + 1):
                locations.add(ReceivingLocation(row + offset, slot, "20"))
                locations.add(ReceivingLocation(row + offset, pair_anchor, "40"))
                locations.add(ReceivingLocation(row, slot + offset, "20"))
        return locations

    @staticmethod
    def _occupied_locations(block: Block, ground: Set[Position]) -> Iterator[ReceivingLocation]:
        for row_index, slots in enumerate(block.getSlots()):
            for slot_index, stack in enumerate(slots):
                if (row_index, slot_index) in ground:
                    continue
                size = stack.getMode()
                if size in ("mixed", "X"):
                    for occupied_size in ("20", "40"):
                        if (occupied_size == "20" or slot_index % 2 == 1) and any(
                            item is not None and item.getContSize() == occupied_size for item in stack.getContainers()
                        ):
                            yield ReceivingLocation(row_index, slot_index, occupied_size)
                    continue
                if size == "0":
                    # An unrepaired floating stack may still have an unset mode.
                    size = next(item.getContSize() for item in stack.getContainers() if item is not None)
                if size == "20" or (size == "40" and slot_index % 2 == 1):
                    yield ReceivingLocation(row_index, slot_index, size)

    def _validate_proposal(self, block: Block, proposal: PlacementProposal) -> None:
        if proposal.block_id != block.getId():
            raise ValueError("Proposal belongs to a different block.")
        rows = block.getSlots()
        for _, row_index, slot_index in proposal.footprint:
            if not 0 <= row_index < len(rows):
                raise ValueError("Proposal row is outside the block.")
            if not 0 <= slot_index < len(rows[row_index]):
                raise ValueError("Proposal slot is outside the block.")
            stack = rows[row_index][slot_index]
            if stack.getMode() not in ("0", proposal.container_size):
                raise ValueError("Proposal conflicts with stack mode.")
            if stack.availableTierInt(allow_overcapacity=self.allow_overcapacity) != proposal.tier_index:
                raise ValueError("Proposal tier must be the next available tier.")

    @staticmethod
    def _is_ground(
        block: Block, row_index: int, slot_index: int, proposal: PlacementProposal | None,
    ) -> bool:
        if proposal is not None and proposal.occupies((block.getId(), row_index, slot_index)):
            return False
        stack = block.getStack(row_index, slot_index)
        return stack.occupancy() == 0

    @staticmethod
    def _search_ground(
        row_lengths: tuple[int, ...],
        ground: frozenset[Position],
        policy: BlockBorderAccessPolicy,
        blocked: frozenset[Position] = frozenset(),
        *, children: dict[Position, set[Position]] | None = None,
    ) -> frozenset[Position]:
        reachable: set[Position] = set()
        queue: deque[Position] = deque()
        for row_index, slot_index in ground:
            on_entry_border = (
                (policy.above and row_index == 0)
                or (policy.below and row_index == len(row_lengths) - 1)
                or (policy.left and slot_index == 0)
                or (policy.right and slot_index == row_lengths[row_index] - 1)
            )
            position = (row_index, slot_index)
            if on_entry_border and position not in blocked:
                reachable.add(position)
                queue.append(position)

        while queue:
            row_index, slot_index = queue.popleft()
            for position in (
                (row_index - 1, slot_index), (row_index + 1, slot_index),
                (row_index, slot_index - 1), (row_index, slot_index + 1),
            ):
                if position in reachable or position in blocked:
                    continue
                # Membership also excludes out-of-bounds cells.
                if position in ground:
                    reachable.add(position)
                    queue.append(position)
                    if children is not None:
                        children.setdefault((row_index, slot_index), set()).add(position)
        return frozenset(reachable)

    def _reachable_after(
        self, context: EquipmentAccessContext, blocked: frozenset[Position],
    ) -> frozenset[Position]:
        # A blocked branch with no surviving children cannot break any path
        # to an open border for the remaining cells.
        if context.ground_children is not None and all(
            context.ground_children.get(position, frozenset()) <= blocked for position in blocked
        ):
            return context.reachable_ground - blocked
        return self._search_ground(
            context.row_lengths, context.ground, context.policy, blocked,
        )

    def _reachable_ground(
        self, block: Block, policy: BlockBorderAccessPolicy,
        proposal: PlacementProposal | None = None,
    ) -> set[Position]:
        """Calculate standalone reachability, also used by diagnostic callers."""
        return set(self._search_ground(
            tuple(map(len, block.getSlots())), self._ground_positions(block, proposal), policy,
        ))

    def _ground_positions(
        self, block: Block, proposal: PlacementProposal | None = None,
    ) -> frozenset[Position]:
        return frozenset(
            (row_index, slot_index)
            for row_index, slots in enumerate(block.getSlots())
            for slot_index in range(len(slots))
            if self._is_ground(block, row_index, slot_index, proposal)
        )

    def _stack_state(
        self, block: Block, row_index: int, slot_index: int, proposal: PlacementProposal | None,
    ) -> tuple[str, int | None]:
        stack = block.getStack(row_index, slot_index)
        if stack.anomaly():
            return stack.getMode(), None
        if proposal is not None and proposal.occupies((block.getId(), row_index, slot_index)):
            next_tier = proposal.resulting_height
            if not self.allow_overcapacity and next_tier >= stack.getMaxTier():
                next_tier = None
            return proposal.container_size, next_tier
        return stack.getMode(), stack.availableTierInt(allow_overcapacity=self.allow_overcapacity)

    def _receiving_at(
        self, block: Block, row_index: int, slot_index: int,
        proposal: PlacementProposal | None,
    ) -> set[ReceivingLocation]:
        locations: set[ReceivingLocation] = set()
        mode, tier_index = self._stack_state(block, row_index, slot_index, proposal)
        if tier_index is None:
            return locations
        if mode in ("0", "20"):
            locations.add(ReceivingLocation(row_index, slot_index, "20"))
        if slot_index % 2 == 1 and mode in ("0", "40"):
            partner_mode, partner_tier = self._stack_state(block, row_index, slot_index - 1, proposal)
            if partner_mode in ("0", "40") and partner_tier == tier_index:
                locations.add(ReceivingLocation(row_index, slot_index, "40"))
        return locations

    def _receiving_locations(
        self, block: Block, proposal: PlacementProposal | None = None,
    ) -> set[ReceivingLocation]:
        return {
            location
            for row_index, slots in enumerate(block.getSlots())
            for slot_index in range(len(slots))
            for location in self._receiving_at(block, row_index, slot_index, proposal)
        }

    def _receiving_changes(
        self, block: Block, proposal: PlacementProposal, context: EquipmentAccessContext,
    ) -> tuple[frozenset[ReceivingLocation], frozenset[ReceivingLocation]]:
        """Return removed/added destinations, inspecting only affected anchors."""
        slots = {slot_index for _, _, slot_index in proposal.footprint}
        # A changed even-indexed slot also affects its adjacent 40-foot anchor.
        slots.update(slot_index + 1 for slot_index in tuple(slots) if slot_index % 2 == 0)
        slots = {slot_index for slot_index in slots if slot_index < context.row_lengths[proposal.row_index]}
        before = context.receiving_locations & frozenset(
            ReceivingLocation(proposal.row_index, slot_index, container_size)
            for slot_index in slots for container_size in ("20", "40")
        )
        after = frozenset(
            location for slot_index in slots
            for location in self._receiving_at(block, proposal.row_index, slot_index, proposal)
        )
        return before - after, after - before

    @staticmethod
    def _stack_height(block: Block, row: int, slot: int, proposal: PlacementProposal | None) -> int:
        if proposal is not None and proposal.occupies((block.getId(), row, slot)):
            return proposal.resulting_height
        return block.getStack(row, slot).occupiedHeight()

    @staticmethod
    def _approaches(policy: BlockBorderAccessPolicy, use_sides: bool) -> list[tuple[int, int, bool]]:
        approaches = [(-1, 0, policy.above), (1, 0, policy.below)]
        if use_sides:
            approaches.extend(((0, -1, policy.left), (0, 1, policy.right)))
        return approaches

    def _can_serve(
        self, block: Block, location: ReceivingLocation,
        reachable: Set[Position], policy: BlockBorderAccessPolicy,
        *, twenty_foot_side_access: bool = False,
        reach_stacker_jump_limits: tuple[int, int, int] | None = None,
        proposal: PlacementProposal | None = None,
        receiving: bool = False,
    ) -> bool:
        rows = block.getSlots()
        row, slot = location.row_index, location.slot_index
        target_slots = (slot,) if location.container_size == "20" else (slot - 1, slot)
        for working_row in (row - 1, row + 1):
            if working_row == -1:
                if policy.above:
                    return True
                continue
            if working_row == len(rows):
                if policy.below:
                    return True
                continue
            if all((working_row, working_slot) in reachable for working_slot in target_slots):
                return True
        use_sides = location.container_size == "20" and twenty_foot_side_access
        if use_sides and (
            (row, slot - 1) in reachable or (row, slot + 1) in reachable
            or (slot == 0 and policy.left)
            or (slot == len(rows[row]) - 1 and policy.right)
        ):
            return True

        if reach_stacker_jump_limits is None:
            return False
        max_intervening_height, max_target_tier, placement_offset = reach_stacker_jump_limits
        target_tier = max(self._stack_height(block, row, target_slot, proposal) for target_slot in target_slots)
        if receiving:
            target_tier += 1
        if not 1 <= target_tier <= max_target_tier:
            return False
        # Pickup must clear the obstruction; placement may descend by -z tiers.
        offset = placement_offset if receiving else 0

        for row_step, slot_step, open_border in self._approaches(policy, use_sides):
            intervening_row = row + row_step
            intervening_slots = tuple(target_slot + slot_step for target_slot in target_slots)
            if not 0 <= intervening_row < len(rows) or not all(
                0 <= intervening_slot < len(rows[intervening_row]) for intervening_slot in intervening_slots
            ):
                continue
            working_row = intervening_row + row_step
            working_slots = tuple(intervening_slot + slot_step for intervening_slot in intervening_slots)
            outside = working_row in (-1, len(rows)) or (
                slot_step != 0 and working_slots[0] in (-1, len(rows[working_row]))
            )
            if outside:
                if not open_border:
                    continue
            elif not all((working_row, working_slot) in reachable for working_slot in working_slots):
                continue
            intervening_height = max(
                self._stack_height(block, intervening_row, intervening_slot, proposal)
                for intervening_slot in intervening_slots
            )
            if (0 < intervening_height <= max_intervening_height
                    and intervening_height + offset < target_tier):
                return True
        return False
