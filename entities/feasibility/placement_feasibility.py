from dataclasses import dataclass, replace
from enum import Enum

from config import FeasibilitySettings

from ..block import Block
from ..container import Container
from ..equipment import Loader
from .equipment_access import (
    EquipmentAccessContext, EquipmentAccessResult, EquipmentAccessRule, BlockBorderAccessPolicy, ReceivingLocation,
)
from .placement_proposal import PlacementProposal
from ..stack import Stack

Coordinates = tuple[str, int, int, int]


class RejectionReason(Enum):
    UNSUPPORTED_SIZE = "unsupported_size"
    INVALID_LOCATION = "invalid_location"
    STACK_UNAVAILABLE = "stack_unavailable"
    SIZE_CONFLICT = "size_conflict"
    INVALID_FORTY_FOOT_ANCHOR = "invalid_forty_foot_anchor"
    PARTNER_SIZE_CONFLICT = "partner_size_conflict"
    PARTNER_TIER_MISMATCH = "partner_tier_mismatch"
    ANOMALOUS_STACK = "anomalous_stack"
    SLOT_ADJACENCY_REQUIRED = "slot_adjacency_required"
    UNSAFE_STACKING = "unsafe_stacking"
    HEAVY_CONTAINER_REQUIRES_NEW_STACK = "heavy_container_requires_new_stack"
    HEAVIER_THAN_SUPPORT = "heavier_than_support"
    DESTINATION_INACCESSIBLE = "destination_inaccessible"
    OCCUPIED_ACCESS_BLOCKED = "occupied_access_blocked"
    FUTURE_ACCESS_BLOCKED = "future_access_blocked"


@dataclass(frozen=True)
class FeasibilityResult:
    coordinates: Coordinates | None = None
    rejection_reason: RejectionReason | None = None
    equipment_access: EquipmentAccessResult | None = None

    def __post_init__(self) -> None:
        # Exactly one outcome must be supplied.
        if (self.coordinates is None) == (self.rejection_reason is None):
            raise ValueError("Supply either coordinates or a rejection reason.")

    @property
    def feasible(self) -> bool:
        return self.coordinates is not None


class PlacementFeasibility:
    """Evaluate placement rules without modifying the yard."""

    def __init__(self, settings: FeasibilitySettings | None = None) -> None:
        self.settings = settings if settings is not None else FeasibilitySettings()
        self.equipment_access = EquipmentAccessRule(
            allow_overcapacity=self.settings.stack_capacity_mode != "feasibility",
        )

    def prepare_access_context(
        self,
        block: Block,
        border_policy: BlockBorderAccessPolicy | None = None,
        *, twenty_foot_side_access: bool = False, loader_selected: bool = False,
        forced_loader: Loader | None = None,
        require_destination_access: bool = False,
    ) -> EquipmentAccessContext | None:
        """Prepare one block's access data for a read-only candidate search."""
        if ((not require_destination_access and all(mode == "off" for mode in self.settings.equipment_access_modes))
                or (block.getRTG() is not None and not loader_selected and forced_loader is None)):
            return None
        if border_policy is None:
            border_policy = BlockBorderAccessPolicy()
        reach_stacker_available = self._reach_stacker_available(block, twenty_foot_side_access, forced_loader)
        return self.equipment_access.prepare_context(
            block, border_policy,
            twenty_foot_side_access=self.settings.reach_stacker_20ft_side_access and reach_stacker_available,
            reach_stacker_jump_limits=self.settings.reach_stacker_jump_limits if reach_stacker_available else None,
            occupied_access_for_placement=self.settings.ignore_stacks_without_legal_next_tier,
        )

    def evaluate(
            self,
            container: Container,
            block: Block,
            row_index: int,
            slot_index: int,
            *,
            border_policy: BlockBorderAccessPolicy | None = None,
            access_context: EquipmentAccessContext | None = None,
            include_access_heuristics: bool = True,
            loader_selected: bool = False,
            loader: Loader | None = None,
            forced_loader: Loader | None = None,
            twenty_foot_side_access: bool = False,
            require_destination_access: bool = False,
    ) -> FeasibilityResult:
        proposal = self._next_placement(
            block, row_index, slot_index, container.getContSize(), border_policy=border_policy,
        )
        if isinstance(proposal, RejectionReason):
            return FeasibilityResult(rejection_reason=proposal)
        if self.settings.reject_heavier_on_lighter and proposal.tier_index > 0:
            margin = block.getStack(row_index, slot_index).supportWeightDifference(
                container, support_percent=self.settings.max_support_weight_percent,
            )
            if margin is not None and margin < 0:
                return FeasibilityResult(rejection_reason=RejectionReason.HEAVIER_THAN_SUPPORT)
        if (self.settings.heavy_container_start_mode == "feasibility" and proposal.tier_index > 0
                and self.is_heavy_container(container)):
            return FeasibilityResult(rejection_reason=RejectionReason.HEAVY_CONTAINER_REQUIRES_NEW_STACK)

        destination_mode, occupied_mode, future_mode = self.settings.equipment_access_modes
        if require_destination_access:
            destination_mode = "feasibility"
        active_modes = ("feasibility", "heuristic") if include_access_heuristics else ("feasibility",)
        access = None
        if forced_loader is not None:
            loader = forced_loader
        # The block's RTG serves by default unless a loader was explicitly selected.
        if (loader_selected or loader is not None or block.getRTG() is None) and any(
            mode in active_modes for mode in (destination_mode, occupied_mode, future_mode)
        ):
            side_access_enabled = self.settings.reach_stacker_20ft_side_access
            selected_reach_stacker = loader is not None and loader.is_reach_stacker
            reach_stacker_available = self._reach_stacker_available(
                block, twenty_foot_side_access or selected_reach_stacker, forced_loader,
            )
            strict_access = {
                "require_destination_access": True, "check_occupied": occupied_mode in active_modes,
            } if require_destination_access else {}
            access = self._evaluate_equipment_access(
                block, proposal, border_policy, access_context,
                check_future=future_mode in active_modes,
                twenty_foot_side_access=side_access_enabled and reach_stacker_available,
                destination_side_access=None if loader is None else side_access_enabled and selected_reach_stacker,
                reach_stacker_jump_limits=self.settings.reach_stacker_jump_limits if reach_stacker_available else None,
                destination_can_jump=loader is None or selected_reach_stacker,
                **strict_access,
            )
        if access is not None:
            reason = self._access_rejection(access, destination_mode, occupied_mode, future_mode)
            if reason is not None:
                return FeasibilityResult(rejection_reason=reason, equipment_access=access)

        return FeasibilityResult(coordinates=proposal.coordinates, equipment_access=access)

    def is_heavy_container(self, container: Container) -> bool:
        threshold = {
            "20": self.settings.heavy_container_20ft_threshold,
            "40": self.settings.heavy_container_40ft_threshold,
        }.get(container.getContSize())
        weight = container.getWeight()
        return threshold is not None and weight is not None and weight >= threshold

    @staticmethod
    def _reach_stacker_available(block: Block, fleet_has_reach_stacker: bool, forced_loader: Loader | None) -> bool:
        if forced_loader is not None:
            return forced_loader.is_reach_stacker
        return fleet_has_reach_stacker or any(loader.is_reach_stacker for loader in block.getLoaders())

    def _next_placement(
        self, block: Block, row_index: int, slot_index: int, container_size: str, *,
        border_policy: BlockBorderAccessPolicy | None = None,
    ) -> PlacementProposal | RejectionReason:
        """Check whether the next tier is usable under the hard stacking rules."""
        if container_size not in ("20", "40"):
            return RejectionReason.UNSUPPORTED_SIZE

        rows = block.getSlots()
        if not 0 <= row_index < len(rows) or not 0 <= slot_index < len(rows[row_index]):
            return RejectionReason.INVALID_LOCATION

        slots = rows[row_index]
        stack = slots[slot_index]
        allow_overcapacity = self.settings.stack_capacity_mode != "feasibility"
        tier_index = stack.availableTierInt(allow_overcapacity=allow_overcapacity)
        if tier_index is None:
            return RejectionReason.STACK_UNAVAILABLE

        if stack.getMode() not in ("0", container_size):
            return RejectionReason.SIZE_CONFLICT

        if container_size == "40":
            reason = self._check_forty_foot_pair(slots, stack, slot_index, tier_index, allow_overcapacity)
            if reason is not None:
                return reason

        proposal = PlacementProposal(block.getId(), row_index, slot_index, tier_index, container_size)
        if any(block.getStack(row, slot).anomaly() for _, row, slot in proposal.footprint):
            return RejectionReason.ANOMALOUS_STACK

        if (self.settings.slot_adjacency_mode == "feasibility" and tier_index == 0
                and any(block.slotAdjacencyGap(row, slot, border_policy=border_policy)
                        for _, row, slot in proposal.footprint)):
            return RejectionReason.SLOT_ADJACENCY_REQUIRED

        if not self._passes_pyramid_limit(block, proposal):
            return RejectionReason.UNSAFE_STACKING
        return proposal

    def _evaluate_equipment_access(
        self,
        block: Block,
        proposal: PlacementProposal,
        policy: BlockBorderAccessPolicy | None,
        context: EquipmentAccessContext | None = None,
        *,
        check_future: bool,
        check_occupied: bool = True,
        require_destination_access: bool = False,
        twenty_foot_side_access: bool = False,
        destination_side_access: bool | None = None,
        reach_stacker_jump_limits: tuple[int, int, int] | None = None,
        destination_can_jump: bool = True,
    ) -> EquipmentAccessResult:
        if policy is None:
            policy = BlockBorderAccessPolicy()
        occupied_access_for_placement = self.settings.ignore_stacks_without_legal_next_tier
        access = self.equipment_access.evaluate(
            block, proposal, policy, context=context,
            preserve_future_access=check_future,
            preserve_occupied_access=check_occupied,
            require_destination_access=require_destination_access,
            twenty_foot_side_access=twenty_foot_side_access,
            destination_side_access=destination_side_access,
            reach_stacker_jump_limits=reach_stacker_jump_limits,
            destination_can_jump=destination_can_jump,
            occupied_access_for_placement=occupied_access_for_placement,
        )
        locations_to_check = set(access.isolated_locations)
        if occupied_access_for_placement:
            locations_to_check.update(access.isolated_occupied_locations)
        if not locations_to_check:
            return access

        next_placements = {
            location: self._next_placement(
                block, location.row_index, location.slot_index, location.container_size, border_policy=policy,
            )
            for location in locations_to_check
        }
        infeasible = {location for location, next_placement in next_placements.items()
                      if isinstance(next_placement, RejectionReason)}
        infeasible_occupied = infeasible
        if occupied_access_for_placement:
            unsafe_occupied = [
                location for location in access.isolated_occupied_locations
                if next_placements[location] == RejectionReason.UNSAFE_STACKING
            ]
            if unsafe_occupied:
                if context is None:
                    context = self.equipment_access.prepare_context(
                        block, policy, twenty_foot_side_access=twenty_foot_side_access,
                        reach_stacker_jump_limits=reach_stacker_jump_limits, occupied_access_for_placement=True,
                    )
                infeasible_occupied = infeasible.difference(
                    location for location in unsafe_occupied if self._can_gain_pyramid_support(context, location)
                )

        destination = ReceivingLocation(proposal.row_index, proposal.slot_index, proposal.container_size)
        if destination in access.isolated_locations:
            # Recheck pyramid support for the higher receiving tier at the destination.
            following = replace(proposal, tier_index=proposal.resulting_height)
            if not self._passes_pyramid_limit(block, following):
                infeasible.add(destination)

        return replace(
            access,
            isolated_locations=tuple(
                location for location in access.isolated_locations if location not in infeasible
            ),
            isolated_occupied_locations=tuple(
                location for location in access.isolated_occupied_locations
                if not occupied_access_for_placement or location not in infeasible_occupied
            ),
        )

    def _can_gain_pyramid_support(self, context: EquipmentAccessContext, target: ReceivingLocation) -> bool:
        block = context.block
        target_height = block.getStack(target.row_index, target.slot_index).occupiedHeight() + 1
        support_height = target_height - self.settings.stacking_safety_maxima
        positions = block.pyramidNeighborPositions(
            target.row_index, target.slot_index, target.container_size,
            neighbors=self.settings.stacking_safety_neighbors,
        )
        # One cell of support suffices. A 40-foot support may use its other
        # half outside those cells, so check the entire supporting footprint.
        supports = {ReceivingLocation(row, slot, "20") for row, slot in positions}
        supports.update(ReceivingLocation(row, slot if slot % 2 else slot + 1, "40") for row, slot in positions)

        # A support's own pyramid may need growth elsewhere. Keep protection
        # whenever capacity and equipment access permit that support to grow.
        return any(self.equipment_access.can_grow_support(context, support, support_height, target)
                   for support in supports)

    @staticmethod
    def _access_rejection(
        result: EquipmentAccessResult, destination_mode: str, occupied_mode: str, future_mode: str,
    ) -> RejectionReason | None:
        if destination_mode == "feasibility" and not result.destination_accessible:
            return RejectionReason.DESTINATION_INACCESSIBLE
        if occupied_mode == "feasibility" and result.isolated_occupied_locations:
            return RejectionReason.OCCUPIED_ACCESS_BLOCKED
        if future_mode == "feasibility" and result.isolated_locations:
            return RejectionReason.FUTURE_ACCESS_BLOCKED
        return None

    @staticmethod
    def _check_forty_foot_pair(
            slots: list[Stack],
            stack: Stack,
            slot_index: int,
            tier_index: int,
            allow_overcapacity: bool,
    ) -> RejectionReason | None:
        if stack.getEven() or slot_index == 0:
            return RejectionReason.INVALID_FORTY_FOOT_ANCHOR

        partner = slots[slot_index - 1]
        if partner.getMode() not in ("0", "40"):
            return RejectionReason.PARTNER_SIZE_CONFLICT

        if partner.availableTierInt(allow_overcapacity=allow_overcapacity) != tier_index:
            return RejectionReason.PARTNER_TIER_MISMATCH

        return None

    def _passes_pyramid_limit(self, block: Block, proposal: PlacementProposal) -> bool:
        if self.settings.effective_stacking_safety_mode not in ("feasibility", "combined"):
            return True
        return block.pyramidHeightDifference(
            proposal.row_index, proposal.slot_index, container_size=proposal.container_size,
            neighbors=self.settings.stacking_safety_neighbors,
            resulting_height=proposal.resulting_height,
        ) <= self.settings.stacking_safety_maxima
