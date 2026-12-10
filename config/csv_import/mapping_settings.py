from dataclasses import dataclass, field
from typing import Mapping

from ..application.heuristic_settings import STACKING_START_AXES


@dataclass(frozen=True)
class CSVSchema:
    required: tuple[str, ...]
    optional: tuple[str, ...] = ()

    @property
    def fields(self) -> tuple[str, ...]:
        return self.required + self.optional


@dataclass(frozen=True)
class CSVMappingProfile:
    name: str
    schema: CSVSchema
    columns: Mapping[str, str]
    filter_columns: Mapping[str, str] = field(default_factory=dict)
    branch_kind: str = "id"


CONTAINER_SCHEMA = CSVSchema(
    required=tuple(
        "container_id principal container_condition container_fill container_grade "
        "pol pod vessel voyage weight move_time".split()
    ),
    optional=tuple(
        "container_size branch_id block_code row_no slot_no tier_no "
        "operation_type pot vessel_operator".split()
    ),
)

LEGACY_STACKING_START_COLUMNS = ("stacking_start_axis", "stacking_start_position", "stacking_start_half_distance",
                                 "stacking_start_enabled")
STACKING_START_AXIS_COLUMNS = {
    axis: tuple(f"stacking_start_{axis}_{field}" for field in ("position", "half_distance", "enabled"))
    for axis in STACKING_START_AXES
}
STACKING_START_DISTANCE_PATTERN_COLUMNS = {axis: f"stacking_start_{axis}_distance_pattern"
                                           for axis in STACKING_START_AXES}
BLOCK_PRIORITY_MULTIPLIER_COLUMN = "block_priority_multiplier"
BLOCK_SETTINGS_SCHEMA = CSVSchema(
    required=("block_id", "above", "below", "left", "right"),
    optional=(LEGACY_STACKING_START_COLUMNS
              + tuple(column for columns in STACKING_START_AXIS_COLUMNS.values() for column in columns)
              + tuple(STACKING_START_DISTANCE_PATTERN_COLUMNS.values())
              + (BLOCK_PRIORITY_MULTIPLIER_COLUMN,)),
)

SCHEMAS = {
    "block_settings": BLOCK_SETTINGS_SCHEMA,
    "terminal_branches": CSVSchema(required=(
        "branch_id", "terminal_id", "branch_code", "branch_name",
    )),
    "yard_blocks": CSVSchema(required=tuple(
        "block_id branch_id block_code row_count slot_count "
        "max_tier pos_x pos_y".split()
    )),
    "removed_slots": CSVSchema(
        required=("block_id", "row_no", "slot_no"),
    ),
    "parameters": CSVSchema(
        required=tuple(
            "parameter_id parameter_name principal principal_score "
            "container_condition container_condition_score "
            "container_fill container_fill_score "
            "container_size container_size_score container_grade container_grade_score "
            "pol pod route_score vessel voyage vessel_voyage_score "
            "weight_start weight_end weight_range_score".split()
        ),
        optional=("and_score", "operation_type", "operation_type_score", "param_color"),
    ),
    "yard_planning": CSVSchema(
        required=("parameter_id", "block_id", "row_no", "slot_no"),
    ),
    "existing_containers": CONTAINER_SCHEMA,
    "inbound_containers": CONTAINER_SCHEMA,
    "master_equipment": CSVSchema(
        required=("equipment_code", "equipment_type"),
        optional=("branch_id",),
    ),
    "equipment_history": CSVSchema(
        required=(
            "equipment_code", "branch_id", "block_code",
            "row_no", "slot_no", "move_time",
        ),
    ),
}

OPTIONAL_DATASETS = ("block_settings",)
REQUIRED_DATASETS = tuple(name for name in SCHEMAS if name not in OPTIONAL_DATASETS)

LEGACY_BLOCK_SETTINGS_DATASET = "block_accessibility"


def normalize_block_settings_key(datasets):
    if not isinstance(datasets, dict) or LEGACY_BLOCK_SETTINGS_DATASET not in datasets:
        return datasets
    normalized = dict(datasets)
    normalized.setdefault("block_settings", normalized.pop(LEGACY_BLOCK_SETTINGS_DATASET))
    return normalized
