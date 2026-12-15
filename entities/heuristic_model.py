import math
from config import HeuristicSettings
from config.application.heuristic_settings import (
    BLOCK_STACKING_START_HALF_DISTANCE, STACKING_START_OFF, StackingStartPreference,
)

from .block import Block
from .container import Container
from .feasibility.equipment_access import EquipmentAccessResult
from .feasibility.placement_proposal import PlacementProposal
from .stack import Stack

class HeuristicModel:
    """Placement scoring using settings supplied at construction."""

    def __init__(self, settings: HeuristicSettings | None = None) -> None:
        self.settings = settings if settings is not None else HeuristicSettings()
        settings = self.settings
        self.enable_delta_container_mass = settings.enable_delta_container_mass
        self.enable_equipment_distance = settings.enable_equipment_distance
        self.enable_size_cluster_reward = settings.enable_size_cluster_reward
        self.enable_size_cluster_penalty = settings.enable_size_cluster_penalty
        self.enable_size_cluster = self.enable_size_cluster_reward or self.enable_size_cluster_penalty
        self.w_delta_container_mass = settings.w_delta_container_mass
        self.hl_delta_container_mass = settings.hl_delta_container_mass
        self.lambda_delta_container_mass = math.log(2) / self.hl_delta_container_mass
        self.w_equipment_distance = settings.w_equipment_distance
        self.hl_equipment_distance = settings.hl_equipment_distance
        self.lambda_equipment_distance = math.log(2) / self.hl_equipment_distance
        self.heavier_container_fallback_score = (
            settings.min_value if settings.heavier_container_fallback_score is None
            else settings.heavier_container_fallback_score
        )
        self.equipment_outside_block_fallback_score = (
            settings.equipment_outside_block_fallback_score or settings.min_value
        )
        self.no_delta_container_mass_value = settings.no_delta_container_mass_value
        self.size_cluster_reward_radius = settings.size_cluster_reward_radius
        self.hl_size_cluster_reward_distance = settings.hl_size_cluster_reward_distance
        self.size_cluster_reward_prior = settings.size_cluster_reward_prior
        self.size_cluster_reward_bias = settings.size_cluster_reward_bias
        self.size_cluster_penalty_radius = settings.size_cluster_penalty_radius
        self.hl_size_cluster_penalty_distance = settings.hl_size_cluster_penalty_distance
        self.size_cluster_penalty_prior = settings.size_cluster_penalty_prior
        self.size_cluster_penalty_bias = settings.size_cluster_penalty_bias

    def slotAdjacencyMultiplier(self, block: Block, proposal: PlacementProposal) -> float:
        if proposal.tier_index:
            return 1.0
        # The larger gap gives the lower multiplier. Apply it just once for a 40 ft pair.
        gap = max(block.slotAdjacencyGap(row, slot) for _, row, slot in proposal.footprint)
        return 2 ** (-gap / self.settings.hl_slot_adjacency)

    def stackingStartMultiplier(self, proposal: PlacementProposal, start: StackingStartPreference = STACKING_START_OFF) -> float:
        if not start.enabled:
            return 1.0
        start_index = start.position - 1
        if start.axis == "row":
            distance = abs(proposal.row_index - start_index)
        else:
            distance = min(abs(slot - start_index) for _, _, slot in proposal.footprint)
        if start.distance_pattern is not None and start.distance_pattern.enabled:
            distance = start.distance_pattern.effective_distance(distance)
        return 2 ** (-distance / (start.half_distance or BLOCK_STACKING_START_HALF_DISTANCE))

    def stackingSafetyMultiplier(self, difference: int, penalty_start: int, maxima: int) -> float:
        """Full score up to the soft threshold, then linear decay to the limit."""
        if difference <= penalty_start:
            return 1.0
        limit_multiplier = self.settings.stacking_safety_limit_multiplier
        if maxima == penalty_start or difference >= maxima:
            return limit_multiplier
        fraction = (difference - penalty_start) / (maxima - penalty_start)
        return 1.0 - (1.0 - limit_multiplier) * fraction

    @staticmethod
    def compareTopContainerMass(container:Container, stack:Stack) -> float | None:
        """Return supporting top-container mass minus incoming container mass."""
        return stack.supportWeightDifference(container)

    def sizeCluster(self, container: Container, block: Block,
                    coordinate: tuple[str,int,int,int]) -> float:
        """Apply the incoming size's weight to the combined clustering exponent.

        Count stacks independently of height and paired 40-ft slots only once.
        Apply search radii to the closest footprint cells and decay to the centers.
        A matching container directly underneath adds one unit of reward evidence.
        """
        if not self.enable_size_cluster:
            return 1.0

        container_size = container.getContSize()
        size_multiplier = (self.settings.size_cluster_40ft_multiplier if container_size == '40'
                           else self.settings.size_cluster_20ft_multiplier)
        if size_multiplier == 0:
            return 1.0

        rows = block.getSlots()
        _, candidate_row, candidate_slot, tier = coordinate
        candidate_slots = (candidate_slot - 1, candidate_slot) if container_size == '40' else (candidate_slot,)
        candidate_center = (candidate_slots[0] + candidate_slots[-1]) / 2
        reward_radius = self.size_cluster_reward_radius if self.settings.enable_size_cluster_reward_cutoff else None
        penalty_radius = self.size_cluster_penalty_radius if self.settings.enable_size_cluster_penalty_cutoff else None
        search_radii = (reward_radius if self.enable_size_cluster_reward else 0,
                        penalty_radius if self.enable_size_cluster_penalty else 0)
        if None in search_radii:
            scan_radius = max(len(rows), max(map(len, rows), default=0))
        else:
            scan_radius = math.floor(max(search_radii))
        same = other = 0.0
        if self.enable_size_cluster_reward and tier > 0:
            for slot in candidate_slots:
                stack = rows[candidate_row][slot]
                support = stack.getContainer(tier - 1) if tier <= len(stack.getContainers()) else None
                if support is None or support.getContSize() != container_size:
                    break
            else:
                same = 1.0
        seen: set[tuple[int,int]] = set()

        for row_index in range(max(0, candidate_row - scan_radius), min(len(rows), candidate_row + scan_radius + 1)):
            for slot_index in range(max(0, min(candidate_slots) - scan_radius),
                                    min(len(rows[row_index]), max(candidate_slots) + scan_radius + 1)):
                stack = rows[row_index][slot_index]
                mode = stack.getMode()
                if mode not in ('20', '40') or stack.occupancy() == 0:
                    continue
                anchor = slot_index if mode == '20' or not stack.getEven() else slot_index + 1
                key = (row_index, anchor)
                if key in seen:
                    continue
                seen.add(key)
                neighbor_slots = (anchor - 1, anchor) if mode == '40' else (anchor,)
                if row_index == candidate_row and any(s in candidate_slots for s in neighbor_slots):
                    continue
                matching = mode == container_size
                if not (self.enable_size_cluster_reward if matching else self.enable_size_cluster_penalty):
                    continue
                row_gap = row_index - candidate_row
                radius = reward_radius if matching else penalty_radius
                if radius is not None:
                    slot_gap = max(candidate_slots[0] - neighbor_slots[-1],
                                   neighbor_slots[0] - candidate_slots[-1], 0)
                    if math.hypot(row_gap, slot_gap) > radius:
                        continue
                neighbor_center = (neighbor_slots[0] + neighbor_slots[-1]) / 2
                distance = math.hypot(row_gap, neighbor_center - candidate_center)
                if matching:
                    same += 2 ** (-distance / self.hl_size_cluster_reward_distance)
                else:
                    other += 2 ** (-distance / self.hl_size_cluster_penalty_distance)

        reward_exponent = self.size_cluster_reward_bias * (same / (same + self.size_cluster_reward_prior))
        penalty_exponent = self.size_cluster_penalty_bias * (other / (other + self.size_cluster_penalty_prior))
        # Combining exponents avoids overflow in large, offsetting terms.
        return 2 ** ((reward_exponent - penalty_exponent) * size_multiplier)

    @staticmethod
    def decayFormula(lambda_: float, variable:float) -> float:
        return math.exp(-lambda_*variable)

    def deltaContainerMass(self, delta_container_mass: float | None) -> float:
        if not self.enable_delta_container_mass:
            return 1.0

        if delta_container_mass is None:
            return self.no_delta_container_mass_value
        if delta_container_mass < 0:
            return self.heavier_container_fallback_score

        else:
            return self.w_delta_container_mass * self.decayFormula(
                self.lambda_delta_container_mass, delta_container_mass,
            )

    def equipmentDistance(self, equipment_distance: float | None) -> float:
        if equipment_distance is None or not self.enable_equipment_distance:
            return 1.0

        if equipment_distance == float('inf'):
            return self.equipment_outside_block_fallback_score
        else:
            return self.w_equipment_distance * self.decayFormula(self.lambda_equipment_distance,equipment_distance)

    def occupied_access_multipliers(
        self, access: EquipmentAccessResult | None, *, score_destination: bool,
        score_current: bool, score_future: bool,
    ) -> tuple[float, float, float]:
        if access is None:
            return 1.0, 1.0, 1.0
        destination = self.settings.unreachable_destination_multiplier if (
            score_destination and not access.destination_accessible
        ) else 1.0
        current = 1.0
        if score_current:
            occupied_loss = self.settings.occupied_access_loss_weight * len(access.isolated_occupied_locations)
            current = 1.0 / (1 + occupied_loss)
        future = 1.0
        if score_future:
            # Receiving options are distinct by anchor and size. An occupied stack
            # with room left can lose both existing service and future capacity.
            future_loss = self.settings.future_access_loss_weight * len(access.isolated_locations)
            future = 1.0 / (1 + future_loss)
        return destination, current, future

    #multiplicative weights
    def evaluate(self,delta_container_mass:float|None, equipment_distance:float|None,
                 size_cluster_multiplier: float = 1.0) -> float:
        cluster_score = size_cluster_multiplier if self.enable_size_cluster else 1.0
        return (self.deltaContainerMass(delta_container_mass)
                * self.equipmentDistance(equipment_distance)
                * cluster_score)
