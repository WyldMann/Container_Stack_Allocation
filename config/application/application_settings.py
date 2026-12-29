from dataclasses import asdict, dataclass, field

from .feasibility_settings import FeasibilitySettings
from .heuristic_settings import STACKING_START_AXES, BlockStackingStart, HeuristicSettings


@dataclass(frozen=True)
class ApplicationSettings:
    feasibility: FeasibilitySettings = field(default_factory=FeasibilitySettings)
    heuristic: HeuristicSettings = field(default_factory=HeuristicSettings)
    stacking_start_by_block: dict[str, dict[str, BlockStackingStart]] = field(default_factory=dict)
    equipment_scope: str = "yard"

    def stacking_start_document(self) -> dict:
        return {
            branch: {
                block_id: {
                    axis: {key: value for key, value in preference.to_document().items()
                           if key != "axis" and value is not None}
                    for axis in STACKING_START_AXES if (preference := getattr(start, axis)) is not None
                }
                for block_id, start in blocks.items()
            }
            for branch, blocks in self.stacking_start_by_block.items() if blocks
        }

    def to_document(self) -> dict:
        settings = self.feasibility
        return {
            "feasibility": {
                "stacking_safety_mode": settings.effective_stacking_safety_mode,
                "stacking_safety_maxima": settings.stacking_safety_maxima,
                "stacking_safety_penalty_start": settings.stacking_safety_penalty_start,
                **{"stacking_safety_neighbor_" + direction: getattr(settings, "stacking_safety_neighbor_" + direction)
                   for direction in ("up", "down", "left", "right")},
                "stack_capacity_mode": settings.stack_capacity_mode,
                "slot_adjacency_mode": settings.slot_adjacency_mode,
                "reject_heavier_on_lighter": settings.reject_heavier_on_lighter,
                "max_support_weight_percent": settings.max_support_weight_percent,
                "inbound_max_shifts": settings.inbound_max_shifts,
                "heavy_container_start_mode": settings.heavy_container_start_mode,
                "heavy_container_20ft_threshold": settings.heavy_container_20ft_threshold,
                "heavy_container_40ft_threshold": settings.heavy_container_40ft_threshold,
                **({"equipment_access_mode": settings.effective_equipment_access_mode}
                   if settings.destination_access_mode is None
                   or settings.preserve_occupied_access_mode is None else {}),
                **({"destination_access_mode": settings.destination_access_mode}
                   if settings.destination_access_mode is not None else {}),
                **({"preserve_occupied_access_mode": settings.preserve_occupied_access_mode}
                   if settings.preserve_occupied_access_mode is not None else {}),
                "preserve_future_access_mode": settings.effective_future_access_mode,
                "ignore_stacks_without_legal_next_tier": settings.ignore_stacks_without_legal_next_tier,
                "reach_stacker_20ft_side_access": settings.reach_stacker_20ft_side_access,
                "reach_stacker_jump_max_target_height": settings.reach_stacker_jump_max_target_height,
                "reach_stacker_jump_max_intervening_height": settings.reach_stacker_jump_max_intervening_height,
                "reach_stacker_jump_placement_offset": settings.reach_stacker_jump_placement_offset,
            },
            "heuristic": {name: value for name, value in asdict(self.heuristic).items() if value is not None},
            **({"equipment": {"scope": self.equipment_scope}} if self.equipment_scope != "yard" else {}),
            **({"stacking_start_by_block": self.stacking_start_document()} if self.stacking_start_by_block else {}),
        }
