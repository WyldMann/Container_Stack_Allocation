"""Validate and serialize block border access and scoring settings."""

import csv
import json
from dataclasses import dataclass, replace
from io import StringIO
from math import isfinite
from typing import Literal

from config.application.heuristic_settings import BlockStackingStart, StackingStartPreference
from config.csv_import.mapping_settings import (
    BLOCK_PRIORITY_MULTIPLIER_COLUMN, BLOCK_SETTINGS_SCHEMA, LEGACY_STACKING_START_COLUMNS, STACKING_START_AXIS_COLUMNS,
    STACKING_START_DISTANCE_PATTERN_COLUMNS,
)
from entities.feasibility.equipment_access import BlockBorderAccessPolicy
from utils import strGeneralize

SIDES = BLOCK_SETTINGS_SCHEMA.required[1:]
HEADERS = tuple(field.upper() for field in BLOCK_SETTINGS_SCHEMA.required)
OPTIONAL_HEADERS = tuple(field.upper() for field in BLOCK_SETTINGS_SCHEMA.optional)
BLOCK_PRIORITY_MULTIPLIER_HEADER = BLOCK_PRIORITY_MULTIPLIER_COLUMN.upper()
STACKING_START_EXPORT_HEADERS = ("STACKING_START_AXIS",) + tuple(
    field.upper() for columns in STACKING_START_AXIS_COLUMNS.values() for field in columns
)
DISTANCE_PATTERN_HEADERS = tuple(column.upper() for column in STACKING_START_DISTANCE_PATTERN_COLUMNS.values())


@dataclass(frozen=True)
class BlockSettings:
    border_access: BlockBorderAccessPolicy
    # A missing value lets legacy TOML supply the override. Inherit explicitly clears it.
    stacking_start: BlockStackingStart | StackingStartPreference | Literal["inherit"] | None = None
    block_priority_multiplier: float = 1.0

    def __post_init__(self):
        if isinstance(self.stacking_start, StackingStartPreference):
            object.__setattr__(self, "stacking_start", BlockStackingStart.from_preference(self.stacking_start))
        object.__setattr__(self, "block_priority_multiplier", parse_block_priority_multiplier(self.block_priority_multiplier))


def parse_block_priority_multiplier(raw) -> float:
    message = "Block priority multiplier must be a finite number of 0 or more."
    if isinstance(raw, bool):
        raise ValueError(message)
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(message) from error
    if not isfinite(value) or value < 0:
        raise ValueError(message)
    return value


def _read_stacking_start(row):
    def value(column):
        return "" if row.get(column) is None else str(row[column]).strip()

    def enabled(column):
        setting = value(column).lower()
        if setting not in ("", "true", "false"):
            raise ValueError(f"{column.upper()} must be TRUE or FALSE.")
        return setting == "true"

    def preference(axis, position, half_distance, flag, pattern=""):
        distance_pattern = json.loads(pattern) if pattern else None
        if pattern and not isinstance(distance_pattern, dict):
            raise ValueError("Distance pattern must contain an enable setting and intervals.")
        return StackingStartPreference(axis, int(position) if position else None,
                                       float(half_distance) if half_distance else None, enabled(flag), distance_pattern)

    axis, position, half_distance, flag = LEGACY_STACKING_START_COLUMNS
    legacy_axis = value(axis).lower()
    if any(value(column) for column in LEGACY_STACKING_START_COLUMNS):
        if legacy_axis in ("", "inherit") and not value(position) and not value(half_distance) and not enabled(flag):
            legacy = "inherit"
        else:
            legacy = BlockStackingStart.from_preference(preference(legacy_axis, value(position), value(half_distance), flag))
    else:
        legacy = None
    axes = {}
    for axis, (position, half_distance, flag) in STACKING_START_AXIS_COLUMNS.items():
        pattern = value(STACKING_START_DISTANCE_PATTERN_COLUMNS[axis])
        if pattern or any(value(column) for column in (position, half_distance, flag)):
            axes[axis] = preference(axis, value(position), value(half_distance), flag, pattern)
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
        multiplier = row.get(BLOCK_PRIORITY_MULTIPLIER_COLUMN)
        if multiplier is None or (isinstance(multiplier, str) and not multiplier.strip()):
            multiplier = 1.0
        try:
            settings[block_id] = BlockSettings(BlockBorderAccessPolicy(**values), preference, multiplier)
        except ValueError as error:
            raise ValueError(f"Block {block_id}: {error}") from error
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
    include_pattern = any(
        preference.distance_pattern is not None
        for block in settings.values() for axis in STACKING_START_AXIS_COLUMNS
        if (preference := getattr(block.stacking_start, axis, None)) is not None
    )
    headers = HEADERS + (STACKING_START_EXPORT_HEADERS if include_start else ())
    writer.writerow(headers + (BLOCK_PRIORITY_MULTIPLIER_HEADER,) + (DISTANCE_PATTERN_HEADERS if include_pattern else ()))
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
        row.append(block.block_priority_multiplier)
        if include_pattern:
            for axis in STACKING_START_AXIS_COLUMNS:
                preference = getattr(block.stacking_start, axis, None)
                pattern = preference.distance_pattern if preference is not None else None
                row.append(json.dumps(pattern.to_document(), separators=(",", ":")) if pattern is not None else None)
        writer.writerow(row)
    return stream.getvalue()


def read_policies(text):
    return {block_id: settings.border_access for block_id, settings in read_block_settings(text).items()}


def update_block_settings_csv(text, block_id, settings, columns):
    """Replace one block in an active input, preserving other rows and mapped headers."""
    reader = csv.DictReader(StringIO(text.lstrip("\ufeff")))
    headers = list(reader.fieldnames or [])
    rows = list(reader)
    lookup = {header.strip().casefold(): header for header in headers}
    if len(lookup) != len(headers) or any(None in row or None in row.values() for row in rows):
        raise ValueError("Block settings input has ambiguous headers or incomplete rows.")
    resolved = {}
    for field in BLOCK_SETTINGS_SCHEMA.fields:
        expected = columns.get(field, field)
        resolved[field] = lookup.get(expected.strip().casefold(), expected)
    serialized = next(csv.DictReader(StringIO(block_settings_csv({block_id: settings}))))
    for header in serialized:
        mapped = resolved[header.lower()]
        if mapped not in headers:
            headers.append(mapped)
    matches = [row for row in rows if strGeneralize(row.get(resolved["block_id"], "").strip()) == block_id]
    if len(matches) > 1:
        raise ValueError(f"Duplicate block settings for block {block_id}.")
    row = matches[0] if matches else {}
    if not matches:
        rows.append(row)
    # Clear legacy preferences and patterns too, so removed settings cannot reappear on reset.
    for field, mapped in resolved.items():
        if mapped in headers:
            row[mapped] = serialized.get(field.upper(), "")
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=headers, restval="")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def read_block_settings(text):
    if not isinstance(text, str):
        raise ValueError("Block settings must be CSV text.")
    reader = csv.DictReader(StringIO(text.lstrip("\ufeff")))
    headers = reader.fieldnames or []
    if (len(set(headers)) != len(headers) or not set(HEADERS) <= set(headers)
            or set(headers) - set(HEADERS + OPTIONAL_HEADERS)):
        raise ValueError("Block settings CSV requires BLOCK_ID,ABOVE,BELOW,LEFT,RIGHT headers.")
    records = []
    for row in reader:
        if None in row or None in row.values():
            raise ValueError("Block settings CSV rows must have as many values as headers.")
        records.append({key.lower(): value for key, value in row.items()})
    return block_settings(records)
