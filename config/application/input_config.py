"""Read source selection and locations without opening any data sources."""

import os
from pathlib import Path

from .config_loader import ConfigurationError, _read_document, _read_section
from .input_filters import FILTER_NAMES, active_filters, input_filters, read_filter_columns
from .shifting_period import parse_shifting_period
from .shifting_input import shifting_settings, sql_shifting_settings
from ..csv_import.mapping_settings import (
    LEGACY_BLOCK_SETTINGS_DATASET, OPTIONAL_DATASETS, REQUIRED_DATASETS, SCHEMAS,
    normalize_block_settings_key,
)


DATASETS = REQUIRED_DATASETS


def _string(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError(f"{name} must be a non-empty string.")
    return value


def _dataset_names(definitions, name, required=DATASETS, *, optional=()):
    if not isinstance(definitions, dict):
        raise ConfigurationError(f"{name} must be a table.")
    missing = set(required) - set(definitions)
    unknown = set(definitions) - set(SCHEMAS) - set(optional)
    if missing or unknown:
        raise ConfigurationError(
            f"Invalid {name}: missing datasets {sorted(missing)}; "
            f"unknown datasets {sorted(unknown)}."
        )


def load_input_config(path: str | Path, *, datasets=REQUIRED_DATASETS) -> dict:
    """Validate source settings for the datasets used by an entrypoint."""
    config_path = Path(path).resolve()
    return parse_input_config(_read_document(config_path), base_dir=config_path.parent,
                              datasets=datasets)


def parse_input_config(document: dict, *, base_dir: str | Path, datasets=REQUIRED_DATASETS) -> dict:
    """Validate an interface draft without first writing a configuration file."""
    if not isinstance(document, dict):
        raise ConfigurationError("Input configuration must be a table.")
    datasets = tuple("block_settings" if name == LEGACY_BLOCK_SETTINGS_DATASET else name for name in datasets)
    if not datasets or set(datasets) - set(SCHEMAS):
        raise ConfigurationError("Select at least one known input dataset.")
    datasets = tuple(dict.fromkeys(("terminal_branches", *datasets)))
    base_dir = Path(base_dir).resolve()
    unknown = set(document) - {"input", "csv", "sql", "output", "shifting_period", "shifting"}
    if unknown:
        raise ConfigurationError(f"Unknown input configuration sections: {sorted(unknown)}")
    section = _read_section(document, "input", {"sources", "filters"})
    filters = input_filters(_read_section(section, "filters", FILTER_NAMES))
    sources = normalize_block_settings_key(section.get("sources"))
    if isinstance(sources, dict):
        datasets = tuple(dict.fromkeys((*datasets, *(name for name in OPTIONAL_DATASETS if name in sources))))
    _dataset_names(sources, "input.sources", required=datasets, optional=("shifting_summary",))
    shifting_source = sources.get("shifting_summary", "xlsx")
    if shifting_source not in ("xlsx", "csv", "sql"):
        raise ConfigurationError("input.sources.shifting_summary must be 'xlsx', 'csv' or 'sql'.")
    shifting, activities = shifting_settings(
        document, activities_required=shifting_source in ("csv", "sql"),
    )
    sources = {name: source for name, source in sources.items() if name in datasets}
    for name, source in sources.items():
        if source not in ("csv", "sql"):
            raise ConfigurationError(
                f"input.sources.{name} must be 'csv' or 'sql'."
            )
    csv_names = {name for name, source in sources.items() if source == "csv"}
    sql_names = {name for name, source in sources.items() if source == "sql"}

    def resolve(value, name):
        return (base_dir / _string(value, name)).resolve()

    output = _read_section(document, "output", {"containers_file"})
    settings = {
        "sources": dict(sources),
        "shifting_source": shifting_source,
        "shifting_granularity": shifting.get("period_granularity", "daily"),
        "shifting_activities": activities,
        "filters": filters,
        "mapping_files": {},
        "output_file": resolve(output.get("containers_file", "../output/result.csv"),
                               "output.containers_file"),
    }

    period_settings = parse_shifting_period(document) if shifting_source == "xlsx" else None
    if period_settings is not None:
        settings["shifting_period"] = period_settings
    csv = _read_section(document, "csv", {
        "files", "mapping_file", "shifting_block_mapping_file",
        "shifting_workbook_file", "shifting_workbook_sheet", "shifting_blacklist_file",
    })
    if shifting_source == "csv" and "shifting_blacklist_file" in csv:
        settings["shifting_blacklist_file"] = resolve(
            csv["shifting_blacklist_file"], "csv.shifting_blacklist_file",
        )
    workbook_file = csv.get("shifting_workbook_file")
    if shifting_source == "xlsx" and workbook_file is not None:
        settings["shifting_workbook_file"] = resolve(workbook_file, "csv.shifting_workbook_file")
        settings["shifting_workbook_sheet"] = _string(
            csv.get("shifting_workbook_sheet", "Per Alat Weekly"), "csv.shifting_workbook_sheet"
        ).strip()
    mapping_file = shifting.get("block_mapping_file", "shifting_block_mapping.toml")
    if shifting_source == "xlsx":
        mapping_file = csv.get("shifting_block_mapping_file", mapping_file)
    settings["shifting_block_mapping_file"] = resolve(mapping_file, "shifting.block_mapping_file")

    # Require locations only for datasets using the corresponding source.
    if csv_names:
        settings["mapping_files"]["csv"] = resolve(
            csv.get("mapping_file", "csv_mapping.toml"), "csv.mapping_file"
        )
    csv_file_names = csv_names | ({"shifting_summary"} if shifting_source == "csv" else set())
    if csv_file_names:
        files = normalize_block_settings_key(csv.get("files"))
        _dataset_names(files, "csv.files", required=csv_file_names, optional=("shifting_summary",))
        settings["csv_files"] = {
            name: resolve(value, f"csv.files.{name}")
            for name, value in files.items()
            if name in csv_file_names
        }
        block_settings_file = settings["csv_files"].get("block_settings")
        if (block_settings_file is not None and block_settings_file.name == "block_accessibility.csv"
                and not block_settings_file.exists()):
            renamed = block_settings_file.with_name("block_settings.csv")
            if renamed.is_file():
                settings["csv_files"]["block_settings"] = renamed

    if not sql_names and shifting_source != "sql":
        return settings

    sql = _read_section(document, "sql", {
        "host_env", "port", "dbname_env", "user_env",
        "password_env", "connect_timeout",
        "sslmode", "schema", "consistent_snapshot", "mapping_file",
    })
    connection = {}
    for name in ("host", "dbname", "user"):
        setting = f"{name}_env"
        env_name = _string(sql.get(setting), f"sql.{setting}")
        connection[name] = _string(
            os.environ.get(env_name),
            f"Environment variable {env_name!r} for sql.{setting}",
        )
    for name, default, maximum in (("port", 5432, 65535), ("connect_timeout", 10, None)):
        value = sql.get(name, default)
        if type(value) is not int or value <= 0 or (maximum and value > maximum):
            raise ConfigurationError(f"sql.{name} must be a positive integer"
                                     + (f" no greater than {maximum}." if maximum else "."))
        connection[name] = value
    sslmode = sql.get("sslmode", "prefer")
    if sslmode not in ("disable", "allow", "prefer", "require", "verify-ca", "verify-full"):
        raise ConfigurationError("Invalid sql.sslmode.")
    connection["sslmode"] = sslmode
    password_env = sql.get("password_env")
    if password_env is not None:
        _string(password_env, "sql.password_env")
    snapshot = sql.get("consistent_snapshot", True)
    if type(snapshot) is not bool:
        raise ConfigurationError("sql.consistent_snapshot must be true or false.")
    schema = _string(sql.get("schema", "public"), "sql.schema")
    mapping_path = resolve(
        sql.get("mapping_file", "sql_mapping.toml"), "sql.mapping_file"
    )
    mapping_document = _read_document(mapping_path)
    if set(mapping_document) - {"sql"}:
        raise ConfigurationError(
            "Only the 'sql' section is allowed in SQL mappings."
        )
    datasets = normalize_block_settings_key(_read_section(
        mapping_document, "sql", set(SCHEMAS) | {"shifting_summary", LEGACY_BLOCK_SETTINGS_DATASET},
    ))
    _dataset_names(datasets, "sql", required=sql_names, optional=("shifting_summary",))
    if shifting_source == "sql":
        settings["sql_shifting"] = sql_shifting_settings(datasets.get("shifting_summary"))
    validated = {}
    for name, definition in datasets.items():
        if name not in sql_names:
            continue
        label = f"sql.{name}"
        if not isinstance(definition, dict) or set(definition) - {
            "schema", "relation", "filters", "filter_columns", "order_by", "columns", "branch_kind",
        }:
            raise ConfigurationError(f"Invalid {label} settings.")
        filters = active_filters(definition.get("filters", {}), f"{label}.filters")
        read_filter_columns(definition.get("filter_columns", {}), f"{label}.filter_columns")
        order = definition.get("order_by", [])
        if not isinstance(order, list):
            raise ConfigurationError(f"{label}.order_by must be a list of column names.")
        for column in order:
            _string(column, f"{label}.order_by column")
        validated[name] = {
            "schema": _string(definition.get("schema", schema), f"{label}.schema"),
            "relation": _string(definition.get("relation"), f"{label}.relation"),
            "filters": filters,
            "order_by": order,
        }
    settings["mapping_files"]["sql"] = mapping_path
    settings.update(connection=connection, password_env=password_env,
                    consistent_snapshot=snapshot, sql_datasets=validated)
    return settings
