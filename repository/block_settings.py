"""Validate and serialize block border access and stacking-start preferences."""

import csv
from dataclasses import dataclass, replace
from io import StringIO
from typing import Literal

from config.application.heuristic_settings import BlockStackingStart, StackingStartPreference
from config.csv_import.mapping_settings import BLOCK_SETTINGS_SCHEMA, LEGACY_STACKING_START_COLUMNS, STACKING_START_AXIS_COLUMNS
from entities.feasibility.equipment_access import BlockBorderAccessPolicy
from utils import strGeneralize

SIDES = BLOCK_SETTINGS_SCHEMA.required[1:]
HEADERS = tuple(field.upper() for field in BLOCK_SETTINGS_SCHEMA.required)
STACKING_START_HEADERS = tuple(field.upper() for field in BLOCK_SETTINGS_SCHEMA.optional)
STACKING_START_EXPORT_HEADERS = ("STACKING_START_AXIS",) + tuple(
    field.upper() for columns in STACKING_START_AXIS_COLUMNS.values() for field in columns
)


@dataclass(frozen=True)
class BlockSettings:
    border_access: BlockBorderAccessPolicy
    # A missing value lets legacy TOML supply the override. Inherit explicitly clears it.
    stacking_start: BlockStackingStart | StackingStartPreference | Literal["inherit"] | None = None

    def __post_init__(self):
        if isinstance(self.stacking_start, StackingStartPreference):
            object.__setattr__(self, "stacking_start", BlockStackingStart.from_preference(self.stacking_start))


def _read_stacking_start(row):
    def value(column):
        return "" if row.get(column) is None else str(row[column]).strip()

    def enabled(column):
        setting = value(column).lower()
        if setting not in ("", "true", "false"):
            raise ValueError(f"{column.upper()} must be TRUE or FALSE.")
        return setting == "true"

    def preference(axis, position, half_distance, flag):
        return StackingStartPreference(axis, int(position) if position else None,
                                       float(half_distance) if half_distance else None, enabled(flag))

    axis, position, half_distance, flag = LEGACY_STACKING_START_COLUMNS
    legacy_axis = value(axis).lower()
    if any(value(column) for column in LEGACY_STACKING_START_COLUMNS):
        if legacy_axis in ("", "inherit") and not value(position) and not value(half_distance) and not enabled(flag):
            legacy = "inherit"
        else:
            legacy = BlockStackingStart.from_preference(preference(legacy_axis, value(position), value(half_distance), flag))
    else:
        legacy = None
    axes = {
        axis: preference(axis, value(position), value(half_distance), flag)
        for axis, (position, half_distance, flag) in STACKING_START_AXIS_COLUMNS.items()
        if any(value(column) for column in (position, half_distance, flag))
    }
    if not axes:
        return legacy
    return replace(legacy, **axes) if isinstance(legacy, BlockStackingStart) else BlockStackingStart(**axes)


def block_settings(records):
    settings = {}
    for row in records:
        block_id = strGeneralize(str(row.get("block_id", "")).strip())
        if not block_id:
            raise ValueError("Block settings require a block ID.")
        if block_id in settings:
            raise ValueError(f"Duplicate block settings for block {block_id}.")
        values = {}
        for side in SIDES:
            value = row.get(side)
            if type(value) is bool:
                values[side] = value
            elif isinstance(value, str) and value.strip().lower() in ("true", "false"):
                values[side] = value.strip().lower() == "true"
            else:
                raise ValueError(f"Block {block_id}: {side.upper()} must be TRUE or FALSE.")
        try:
            preference = _read_stacking_start(row)
        except (ValueError, TypeError, OverflowError) as error:
            raise ValueError(f"Block {block_id}: invalid stacking start ({error}).") from error
        settings[block_id] = BlockSettings(BlockBorderAccessPolicy(**values), preference)
    return settings


def access_policies(records):
    return {block_id: settings.border_access for block_id, settings in block_settings(records).items()}


def stacking_start_overrides(settings, legacy=None):
    overrides = dict(legacy or {})
    for block_id, block in settings.items():
        if block.stacking_start == "inherit":
            overrides.pop(block_id, None)
        elif block.stacking_start is not None:
            overrides[block_id] = block.stacking_start
    return overrides


def policies_csv(policies):
    return block_settings_csv({block_id: BlockSettings(policy) for block_id, policy in policies.items()})


def block_settings_csv(settings):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    include_start = any(block.stacking_start is not None for block in settings.values())
    writer.writerow(HEADERS + (STACKING_START_EXPORT_HEADERS if include_start else ()))
    for block_id, block in sorted(settings.items()):
        row = [block_id, *(str(getattr(block.border_access, side)).upper() for side in SIDES)]
        if include_start:
            start = block.stacking_start
            if isinstance(start, BlockStackingStart):
                row.append(None if start.row or start.slot else "off")
            else:
                row.append(start)
            for axis in STACKING_START_AXIS_COLUMNS:
                preference = getattr(start, axis, None)
                row.extend((preference.position, preference.half_distance, str(preference.enabled).upper())
                           if preference is not None else (None, None, None))
        writer.writerow(row)
    return stream.getvalue()


def read_policies(text):
    return {block_id: settings.border_access for block_id, settings in read_block_settings(text).items()}


def read_block_settings(text):
    if not isinstance(text, str):
        raise ValueError("Block settings must be CSV text.")
    reader = csv.DictReader(StringIO(text.lstrip("\ufeff")))
    headers = reader.fieldnames or []
    if (len(set(headers)) != len(headers) or not set(HEADERS) <= set(headers)
            or set(headers) - set(HEADERS + STACKING_START_HEADERS)):
        raise ValueError("Block settings CSV requires BLOCK_ID,ABOVE,BELOW,LEFT,RIGHT headers.")
    records = []
    for row in reader:
        if None in row or None in row.values():
            raise ValueError("Block settings CSV rows must have as many values as headers.")
        records.append({key.lower(): value for key, value in row.items()})
    return block_settings(records)
