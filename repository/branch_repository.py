"""Resolve source branch codes to the IDs used by yard coordinates."""

from config import ConfigurationError
from utils import strGeneralize
from .repository import Repository
from .loader import InputError


class BranchRepository(Repository):
    def read_records(self):
        # Preserve the display name; ordinary yard records normalize text to uppercase.
        return [{key: value if key == "branch_name" else value.strip() for key, value in row.items()}
                for _, row in self._iter_rows()]


class BranchDirectory:
    def __init__(self, records):
        if not records:
            raise InputError("terminal_branches: no branches match the configured filters.")
        self.records = []
        self.by_code = {}
        self.by_id = {}
        for row in records:
            if any(not value.strip() for value in row.values()):
                raise InputError("terminal_branches: branch IDs, code and name must be non-empty.")
            code = row["branch_code"].strip().upper()
            branch_id = strGeneralize(row["branch_id"].strip())
            if code in self.by_code or branch_id in self.by_id:
                raise InputError(
                    "terminal_branches: ambiguous branch code or ID; select a unique branch_code."
                )
            normalized = row | {"branch_id": branch_id}
            self.records.append(normalized)
            self.by_code[code] = normalized
            self.by_id[branch_id] = normalized

    @property
    def codes_by_id(self):
        return {key: row["branch_code"] for key, row in self.by_id.items()}

    def cy_name(self):
        if len(self.records) != 1:
            raise ConfigurationError(
                "Shifting reports require exactly one branch; set input.filters.branch_code."
            )
        return self.records[0]["branch_name"]

    def normalize_containers(self, records, *, scoped=False):
        result = []
        for row in records:
            code = row["branch_id"].strip().upper()
            # Inbound records may have no coordinates until assigned to the yard.
            if not code:
                result.append(row)
                continue
            branch = self.by_code.get(code)
            if branch is None:
                if scoped:
                    continue
                raise InputError(f"Container {row['container_id']}: unknown BRANCH code {code!r}.")
            result.append(row | {"branch_id": branch["branch_id"]})
        return result

    def normalize_equipment_locations(self, locations, *, scoped=False):
        result = {}
        for equipment, coordinates in locations.items():
            code = coordinates[0].strip().upper()
            branch = self.by_code.get(code)
            if branch is None:
                if scoped:
                    continue
                raise InputError(f"Equipment {equipment}: unknown BRANCH code {code!r}.")
            result[equipment] = (branch["branch_id"], *coordinates[1:])
        return result

    def normalize_master_equipment(self, records, *, branch_kind, scoped=False):
        branches = self.by_code if branch_kind == "code" else self.by_id
        result = []
        for row in records:
            identity = row["branch_id"].strip().upper()
            if not identity:
                result.append(row)
                continue
            if branch_kind == "id":
                identity = strGeneralize(identity)
            branch = branches.get(identity)
            if branch is None:
                if scoped:
                    continue
                raise InputError(f"Equipment {row['equipment_code']}: unknown BRANCH {identity!r}.")
            result.append(row | {"branch_id": branch["branch_id"]})
        return result
