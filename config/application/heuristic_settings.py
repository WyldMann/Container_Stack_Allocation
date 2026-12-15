import math
from dataclasses import dataclass, fields

BLOCK_STACKING_START_HALF_DISTANCE = 2.0
STACKING_START_AXES = ("row", "slot")


@dataclass(frozen=True)
class DistanceInterval:
    length: int
    rate: float

    def __post_init__(self) -> None:
        if type(self.length) is not int or not 1 <= self.length <= 2**53 - 1:
            raise ValueError("Distance pattern length must be a positive whole number in the supported range.")
        if type(self.rate) not in (int, float) or not math.isfinite(self.rate):
            raise ValueError("Distance pattern rate must be a finite number.")


@dataclass(frozen=True)
class DistancePattern:
    enabled: bool
    intervals: tuple[DistanceInterval, ...]

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise TypeError("Distance pattern enabled must be a boolean.")
        if not isinstance(self.intervals, (list, tuple)) or not self.intervals:
            raise ValueError("A distance pattern needs at least one interval.")
        object.__setattr__(self, "intervals", tuple(
            item if isinstance(item, DistanceInterval) else DistanceInterval(**item) for item in self.intervals
        ))

    def to_document(self) -> dict:
        return {"enabled": self.enabled, "intervals": [
            {"length": interval.length, "rate": interval.rate} for interval in self.intervals
        ]}

    def effective_distance(self, distance: int) -> float:
        cycle_length = sum(interval.length for interval in self.intervals)
        offset = distance % cycle_length
        for interval in self.intervals:
            if offset < interval.length:
                # Start from the original decay curve at the interval's actual distance.
                # A negative rate traverses that same segment from its far end.
                steps = interval.length - offset if interval.rate < 0 else offset
                return (distance - offset) + steps * abs(float(interval.rate))
            offset -= interval.length


@dataclass(frozen=True)
class StackingStartPreference:
    axis: str
    position: int | None = None
    half_distance: float | None = None
    enabled: bool = False
    distance_pattern: DistancePattern | None = None

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise TypeError("Stacking start enabled must be a boolean.")
        if self.axis not in ("off", "row", "slot"):
            raise ValueError("Stacking start must use 'off', 'row', or 'slot'.")
        if self.axis == "off":
            if self.enabled:
                raise ValueError("Choose a row or slot before enabling stacking start.")
            if self.position is not None or self.half_distance is not None:
                raise ValueError("A stacking start set to off cannot have a position or half-score distance.")
            if self.distance_pattern is not None:
                raise ValueError("Choose a row or slot to configure a distance pattern.")
            return
        if type(self.position) is not int or self.position < 1:
            raise ValueError("Stacking start position must be a positive integer.")
        if self.half_distance is not None:
            if (type(self.half_distance) not in (int, float) or self.half_distance <= 0
                    or not math.isfinite(self.half_distance)):
                raise ValueError("Stacking start half-score distance must be a positive finite number.")
        if self.distance_pattern is not None and not isinstance(self.distance_pattern, DistancePattern):
            if not isinstance(self.distance_pattern, dict):
                raise TypeError("Distance pattern must contain an enable setting and intervals.")
            object.__setattr__(self, "distance_pattern", DistancePattern(**self.distance_pattern))

    def to_document(self) -> dict:
        preference = {"axis": self.axis, "position": self.position,
                      "half_distance": self.half_distance, "enabled": self.enabled}
        if self.distance_pattern is not None:
            preference["distance_pattern"] = self.distance_pattern.to_document()
        return preference


STACKING_START_OFF = StackingStartPreference("off")


@dataclass(frozen=True)
class BlockStackingStart:
    row: StackingStartPreference | None = None
    slot: StackingStartPreference | None = None

    def to_document(self) -> dict:
        return {axis: preference.to_document() if (preference := getattr(self, axis)) is not None else None
                for axis in STACKING_START_AXES}

    @classmethod
    def from_preference(cls, preference: StackingStartPreference) -> "BlockStackingStart":
        if preference.axis == "off":
            return cls()
        return cls(**{preference.axis: preference})


@dataclass(frozen=True)
class HeuristicSettings:
    # Default values; options supplied in config.toml override these.
    w_delta_container_mass: float = 10.0
    hl_delta_container_mass: float = 5000.0
    w_equipment_distance: float = 10.0
    hl_equipment_distance: float = 5.0
    min_value: float = 0.001
    no_delta_container_mass_value: float = 0.1
    # Legacy values supply either independent setting when it is omitted.
    size_cluster_radius: int = 3
    hl_size_cluster_distance: float = 1.5
    size_cluster_prior: float = 2.0
    size_cluster_bias: float = 1.0
    size_cluster_reward_radius: float | None = None
    hl_size_cluster_reward_distance: float | None = None
    size_cluster_reward_prior: float | None = None
    size_cluster_reward_bias: float | None = None
    size_cluster_penalty_radius: int | None = None
    hl_size_cluster_penalty_distance: float | None = None
    size_cluster_penalty_prior: float | None = None
    size_cluster_penalty_bias: float | None = None
    enable_delta_container_mass: bool = True
    enable_equipment_distance: bool = True
    enable_size_cluster: bool = True
    enable_size_cluster_reward: bool | None = None
    enable_size_cluster_penalty: bool | None = None
    unreachable_destination_multiplier: float = 0.25
    occupied_access_loss_weight: float = 1.0
    future_access_loss_weight: float = 1.0
    unsafe_stacking_multiplier: float = 0.25
    stacking_safety_limit_multiplier: float | None = None
    overcapacity_tier_multiplier: float = 0.01
    heavier_container_fallback_score: float | None = None
    equipment_outside_block_fallback_score: float | None = None
    scan_order: str = "slot_wise"
    # Accept legacy yard-wide settings. Each block now controls its own scoring.
    enable_block_stacking_start: bool = False
    stacking_start_axis: str = "off"
    stacking_start_position: int = 1
    hl_stacking_start_distance: float = 2.0
    enable_size_cluster_penalty_cutoff: bool = True
    enable_size_cluster_reward_cutoff: bool = True
    heavy_container_penalty_multiplier: float = 0.5
    size_cluster_20ft_multiplier: float = 0.0
    size_cluster_40ft_multiplier: float = 1.0
    enable_size_cluster_reward_row_cutoff: bool | None = None
    enable_size_cluster_reward_slot_cutoff: bool | None = None
    enable_size_cluster_penalty_row_cutoff: bool | None = None
    enable_size_cluster_penalty_slot_cutoff: bool | None = None
    size_cluster_reward_row_distance: float | None = None
    size_cluster_reward_slot_distance: float | None = None
    size_cluster_penalty_row_distance: int | None = None
    size_cluster_penalty_slot_distance: int | None = None
    hl_size_cluster_reward_row_distance: float | None = None
    size_cluster_reward_row_bias: float | None = None
    size_cluster_reward_row_prior: float | None = None
    hl_size_cluster_reward_slot_distance: float | None = None
    size_cluster_reward_slot_bias: float | None = None
    size_cluster_reward_slot_prior: float | None = None
    hl_size_cluster_penalty_row_distance: float | None = None
    size_cluster_penalty_row_bias: float | None = None
    size_cluster_penalty_row_prior: float | None = None
    hl_size_cluster_penalty_slot_distance: float | None = None
    size_cluster_penalty_slot_bias: float | None = None
    size_cluster_penalty_slot_prior: float | None = None
    enable_size_cluster_reward_row: bool | None = None
    enable_size_cluster_reward_slot: bool | None = None
    enable_size_cluster_penalty_row: bool | None = None
    enable_size_cluster_penalty_slot: bool | None = None
    hl_slot_adjacency: float = 1.0

    def __post_init__(self) -> None:
        if self.stacking_safety_limit_multiplier is None:
            object.__setattr__(self, "stacking_safety_limit_multiplier", self.unsafe_stacking_multiplier)
        for term in ("reward", "penalty"):
            name = f"enable_size_cluster_{term}"
            if getattr(self, name) is None:
                object.__setattr__(self, name, self.enable_size_cluster)
            for parameter in ("radius", "prior", "bias"):
                name = f"size_cluster_{term}_{parameter}"
                if getattr(self, name) is None:
                    object.__setattr__(self, name, getattr(self, f"size_cluster_{parameter}"))
            name = f"hl_size_cluster_{term}_distance"
            if getattr(self, name) is None:
                object.__setattr__(self, name, self.hl_size_cluster_distance)
            for axis in ("row", "slot"):
                name = f"enable_size_cluster_{term}_{axis}"
                if getattr(self, name) is None:
                    object.__setattr__(self, name, getattr(self, f"enable_size_cluster_{term}"))
                name = f"enable_size_cluster_{term}_{axis}_cutoff"
                if getattr(self, name) is None:
                    object.__setattr__(self, name, getattr(self, f"enable_size_cluster_{term}_cutoff"))
                name = f"size_cluster_{term}_{axis}_distance"
                if getattr(self, name) is None:
                    object.__setattr__(self, name, getattr(self, f"size_cluster_{term}_radius"))
                for parameter in ("bias", "prior"):
                    name = f"size_cluster_{term}_{axis}_{parameter}"
                    if getattr(self, name) is None:
                        object.__setattr__(self, name, getattr(self, f"size_cluster_{term}_{parameter}"))
                name = f"hl_size_cluster_{term}_{axis}_distance"
                if getattr(self, name) is None:
                    object.__setattr__(self, name, getattr(self, f"hl_size_cluster_{term}_distance"))

        whole_distances = (
            "size_cluster_radius", "size_cluster_penalty_radius",
            "size_cluster_penalty_row_distance", "size_cluster_penalty_slot_distance",
        )
        for field in fields(self):
            name = field.name
            value = getattr(self, name)
            if name == "scan_order":
                if value not in ("row_wise", "slot_wise"):
                    raise ValueError("scan_order must be 'row_wise' or 'slot_wise'.")
                continue
            if name == "stacking_start_axis":
                if value not in ("off", "row", "slot"):
                    raise ValueError("stacking_start_axis must be 'off', 'row', or 'slot'.")
                continue
            if name == "stacking_start_position" and type(value) is not int:
                raise TypeError("stacking_start_position must be an integer.")
            if value is None and name in (
                "heavier_container_fallback_score", "equipment_outside_block_fallback_score",
            ):
                continue
            if field.type in (bool, bool | None):
                if type(value) is not bool:
                    raise TypeError(f"{name} must be a boolean.")
                continue
            if name in whole_distances and type(value) is not int:
                raise TypeError(f"{name} must be an integer.")
            if type(value) not in (int, float):
                raise TypeError(f"{name} must be numeric.")
            try:
                finite = math.isfinite(value)
            except OverflowError:
                finite = False
            if not finite:
                raise ValueError(f"{name} must be finite.")
            if name in (
                "unreachable_destination_multiplier", "unsafe_stacking_multiplier",
                "stacking_safety_limit_multiplier",
                "overcapacity_tier_multiplier", "heavy_container_penalty_multiplier",
            ):
                if not 0 <= value <= 1:
                    raise ValueError(f"{name} must be between 0 and 1.")
            elif name in whole_distances or name in (
                "size_cluster_reward_radius", "size_cluster_reward_row_distance", "size_cluster_reward_slot_distance",
                "size_cluster_bias", "size_cluster_reward_bias", "size_cluster_penalty_bias",
                "size_cluster_reward_row_bias", "size_cluster_reward_slot_bias",
                "size_cluster_penalty_row_bias", "size_cluster_penalty_slot_bias",
                "size_cluster_20ft_multiplier", "size_cluster_40ft_multiplier",
                "occupied_access_loss_weight",
                "future_access_loss_weight", "no_delta_container_mass_value",
                "heavier_container_fallback_score",
            ):
                if value < 0:
                    raise ValueError(f"{name} must be non-negative.")
            elif value <= 0:
                raise ValueError(f"{name} must be positive.")
