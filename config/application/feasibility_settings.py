from dataclasses import InitVar, dataclass
import math


_ACCESS_STRENGTH = {"off": 0, "heuristic": 1, "feasibility": 2}


@dataclass(frozen=True)
class FeasibilitySettings:
    stacking_safety: bool = True
    # Keep the legacy switches for Python callers. Explicit modes take precedence.
    equipment_access: bool = True
    preserve_future_access: bool = True
    ignore_stacks_without_legal_next_tier: bool = False
    equipment_access_mode: str | None = None
    preserve_future_access_mode: str | None = None
    stacking_safety_mode: str | None = None
    stack_capacity_mode: str = "feasibility"
    destination_access_mode: str | None = None
    preserve_occupied_access_mode: str | None = None
    stacking_safety_maxima: int = 2
    stacking_safety_neighbor_up: bool = True
    stacking_safety_neighbor_down: bool = True
    stacking_safety_neighbor_left: bool = False
    stacking_safety_neighbor_right: bool = False
    stacking_safety_penalty_start: int | None = None
    reach_stacker_20ft_side_access: bool = False
    reach_stacker_jump_max_intervening_height: int = 3
    reach_stacker_jump_max_target_height: int = 5
    reach_stacker_jump_placement_offset: int = -1
    heavy_container_start_mode: str = "off"
    heavy_container_20ft_threshold: float = 24000
    heavy_container_40ft_threshold: float = 28000
    require_slot_adjacency: InitVar[bool | None] = None
    reject_heavier_on_lighter: bool = True
    max_support_weight_percent: float = 100.0
    inbound_max_shifts: int = 0
    slot_adjacency_mode: str = "heuristic"

    def __post_init__(self, require_slot_adjacency: bool | None) -> None:
        if require_slot_adjacency is not None:
            if type(require_slot_adjacency) is not bool:
                raise TypeError("require_slot_adjacency must be a boolean.")
            object.__setattr__(self, "slot_adjacency_mode", "feasibility" if require_slot_adjacency else "off")
        if type(self.inbound_max_shifts) is not int or self.inbound_max_shifts < 0:
            raise ValueError("inbound_max_shifts must be a non-negative integer.")
        if type(self.stacking_safety_maxima) is not int or self.stacking_safety_maxima < 1:
            raise ValueError("stacking_safety_maxima must be a positive integer.")
        if type(self.reach_stacker_jump_max_target_height) is not int or self.reach_stacker_jump_max_target_height < 1:
            raise ValueError("reach_stacker_jump_max_target_height must be a positive integer.")
        if type(self.reach_stacker_jump_max_intervening_height) is not int or self.reach_stacker_jump_max_intervening_height < 0:
            raise ValueError("reach_stacker_jump_max_intervening_height must be a non-negative integer.")
        if type(self.reach_stacker_jump_placement_offset) is not int or self.reach_stacker_jump_placement_offset > 0:
            raise ValueError("reach_stacker_jump_placement_offset must be a non-positive integer.")
        if self.reach_stacker_jump_max_intervening_height >= self.reach_stacker_jump_max_target_height:
            raise ValueError("reach_stacker_jump_max_intervening_height (x) must be less than reach_stacker_jump_max_target_height (y).")
        if self.reach_stacker_jump_placement_offset < -self.reach_stacker_jump_max_intervening_height:
            raise ValueError("reach_stacker_jump_placement_offset (z) must be at least -reach_stacker_jump_max_intervening_height (-x).")
        for name in ("heavy_container_20ft_threshold", "heavy_container_40ft_threshold"):
            value = getattr(self, name)
            if type(value) not in (int, float):
                raise TypeError(f"{name} must be numeric.")
            try:
                valid = math.isfinite(value) and value >= 0
            except OverflowError:
                valid = False
            if not valid:
                raise ValueError(f"{name} must be finite and non-negative.")
        percent = self.max_support_weight_percent
        if type(percent) not in (int, float):
            raise TypeError("max_support_weight_percent must be numeric.")
        try:
            valid_percent = math.isfinite(percent) and percent > 0
        except OverflowError:
            valid_percent = False
        if not valid_percent:
            raise ValueError("max_support_weight_percent must be finite and greater than zero.")
        if self.stacking_safety_penalty_start is None:
            object.__setattr__(self, "stacking_safety_penalty_start", 0)
        if type(self.stacking_safety_penalty_start) is not int or not 0 <= self.stacking_safety_penalty_start < self.stacking_safety_maxima:
            raise ValueError("stacking_safety_penalty_start must be a non-negative integer below stacking_safety_maxima.")
        for name in (
            "stacking_safety", "equipment_access", "preserve_future_access",
            "ignore_stacks_without_legal_next_tier", "reach_stacker_20ft_side_access",
            "stacking_safety_neighbor_up", "stacking_safety_neighbor_down",
            "stacking_safety_neighbor_left", "stacking_safety_neighbor_right",
            "reject_heavier_on_lighter",
        ):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be a boolean.")
        for name in (
            "stack_capacity_mode", "stacking_safety_mode", "equipment_access_mode",
            "destination_access_mode", "preserve_occupied_access_mode",
            "preserve_future_access_mode", "heavy_container_start_mode", "slot_adjacency_mode",
        ):
            value = getattr(self, name)
            if value is None and name not in ("stack_capacity_mode", "heavy_container_start_mode", "slot_adjacency_mode"):
                continue
            if name == "stacking_safety_mode" and value == "combined":
                continue
            if not isinstance(value, str) or value not in _ACCESS_STRENGTH:
                choices = "'off', 'heuristic', 'feasibility', or 'combined'" if name == "stacking_safety_mode" else "'off', 'heuristic', or 'feasibility'"
                raise ValueError(f"{name} must be {choices}.")
        current = self.effective_occupied_access_mode
        future = self.effective_future_access_mode
        if self.preserve_occupied_access_mode is None and _ACCESS_STRENGTH[future] > _ACCESS_STRENGTH[current]:
            raise ValueError(
                f'preserve_future_access_mode = "{future}" exceeds '
                f'equipment_access_mode = "{current}". Future access must use the same or a weaker mode.'
            )

    @property
    def reach_stacker_jump_limits(self) -> tuple[int, int, int]:
        """Maximum obstruction height x, target tier y, and placement offset z."""
        return (self.reach_stacker_jump_max_intervening_height,
                self.reach_stacker_jump_max_target_height, self.reach_stacker_jump_placement_offset)

    @property
    def stacking_safety_neighbors(self) -> tuple[str, ...]:
        return tuple(direction for direction in ("up", "down", "left", "right")
                     if getattr(self, "stacking_safety_neighbor_" + direction))

    @property
    def effective_stacking_safety_mode(self) -> str:
        if self.stacking_safety_mode is not None:
            return self.stacking_safety_mode
        return "feasibility" if self.stacking_safety else "off"

    @property
    def effective_equipment_access_mode(self) -> str:
        if self.equipment_access_mode is not None:
            return self.equipment_access_mode
        return "feasibility" if self.equipment_access else "off"

    @property
    def effective_destination_access_mode(self) -> str:
        return self.destination_access_mode or self.effective_equipment_access_mode

    @property
    def effective_occupied_access_mode(self) -> str:
        return self.preserve_occupied_access_mode or self.effective_equipment_access_mode

    @property
    def effective_future_access_mode(self) -> str:
        if self.preserve_future_access_mode is not None:
            return self.preserve_future_access_mode
        return self.effective_occupied_access_mode if self.preserve_future_access else "off"

    @property
    def prioritize_current_access(self) -> bool:
        return self.effective_future_access_mode == self.effective_occupied_access_mode == "heuristic"

    @property
    def prioritize_destination_access(self) -> bool:
        return self.prioritize_current_access and self.destination_access_mode is None and (
            self.effective_destination_access_mode == "heuristic"
        )

    @property
    def equipment_access_modes(self) -> tuple[str, str, str]:
        return (self.effective_destination_access_mode, self.effective_occupied_access_mode,
                self.effective_future_access_mode)
