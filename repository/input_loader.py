"""Load all configured datasets before interactive yard processing begins."""

from functools import partial

from config import ConfigurationError
from config.application.input_filters import active_filters, mapped_filters
from config.csv_import.mapping_loader import load_mapping
from utils import strGeneralize

from .csvloader import CSVLoader, BRANCH_WHITESPACE
from .branch_repository import BranchDirectory, BranchRepository
from .sqlloader import SQLLoader
from .operations_input import load_operations
from .sql_connection import input_connection
from .repository import (
    Repository, ContainerRepository, RemovedSlotsRepository,
    YardPlanningRepository, EquipmentMoveRepository,
)


def _read_datasets(make_loader, profiles, *, datasets=None, on_row_error=None, equipment_branch_id=None):
    readers = {
        "terminal_branches": (BranchRepository, "read_records"),
        "yard_blocks": (Repository, "read_records"),
        "block_settings": (Repository, "read_records"),
        "yard_planning": (YardPlanningRepository, "read_grouped"),
        "removed_slots": (RemovedSlotsRepository, "read_tuples"),
        "parameters": (Repository, "read_records"),
        "existing_containers": (ContainerRepository, "read_records"),
        "inbound_containers": (ContainerRepository, "read_records"),
        "master_equipment": (Repository, "read_records"),
        "equipment_history": (EquipmentMoveRepository, "read_yard_locations"),
    }
    if datasets is not None:
        unknown = set(datasets) - set(readers)
        if unknown:
            raise ConfigurationError(f"Unknown input datasets: {sorted(unknown)}")
        readers = {name: reader for name, reader in readers.items() if name in datasets}
    missing = set(readers) - set(profiles)
    if missing:
        raise ConfigurationError(f"Missing mapping profiles: {sorted(missing)}")
    result = {}
    for name, (repository, method) in readers.items():
        reader = repository(
            make_loader(name), profiles[name],
            on_row_error=partial(on_row_error, name) if on_row_error is not None else None,
        )
        if name == "equipment_history":
            result[name] = reader.read_yard_locations(branch_id=equipment_branch_id)
        else:
            result[name] = getattr(reader, method)()
    return result


def _sql_loader(connection, name, definition, *, membership_filters=()):
    """Membership entries are (source column, values, 'branch_code' or 'id')."""
    from psycopg import sql

    query = sql.SQL("SELECT * FROM {}").format(
        sql.Identifier(definition["schema"], definition["relation"])
    )
    filters = active_filters(definition["filters"])
    clauses = [sql.SQL("{} = %s").format(sql.Identifier(column)) for column in filters]
    parameters = list(filters.values())
    for column, values, normalization in membership_filters:
        if normalization == "branch_code":
            expression = sql.SQL("UPPER(BTRIM({}::text, %s))").format(sql.Identifier(column))
            parameters.append(BRANCH_WHITESPACE)
            values = [code.strip().upper() for code in values]
        elif normalization == "id":
            # Match Repository's strGeneralize, including all-zero and empty IDs.
            expression = sql.SQL(
                "UPPER(REGEXP_REPLACE(COALESCE({}::text, ''), '^0+(?!$)', ''))"
            ).format(sql.Identifier(column))
            values = [strGeneralize(str(value)) for value in values]
        else:
            raise ValueError(f"Unknown membership normalization: {normalization!r}.")
        clauses.append(sql.SQL("{} = ANY(%s)").format(expression))
        parameters.append(list(values))
    if clauses:
        query += sql.SQL(" WHERE ") + sql.SQL(" AND ").join(clauses)
    if definition["order_by"]:
        query += sql.SQL(" ORDER BY ") + sql.SQL(", ").join(
            sql.Identifier(column) for column in definition["order_by"]
        )
    return SQLLoader(connection, query, parameters=tuple(parameters), source=name)


def load_yard_inputs(settings, *, include_shifting=True, connection=None, on_row_error=None):
    """Load selected sources, optionally reporting and skipping invalid row values."""
    if isinstance(settings.get("filters", {}).get("branch_code"), list):
        raise ConfigurationError(
            "load_yard_inputs requires one branch; iterate branch_input_settings(settings) first."
        )
    sources = settings["sources"]
    profiles_by_source = {
        source: load_mapping(path, source=source)
        for source, path in settings["mapping_files"].items()
    }
    profiles = {}
    for name, source in sources.items():
        if name not in profiles_by_source[source]:
            raise ConfigurationError(
                f"Missing {source.upper()} mapping profile: {name!r}."
            )
        profiles[name] = profiles_by_source[source][name]

    def read_inputs(connection=None):
        directory = None
        selected_block_ids = None
        branch_code = settings.get("filters", {}).get("branch_code")
        branch_code = branch_code.strip().upper() if branch_code else None
        scope_ids = {}

        def make_loader(name):
            profile = profiles[name]
            filters = mapped_filters(scope_ids, profile.filter_columns)
            branch_column = profile.filter_columns.get("branch_code") if branch_code else None
            branch_codes = (branch_code,) if branch_column else ()
            if name == "terminal_branches" and branch_code:
                branch_column = branch_column or profile.columns.get("branch_code", "branch_code")
                branch_codes = (branch_code,)
            elif (directory is not None and branch_code
                    and name in ("existing_containers", "equipment_history")
                    and profiles[name].branch_kind == "code"):
                # Scope movement history before selecting the latest row by
                # equipment code: different branches can reuse that code.
                branch_column = profiles[name].columns.get("branch_id", "branch_id")
                branch_codes = tuple(directory.by_code)
            if sources[name] == "csv":
                return CSVLoader(
                    settings["csv_files"][name],
                    filters=filters,
                    branch_codes=branch_codes,
                    branch_column=branch_column,
                )
            definition = settings["sql_datasets"][name]
            sql_filters = dict(definition["filters"])
            for column, value in filters.items():
                if column in sql_filters and sql_filters[column] != value:
                    raise ConfigurationError(f"Conflicting filter values for sql.{name}.{column}.")
                sql_filters[column] = value
            definition = {**definition, "filters": sql_filters}
            membership_filters = []
            if branch_column is not None:
                membership_filters.append((branch_column, branch_codes, "branch_code"))
            if name == "removed_slots" and selected_block_ids is not None:
                membership_filters.append((
                    profiles[name].columns.get("block_id", "block_id"), selected_block_ids, "id",
                ))
            return _sql_loader(connection, name, definition,
                               membership_filters=membership_filters)

        reference = _read_datasets(make_loader, profiles, datasets=("terminal_branches",))
        if branch_code:
            reference["terminal_branches"] = [row for row in reference["terminal_branches"]
                                               if row["branch_code"].strip().upper() == branch_code]
        directory = BranchDirectory(reference["terminal_branches"])
        if branch_code:
            # Only this resolved identity, never user-supplied numeric IDs, scopes
            # datasets whose exports contain TERMINAL_ID / BRANCH_ID.
            for field in ("terminal_id", "branch_id"):
                # Keep the source spelling for text-valued source filters.
                value = reference["terminal_branches"][0][field]
                try:
                    scope_ids[field] = int(value)
                except ValueError:
                    scope_ids[field] = value
        inputs = reference | {"terminal_branches": directory.records}
        if branch_code and sources.get("removed_slots") == "sql":
            if "yard_blocks" in sources:
                inputs.update(_read_datasets(make_loader, profiles, datasets=("yard_blocks",)))
            # None disables scoping; an empty selection must still restrict SQL.
            selected_block_ids = tuple(sorted({row["block_id"] for row in inputs.get("yard_blocks", [])}))
        history_profile = profiles.get("equipment_history")
        equipment_branch_id = None
        if branch_code and history_profile is not None and history_profile.branch_kind == "id":
            equipment_branch_id = directory.records[0]["branch_id"]
        inputs.update(_read_datasets(
            make_loader, profiles, datasets=tuple(name for name in sources if name not in inputs),
            on_row_error=on_row_error, equipment_branch_id=equipment_branch_id,
        ))
        for name in ("existing_containers", "inbound_containers"):
            if name in inputs and profiles[name].branch_kind == "code":
                inputs[name] = directory.normalize_containers(inputs[name], scoped=bool(branch_code))
        if branch_code and "inbound_containers" in inputs and profiles["inbound_containers"].branch_kind == "id":
            branch_id = directory.records[0]["branch_id"]
            inputs["inbound_containers"] = [
                row for row in inputs["inbound_containers"]
                if strGeneralize(row["branch_id"].strip()) in ("", branch_id)
            ]
        if "master_equipment" in inputs:
            inputs["master_equipment"] = directory.normalize_master_equipment(
                inputs["master_equipment"], branch_kind=profiles["master_equipment"].branch_kind,
                scoped=bool(branch_code),
            )
        if "equipment_history" in inputs:
            locations = inputs["equipment_history"]
            if profiles["equipment_history"].branch_kind == "code":
                inputs["equipment_history"] = directory.normalize_equipment_locations(
                    locations, scoped=bool(branch_code),
                )
            else:
                inputs["equipment_history"] = {
                    equipment: (strGeneralize(branch_id.strip()), *position)
                    for equipment, (branch_id, *position) in locations.items()
                }
        if branch_code:
            _scope_to_yard_blocks(inputs)
        if include_shifting and (settings.get("shifting_source") in ("csv", "sql")
                                 or settings.get("shifting_workbook_file") is not None):
            inputs["shifting_summary"] = load_operations(
                settings, directory,
                inputs["yard_blocks"],
                connection=connection,
            )
        return inputs

    if connection is not None:
        return read_inputs(connection)
    with input_connection(settings, include_shifting=include_shifting) as opened:
        return read_inputs(opened)


def _scope_to_yard_blocks(inputs):
    """Scope files without terminal/branch columns through their yard blocks."""
    blocks = inputs.get("yard_blocks", [])
    block_ids = {row["block_id"] for row in blocks}
    if "block_settings" in inputs:
        inputs["block_settings"] = [row for row in inputs["block_settings"] if row["block_id"] in block_ids]
    coordinates = {(row["branch_id"], row["block_code"]) for row in blocks}
    if "existing_containers" in inputs:
        inputs["existing_containers"] = [
            row for row in inputs["existing_containers"]
            if (row["branch_id"], row["block_code"]) in coordinates
        ]
    if "removed_slots" in inputs:
        inputs["removed_slots"] = [row for row in inputs["removed_slots"] if row[0] in block_ids]
    if "yard_planning" in inputs:
        inputs["yard_planning"] = {
            parameter: [location for location in locations if location[0] in block_ids]
            for parameter, locations in inputs["yard_planning"].items()
        }
    if "equipment_history" in inputs:
        inputs["equipment_history"] = {
            code: location for code, location in inputs["equipment_history"].items()
            if location[:2] in coordinates
        }
