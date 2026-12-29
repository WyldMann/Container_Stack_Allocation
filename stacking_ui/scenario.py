"""Prepare CSV scenarios with the existing repository and yard rules.

prepare_scenario returns the actual Yard and ordered inbound inputs to future
simulation callers. public_preview returns only JSON-safe review information.
No placements, output CSV writes, or changes to project configuration occur.
"""

from collections import Counter, defaultdict, deque
import csv
from dataclasses import asdict
from pathlib import Path
import tempfile
import warnings

from config.application.config_loader import ConfigurationError
from config.application.input_config import parse_input_config
from config.application.input_filters import branch_input_settings
from config.csv_import.mapping_settings import SCHEMAS
from entities import Container, Yard
from entities.bad_yard_data import BadYardData, PlacementRejected
from repository import CSVLoader, InputError, load_yard_inputs
from repository.repository import Repository
from repository.block_settings import block_settings, stacking_start_overrides
from utils import parse_optional_finite_float, strGeneralize
from utils.container_condition import normalize_container_condition

from .configuration import configuration, draft_files, dump_toml, portable_input
from .yard_view import yard_view


def issue(dataset, message, *, severity="error", sources=(), field=None, category="input"):
    return {"dataset": dataset, "severity": severity, "category": category,
            "message": message, "field": field, "sources": list(sources)}


def _count(value):
    if isinstance(value, dict):
        return sum(len(items) for items in value.values())
    return len(value)


def inbound_queue_row(record, position, input_position, *, weight, status="pending", reason=None, sources=()):
    return {"position": position, "input_position": input_position,
            "container_id": record["container_id"],
            "size": record["container_size"], "operation": record["operation_type"],
            "condition": normalize_container_condition(record["container_condition"]), "grade": record["container_grade"],
            "fill": record["container_fill"], "principal": record["principal"],
            "pol": record["pol"], "pot": record["pot"], "pod": record["pod"],
            "vessel": record["vessel"], "voyage": record["voyage"],
            "vessel_operator": record["vessel_operator"], "move_time": record["move_time"],
            "weight": weight, "entered_weight": parse_optional_finite_float(record["weight"]),
            "status": status, "reason": reason, "sources": list(sources)}


def prepare_scenario(payload):
    """Build independent branch previews from one immutable request draft."""
    settings, mapping, profiles, input_document = configuration(payload)
    files = draft_files(payload, profiles, input_document)
    input_document = portable_input(input_document)
    result = {"branches": [], "issues": [], "datasets": {},
              "config_toml": dump_toml(settings.to_document()),
              "mapping_toml": dump_toml(mapping), "input_toml": dump_toml(input_document),
              "equipment_scope": settings.equipment_scope}
    source_records = {}
    with tempfile.TemporaryDirectory(prefix="stacking-import-") as temporary:
        root = Path(temporary)
        (root / "csv_mapping.toml").write_text(dump_toml(mapping), encoding="utf-8")
        for name in SCHEMAS:
            upload = files.get(name)
            if isinstance(upload, dict) and upload.get("error"):
                result["issues"].append(issue(name, upload["error"]))
                continue
            if not isinstance(upload, dict) or not isinstance(upload.get("content"), str):
                result["issues"].append(issue(name, "Select a CSV or explicitly choose an empty dataset."))
                continue
            filename = upload.get("name", name + ".csv")
            if not isinstance(filename, str) or not filename.lower().endswith(".csv"):
                result["issues"].append(issue(name, "The selected file must be a UTF-8 CSV."))
                continue
            # Names supplied by the browser are labels only, never paths.
            path = root / (name + ".csv")
            path.write_text(upload["content"].lstrip("\ufeff"), encoding="utf-8", newline="")
            try:
                records = Repository(CSVLoader(path), profiles[name]).read_source_records()
            except (InputError, UnicodeError, ValueError, csv.Error) as error:
                message = str(error).replace(str(path), filename)
                result["issues"].append(issue(name, message))
                continue
            # Retain source scope columns too: parameters/equipment may reuse IDs
            # across branches even when those columns are not domain fields.
            with CSVLoader(path).open() as (headers, raw_rows):
                header_lookup = {header.strip().casefold(): header for header in headers}
                scopes = {location: {field: raw.get(header_lookup.get(column.strip().casefold()), "")
                                     for field, column in profiles[name].filter_columns.items()}
                          for location, raw in raw_rows}
            source_records[name] = [
                ({"file": filename, "line": int(location.rsplit("line ", 1)[1])}, record, scopes[location])
                for location, record in records
            ]
            result["datasets"][name] = {"file": filename, "rows": len(records),
                "columns": {field: profiles[name].columns.get(field, field)
                            for field in profiles[name].schema.fields}}
        # The shared validator still handles filter types and all source choices.
        input_settings = parse_input_config(input_document, base_dir=root)
        if not input_settings["filters"].get("branch_code"):
            raise ConfigurationError("Select at least one branch code; each yard is prepared separately.")
        if any(problem["dataset"] != "inbound_containers" for problem in result["issues"]):
            return result
        inbound_available = "inbound_containers" in source_records
        if not inbound_available:
            input_settings["sources"].pop("inbound_containers", None)
            source_records["inbound_containers"] = []
        known_codes = {row["branch_code"].strip().upper() for _, row, _ in source_records["terminal_branches"]}
        known_ids = {strGeneralize(row["branch_id"].strip()) for _, row, _ in source_records["terminal_branches"]}
        # Existing containers are validated in the selected branches. Rows in
        # a shared yard snapshot with other branch values are outside that scope.
        for name in ("inbound_containers", "master_equipment", "equipment_history"):
            for origin, row, _ in source_records[name]:
                identity = row["branch_id"].strip().upper()
                if name in ("inbound_containers", "master_equipment") and not identity:
                    continue
                known = known_codes if profiles[name].branch_kind == "code" else known_ids
                if profiles[name].branch_kind == "id":
                    identity = strGeneralize(identity)
                if identity not in known:
                    result["issues"].append(issue(name, "Unknown or missing branch reference; record cannot be assigned to a yard.",
                                                  sources=[origin], field="branch_id", severity="warning"))
        for selection in branch_input_settings(input_settings):
            code = selection["filters"]["branch_code"]
            branch = {"branch_code": code, "issues": [], "queue": [], "yard": None,
                      "inputs": None, "counts": {}, "summary": {},
                      "container_profile": profiles["existing_containers"],
                      "inbound_available": inbound_available}
            result["branches"].append(branch)

            def record_skipped_row(name, location, error):
                filename = files[name].get("name", name + ".csv")
                line = int(location.rsplit(", line ", 1)[1])
                message = str(error).removeprefix(location + ": ")
                branch["issues"].append(issue(name, f"{message} Record skipped.",
                                              sources=[{"file": filename, "line": line}], severity="warning"))

            try:
                inputs = load_yard_inputs(selection, include_shifting=False, on_row_error=record_skipped_row)
                branch["inputs"] = inputs
                branch["branch_name"] = inputs["terminal_branches"][0]["branch_name"]
                branch["counts"] = {name: len(value) if name != "yard_planning" else _count(value)
                                    for name, value in inputs.items()}
                _build_branch(branch, inputs, settings, profiles, source_records)
            except (InputError, ConfigurationError, ValueError, TypeError, KeyError, OverflowError) as error:
                message = str(error)
                for name, upload in files.items():
                    message = message.replace(str(root / (name + ".csv")), upload.get("name", name + ".csv"))
                branch["issues"].append(issue("scenario", message))
    return result


def _build_branch(branch, inputs, settings, profiles, source_records):
    branch_id = inputs["terminal_branches"][0]["branch_id"]
    code = branch["branch_code"]

    def in_scope(scope):
        identity = inputs["terminal_branches"][0]
        for field, actual in scope.items():
            expected = identity[field]
            if field == "branch_code":
                if actual.strip().upper() != code:
                    return False
            else:
                try:
                    expected = int(expected)
                except ValueError:
                    pass
                if not CSVLoader._matches(actual, expected):
                    return False
        return True

    source_indexes = {}

    def source_index(name, fields):
        index = defaultdict(list)
        for origin, raw, scope in source_records[name]:
            if not in_scope(scope):
                continue
            row = Repository.normalize_record(raw, profiles[name])
            if name == "terminal_branches":
                row = {key: value.strip() for key, value in raw.items()}
            if profiles[name].branch_kind == "code" and row.get("branch_id", "").strip().upper() == code:
                row["branch_id"] = branch_id
            # A blank inbound branch intentionally belongs to each selected run.
            if name in ("existing_containers", "inbound_containers", "master_equipment", "equipment_history"):
                expected_id = branch_id if profiles[name].branch_kind == "code" else strGeneralize(branch_id)
                if row.get("branch_id", "").strip() not in ("", expected_id):
                    continue
            index[tuple(row.get(key) for key in fields)].append(origin)
        return index

    def sources(name, criteria):
        fields = tuple(sorted(criteria))
        key = (name, fields)
        if key not in source_indexes:
            source_indexes[key] = source_index(name, fields)
        return source_indexes[key].get(tuple(criteria[field] for field in fields), ())

    def add(name, message, criteria=None, **kwargs):
        branch["issues"].append(issue(name, message,
            sources=sources(name, criteria) if criteria is not None else (), **kwargs))

    # Surface genuinely unknown references which the legacy scoping pass drops.
    # References to a known block in another branch are simply out of scope.
    known_blocks = {strGeneralize(row["block_id"]) for _, row, _ in source_records["yard_blocks"]}
    known_coords = {(strGeneralize(row["branch_id"]), strGeneralize(row["block_code"]))
                    for _, row, _ in source_records["yard_blocks"]}
    for name in ("removed_slots", "yard_planning", "existing_containers", "block_settings"):
        for origin, raw, scope in source_records[name]:
            if not in_scope(scope):
                continue
            row = Repository.normalize_record(raw, profiles[name])
            if name == "existing_containers":
                row_branch = row["branch_id"].strip().upper()
                expected = code if profiles[name].branch_kind == "code" else branch_id
                if row_branch != expected:
                    continue
                unknown = (branch_id, row["block_code"]) not in known_coords
            else:
                unknown = row["block_id"] not in known_blocks
            if unknown:
                branch["issues"].append(issue(name, "Unknown block reference; record was excluded by yard filtering.",
                    sources=[origin], field="block_code" if name == "existing_containers" else "block_id",
                    severity="warning"))

    existing_containers = []
    for row in inputs["existing_containers"]:
        try:
            container = Container(**row)
        except (ValueError, TypeError, OverflowError, OSError) as error:
            add("existing_containers", f"{error}. Record skipped.", row, field="move_time", severity="warning")
            continue
        if row["weight"].strip() and container.getWeight() is None:
            add("existing_containers", "Invalid weight is treated as unknown by the stacking engine.", row,
                field="weight", severity="warning")
        existing_containers.append(row)

    # Guard accidental enormous grids before allocating nested Stack objects.
    cells = 0
    for row in inputs["yard_blocks"]:
        try:
            cells += max(0, int(row["row_count"])) * max(0, int(row["slot_count"])) * max(0, int(row["max_tier"]))
        except ValueError:
            continue  # Existing domain validation reports malformed dimensions.
    if cells > 2_000_000:
        add("yard_blocks", "Preview exceeds the limit of 2,000,000 tier cells. Check block dimensions.")
        return

    with warnings.catch_warnings(record=True) as recorded:
        warnings.simplefilter("always")
        settings_by_block = block_settings(inputs.get("block_settings", []))
        yard = Yard(
            yard_blocks_input=inputs["yard_blocks"], removed_slots_input=inputs["removed_slots"],
            parameters_input=inputs["parameters"], yard_planning_input=inputs["yard_planning"],
            containers_input=existing_containers, equipment_input=inputs["master_equipment"],
            equipment_locations_input=inputs["equipment_history"],
            border_access_policies={block_id: block.border_access for block_id, block in settings_by_block.items()},
            feasibility_settings=settings.feasibility, heuristic_settings=settings.heuristic,
            equipment_scope=settings.equipment_scope,
            stacking_start_by_block=stacking_start_overrides(settings_by_block, settings.stacking_start_by_block.get(code)),
            block_priority_multipliers={block_id: block.block_priority_multiplier for block_id, block in settings_by_block.items()},
        )
    branch["yard"] = yard
    for warning in recorded:
        add("master_equipment", str(warning.message), severity="warning")
    bad = yard.bad_data
    categories = {"block": "yard_blocks", "parameter": "parameters", "removed_slot": "removed_slots",
                  "yard_planning": "yard_planning"}

    def location_criteria(location):
        return {"block_id": location[0], "row_no": str(location[1] + 1), "slot_no": str(location[2] + 1)}

    for problem in bad.getImportErrors():
        name = categories[problem.category]
        criteria = problem.record
        if problem.category == "removed_slot":
            criteria = location_criteria(criteria)
        elif problem.category == "yard_planning":
            criteria = location_criteria(criteria["location"]) | {"parameter_id": criteria["parameter_id"]}
        add(name, problem.reason, criteria, category=problem.category, severity="warning")
    for parameter, block, row, slot in bad.getYPOutOfRange():
        add("yard_planning", "Yard planning coordinates are outside the block.",
            location_criteria((block, row, slot)) | {"parameter_id": parameter}, severity="warning")

    for containers, message in (
        (bad.getIncompleteExistingContainers(), "Existing container has an incomplete ID, size, or coordinates; record skipped."),
        (bad.getDuplicateExistingContainerIDs(), "Duplicate existing container ID; record skipped."),
        (bad.getContainerCoordsInvalid(), "Invalid container coordinates or incompatible footprint; record skipped."),
    ):
        for container in containers:
            add("existing_containers", message, {"container_id": container.getId(),
                **dict(zip(("branch_id", "block_code", "row_no", "slot_no", "tier_no"), container.getCoordsStr()))},
                severity="warning")
    for containers in bad.getOverlappingContainers().values():
        for container in sorted(containers, key=lambda item: item.getId()):
            retained = yard.containers.get(container.getId()) is container
            add("existing_containers", f"Overlapping container {container.getId()}: "
                + ("retained" if retained else "excluded") + " by existing import rules.",
                {"container_id": container.getId()}, severity="warning", category="overlap")
    # Queue validation uses a separate collector and never places anything.
    validator = BadYardData(0, 0)
    seen = {}
    # Only the first valid inbound row for an ID can recover after a yard edit.
    yard_conflicts = set()
    origins_by_record = {}
    for index, row in enumerate(inputs.get("inbound_containers", ())):
        key = tuple(sorted(row.items()))
        if key not in origins_by_record:
            origins_by_record[key] = deque(sources("inbound_containers", row))
        origins = origins_by_record[key]
        origin = [origins.popleft()] if origins else []
        status, reason = "pending", None
        try:
            container = Container(**row)
        except (ValueError, TypeError, OverflowError, OSError) as error:
            weight = parse_optional_finite_float(row["weight"])
            status, reason = "invalid", str(error)
            branch["issues"].append(issue("inbound_containers", reason, sources=origin,
                                          field="move_time", severity="warning"))
        else:
            weight = container.getWeight()
            if row["weight"].strip() and weight is None:
                branch["issues"].append(issue("inbound_containers", "Invalid weight is treated as unknown by the stacking engine.",
                                              severity="warning", sources=origin, field="weight"))
            try:
                validator.validateInboundContainer(container, seen)
                container_id = container.getId()
                seen[container_id] = container
                if container_id in yard.containers:
                    yard_conflicts.add(index + 1)
                    validator.validateInboundContainer(container, yard.containers)
            except PlacementRejected as error:
                status, reason = "invalid", str(error)
                branch["issues"].append(issue("inbound_containers", reason, sources=origin, severity="warning"))
        branch["queue"].append(inbound_queue_row(
            row, index + 1, index + 1, weight=weight, status=status, reason=reason, sources=origin,
        ))
    branch["yard_conflicts"] = yard_conflicts
    if not yard.blocks_by_id:
        add("yard_blocks", "No valid blocks are available for this branch.")
    unserved_blocks = [block for block in yard.blocks_by_id.values() if not yard.canServeBlock(block)]
    severity = "error" if (yard.equipment_scope == "yard" and yard.hasEquipment()
                           and len(unserved_blocks) == len(yard.blocks_by_id)) else "warning"
    for block in unserved_blocks:
        message = f"Block {block.getCode()} has no RTG, and no loader or reach stacker is available."
        if not yard.hasEquipment():
            message += " Placements will have no equipment."
        elif yard.equipment_scope == "block":
            message = f"Block {block.getCode()} starts without assigned equipment. Use Relocate equipment to assign a machine."
        add("master_equipment", message,
            severity=severity)
    branch["summary"] = {"blocks": len(yard.blocks_by_id), "existing_containers": len(yard.containers)}
    if branch["inbound_available"]:
        branch["summary"].update(inbound_containers=len(branch["queue"]),
                                 valid_inbound=sum(row["status"] == "pending" for row in branch["queue"]))


def tier_gap_view(yard):
    anomalies = yard.bad_data.getAnomalousStacks()
    dummy_stacks = yard.bad_data.stacks_with_dummy_containers
    counts = {"anomalous_stacks": len(anomalies), "stacks_with_dummy_containers": len(dummy_stacks)}
    gaps = []
    for stack in set(anomalies).union(dummy_stacks):
        block_id, row, slot = stack.getCoords()
        contents = stack.getContainers()
        top = stack.occupiedHeight()
        gaps.append({
            "block": yard.getBlockByID(block_id).getCode(),
            "row": row + 1, "slot": slot + 1,
            "missing_tiers": [tier + 1 for tier in range(top) if contents[tier] is None],
            "dummy_tiers": [tier + 1 for tier in stack.getDummyTiers()],
        })
    gaps.sort(key=lambda item: (item["block"], item["row"], item["slot"]))
    return counts, gaps


def public_branch(branch):
    entry = {key: value for key, value in branch.items()
             if key not in ("yard", "inputs", "container_profile", "saved_block_settings", "yard_conflicts")}
    yard = branch["yard"]
    entry["yard_map"] = yard_view(yard) if yard is not None else None
    if entry["yard_map"] is not None:
        saved = branch.get("saved_block_settings", {})
        for block in entry["yard_map"]["blocks"]:
            settings = saved.get(block["id"])
            block["saved_border_access"] = block["border_access"]
            block["saved_stacking_start"] = block["stacking_start"]["override"]
            block["saved_block_priority_multiplier"] = block["block_priority_multiplier"]
            if settings is not None:
                block["saved_border_access"] = asdict(settings.border_access)
                override = settings.stacking_start
                block["saved_stacking_start"] = override.to_document() if override is not None else None
                block["saved_block_priority_multiplier"] = settings.block_priority_multiplier
    entry["ready"] = (yard is not None and branch["inbound_available"]
                      and not any(item["severity"] == "error" for item in branch["issues"]))
    entry["issue_counts"] = dict(Counter(item["severity"] for item in branch["issues"]))
    entry["tier_gaps"] = []
    if yard is not None:
        counts, entry["tier_gaps"] = tier_gap_view(yard)
        entry["summary"] = dict(branch["summary"], **counts)
    return entry


def public_preview(result):
    """Do not serialize mutable domain objects into the browser response."""
    preview = {key: value for key, value in result.items() if key != "branches"}
    preview["branches"] = [public_branch(branch) for branch in result["branches"]]
    preview["ready"] = (bool(preview["branches"])
                        and not any(item["severity"] == "error" for item in preview["issues"])
                        and all(branch["ready"] for branch in preview["branches"]))
    return preview
