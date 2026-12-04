import inspect
import tempfile
import unittest
from pathlib import Path

from config import (
    ConfigurationError,
    CSVMappingProfile,
    DEFAULT_CSV_MAPPING_FILE,
    load_csv_mapping,
)
from config.csv_import.mapping_settings import SCHEMAS
from entities import Block, Container, Parameter, Yard
from filewriter import ContainerFileWriter
from repository import CSVLoader
from repository import (
    ContainerRepository,
    InputError,
    EquipmentMoveRepository,
    Repository,
    RemovedSlotsRepository,
    YardPlanningRepository,
)


class CSVMappingLoaderTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "csv_mapping.toml"

    def load_text(self, text):
        self.path.write_text(text, encoding="utf-8")
        return load_csv_mapping(self.path)

    def test_default_file_contains_all_application_profiles(self):
        profiles = load_csv_mapping(DEFAULT_CSV_MAPPING_FILE)
        self.assertEqual(set(profiles), {
            "terminal_branches", "yard_blocks", "removed_slots", "parameters", "yard_planning",
            "existing_containers", "inbound_containers",
            "master_equipment", "equipment_history", "block_settings",
        })
        with self.assertRaises(TypeError):
            profiles["removed_slots"].columns["block_id"] = "Changed"

    def test_partial_mapping_keeps_unmapped_fields_available(self):
        profiles = self.load_text(
            '[csv.master_equipment.columns]\nequipment_code = "Code"\n'
        )
        csv_path = self.path.with_suffix(".csv")
        csv_path.write_text("Code,EQUIPMENT_TYPE\nrtg01,rtg\n", encoding="utf-8")
        self.assertEqual(
            Repository(CSVLoader(csv_path), profiles["master_equipment"]).read_records(),
            [{"equipment_code": "RTG01", "equipment_type": "RTG", "branch_id": ""}],
        )

    def test_invalid_definitions_are_rejected(self):
        cases = [
            "",
            "[csv]",
            '[csv.removed_slots.columns]\nBOCK_ID = "Block"\n',
            '[csv.removed_slots.columns]\nblock_id = ""\n',
            '[csv.removed_slots.columns]\nblock_id = 1\n',
            '[csv.unknown.columns]\nA = "a"\n',
            '[csv.removed_slots]\nunknown = 1\n',
            '[csv.removed_slots.columns\n',
            '[csv.removed_slots.columns]\nblock_id = "Block"\n[other]\nx = 1\n',
        ]
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaises(ConfigurationError):
                    self.load_text(text)

    def test_conflicts_include_identity_and_normalized_header_names(self):
        cases = [
            '[csv.removed_slots.columns]\nblock_id = "ROW_NO"\n',
            '[csv.removed_slots.columns]\nblock_id = "Location"\nrow_no = " location "\n',
        ]
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaisesRegex(ConfigurationError, "both map"):
                    self.load_text(text)

    def test_missing_mapping_file_is_reported(self):
        with self.assertRaisesRegex(ConfigurationError, "Cannot load"):
            load_csv_mapping(self.path)

    def test_invalid_branch_semantics_are_rejected(self):
        for text in (
            '[csv.existing_containers]\nbranch_kind = "unknown"\n',
            '[csv.existing_containers]\nbranch_kind = []\n',
            '[csv.yard_blocks]\nbranch_kind = "code"\n',
            '[csv.existing_containers]\nbranch_kind = "code"\n'
            'filter_columns = { branch_id = "BRANCH" }\n',
        ):
            with self.subTest(text=text), self.assertRaises(ConfigurationError):
                self.load_text(text)

    def test_entity_schemas_match_constructor_keyword_arguments(self):
        for entity, name in (
            (Block, "yard_blocks"),
            (Parameter, "parameters"),
            (Container, "existing_containers"),
            (Container, "inbound_containers"),
        ):
            with self.subTest(profile=name):
                parameters = inspect.signature(entity).parameters
                required = {
                    name for name, parameter in parameters.items()
                    if parameter.default is inspect.Parameter.empty
                    and parameter.kind not in (
                        inspect.Parameter.VAR_POSITIONAL,
                        inspect.Parameter.VAR_KEYWORD,
                    )
                }
                fields = set(SCHEMAS[name].fields)
                self.assertLessEqual(fields, set(parameters))
                self.assertLessEqual(required, fields)


class CSVReaderMappingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "input.csv"

    def read_text(self, reader_type, text, profile_name=None, columns=None,
                  method="read_records"):
        self.path.write_text(text, encoding="utf-8")
        profile = None
        if profile_name is not None:
            mapping = dict(load_csv_mapping(DEFAULT_CSV_MAPPING_FILE)[profile_name].columns)
            mapping.update(columns or {})
            profile = CSVMappingProfile(
                profile_name, SCHEMAS[profile_name], mapping,
            )
        return getattr(reader_type(CSVLoader(self.path), profile), method)()

    def test_legacy_call_preserves_values_and_unnamed_column(self):
        self.assertEqual(
            self.read_text(Repository, "ID,,VALUE\n0001,,abc\n"),
            [{"ID": "1", "": "", "VALUE": "ABC"}],
        )

    def test_renamed_reordered_headers_ignore_case_spaces_and_bom(self):
        self.assertEqual(
            self.read_text(
                RemovedSlotsRepository,
                "\ufeff bay ,row NUMBER,Yard BLOCK\n4,2,000A\n",
                "removed_slots",
                {"block_id": "Yard Block", "row_no": "Row Number",
                 "slot_no": "Bay"},
                "read_tuples",
            ),
            [("A", 1, 3)],
        )

    def test_configured_source_wins_over_unrelated_canonical_column(self):
        self.assertEqual(
            self.read_text(
                Repository,
                "EQUIPMENT_CODE,Equipment Code,Type\nWRONG,rtg01,rtg\n",
                "master_equipment",
                {"equipment_code": "Equipment Code", "equipment_type": "Type"},
            ),
            [{"equipment_code": "RTG01", "equipment_type": "RTG", "branch_id": ""}],
        )

    def test_missing_optional_headers_still_construct_a_container(self):
        rows = self.read_text(
            ContainerRepository,
            "CONTNO,PRINCIPAL,DMG_FLAG,FULLMT,CONT_GRADE,POL,POD,"
            "VESSEL,VOYAGE,WEIGHT,MOVE_TIME\n"
            "c001,ONE,AV,F,PG,JKT,SGR,MKL,V1,1000,\n",
            "inbound_containers",
        )
        container = Container(**rows[0])
        self.assertEqual(container.getId(), "C001")
        self.assertEqual(container.getContSize(), "")
        self.assertEqual(container.getWeight(), 1000)
        self.assertEqual(container.getCoordsStr(), ["", "", "", "", ""])
        self.assertEqual(container.operation_type, "")

    def test_present_empty_cell_is_allowed_for_a_required_column(self):
        self.assertEqual(
            self.read_text(
                Repository, "Code,EQUIPMENT_TYPE\n,RTG\n",
                "master_equipment", {"equipment_code": "Code"},
            ),
            [{"equipment_code": "", "equipment_type": "RTG", "branch_id": ""}],
        )

    def test_parameter_operation_type_columns_are_optional_and_mapped(self):
        headers = (
            "PARAM_ID,PARAM_NAME,PRINCIPAL,PRINCIPAL_SCORE,CONT_CONDITION,"
            "CONT_CONDITION_SCORE,CONT_FILL,CONT_FILL_SCORE,CONT_SIZE,"
            "CONT_SIZE_SCORE,CONT_GRADE,CONT_GRADE_SCORE,POL,POD,ROUTE_SCORE,"
            "VESSEL,VOYAGE,VESSEL_VOYAGE_SCORE,WEIGHT_START,WEIGHT_END,"
            "WEIGHT_RANGE_SCORE"
        )
        row = ",".join(["P1", "Operation"] + [""] * 19)
        for extra_headers, extra_values, expected_type, expected_score in (
            ("", "", "", 0),
            (",OPERATION_TYPE,OPERATION_TYPE_SCORE", ",d,5", "D", 5),
            (",OPERATION_TYPE,OPERATION_TYPE_SCORE", ",,", "", 0),
            (",OPERATION_TYPE", ",d", "D", 0),
            (",OPERATION_TYPE_SCORE", ",5", "", 5),
        ):
            with self.subTest(headers=extra_headers, values=extra_values):
                record = self.read_text(
                    Repository,
                    headers + extra_headers + "\n" + row + extra_values + "\n",
                    "parameters",
                )[0]
                self.assertEqual(record["operation_type"], expected_type)
                self.assertEqual(
                    record["operation_type_score"],
                    str(expected_score) if expected_score else "",
                )
                parameter = Parameter(**record)
                self.assertEqual(parameter.getOpType(), expected_type)
                self.assertEqual(parameter.getOpTypeScore(), expected_score)

    def container_record(self):
        return self.read_text(
            ContainerRepository,
            "CONTNO,PRINCIPAL,DMG_FLAG,FULLMT,CONT_GRADE,POL,POD,"
            "VESSEL,VOYAGE,WEIGHT,MOVE_TIME,CONTSIZE,BRANCH,BLOK,ROW,SLOT,TIER,"
            "OPERATION_TYPE,POT,VESSEL_OPERATOR\n"
            "C1,ONE,AV,F,PG,JKT,SGR,MKL,V1,1000,,20,BR,A,2,4,3,D,PTL,OPR\n",
            "existing_containers",
        )[0]

    def test_csv_coordinate_numbers_and_internal_indices_remain_distinct(self):
        record = self.container_record()
        self.assertEqual(
            (record["row_no"], record["slot_no"], record["tier_no"]),
            ("2", "4", "3"),
        )
        container = Container(**record)
        self.assertEqual(container.getCoordsInt(), ("BR", "A", 1, 3, 2))
        container.setCoordsStr(
            branch_id="BR", block_code="A", row_no="3", slot_no="5", tier_no="2",
        )
        self.assertEqual(container.getCoordsInt(), ("BR", "A", 2, 4, 1))
        container.setCoordsInt(("BR", "A", 0, 1, 0))
        self.assertEqual(container.getCoordsStr(), ["BR", "A", "1", "2", "1"])

    def test_canonical_entity_fields_export_under_existing_csv_headers(self):
        yard = Yard(
            yard_blocks_input=[dict(
                block_id="1", branch_id="BR", block_code="A",
                row_count="3", slot_count="6", max_tier="3",
                pos_x="0", pos_y="0",
            )],
            containers_input=[self.container_record()],
        )
        writer = ContainerFileWriter(self.path)
        rows = writer.buildRows(yard)
        self.assertEqual(writer.FIELDNAMES, (
            "CONTNO", "BRANCH", "BLOK", "BLOK_ID", "SLOT", "ROW", "TIER",
            "PRINCIPAL", "DMG_FLAG", "FULLMT", "OPERATION_TYPE",
            "CONTSIZE", "CONT_GRADE", "POL", "POT", "POD",
            "VESSEL_OPERATOR", "VESSEL", "VOYAGE", "WEIGHT", "MOVE_TIME",
        ))
        self.assertEqual(set(rows[0]), set(writer.FIELDNAMES))
        self.assertEqual(
            {name: rows[0][name] for name in (
                "CONTNO", "BLOK", "BLOK_ID", "ROW", "SLOT", "TIER",
                "OPERATION_TYPE", "POT", "VESSEL_OPERATOR",
            )},
            {
                "CONTNO": "C1", "BLOK": "A", "BLOK_ID": "1",
                "ROW": "2", "SLOT": "4", "TIER": "3",
                "OPERATION_TYPE": "D", "POT": "PTL", "VESSEL_OPERATOR": "OPR",
            },
        )

    def test_missing_required_column_names_internal_and_source_fields(self):
        with self.assertRaisesRegex(InputError, "block_id.*Yard Block"):
            self.read_text(
                RemovedSlotsRepository, "ROW_NO,SLOT_NO\n1,1\n",
                "removed_slots", {"block_id": "Yard Block"}, "read_tuples",
            )

    def test_ambiguous_headers_are_rejected(self):
        with self.assertRaisesRegex(InputError, "ambiguous"):
            self.read_text(Repository, "BLOCK_ID, block_id \n1,2\n")

    def test_empty_file_and_malformed_rows_are_rejected(self):
        for text in ("", "a,b\n1\n", "a,b\n1,2,3\n"):
            with self.subTest(text=text):
                with self.assertRaises(InputError):
                    self.read_text(Repository, text)

    def test_invalid_coordinate_has_line_context(self):
        with self.assertRaisesRegex(InputError, "line 2.*row_no"):
            self.read_text(
                RemovedSlotsRepository,
                "BLOCK_ID,ROW_NO,SLOT_NO\nA,invalid,1\n",
                "removed_slots", method="read_tuples",
            )

    def test_yard_planning_mapping_and_grouping(self):
        self.assertEqual(
            self.read_text(
                YardPlanningRepository,
                "rule,block,slot,row\n001,000A,4,2\n001,000A,5,2\n",
                "yard_planning",
                {"parameter_id": "rule", "block_id": "block",
                 "slot_no": "slot", "row_no": "row"},
                "read_grouped",
            ),
            {"1": [("A", 1, 3), ("A", 1, 4)]},
        )

    def test_equipment_latest_timestamp_and_first_record_on_a_tie(self):
        text = (
            "equipment,terminal,block,row,slot,time\n"
            "rtg01,001,a,1,2,2/8/2026 14:27\n"
            "rtg01,001,a,4,5,2/8/2026 14:26\n"
            "rtg01,001,a,3,4,2/8/2026 14:27\n"
        )
        columns = {
            "equipment_code": "equipment", "branch_id": "terminal", "block_code": "block",
            "row_no": "row", "slot_no": "slot", "move_time": "time",
        }
        self.assertEqual(
            self.read_text(EquipmentMoveRepository, text,
                           "equipment_history", columns, "read_locations"),
            {"rtg01": ("001", "a", 0, 1)},
        )
        self.assertEqual(
            self.read_text(
                EquipmentMoveRepository,
                text + "rtg01,001,a,2,3,2/8/2026 14:28\n",
                "equipment_history", columns, "read_locations",
            ),
            {"rtg01": ("001", "a", 1, 2)},
        )

    def test_yard_equipment_block_codes_match_normalized_yard_blocks(self):
        for block_code in ("Repair", "rEpAiR", "000Repair"):
            with self.subTest(block_code=block_code):
                text = (
                    "ALAT,BRANCH,BLOK,ROW,SLOT,MOVE_DATE\n"
                    f"SL.Dummy.SD179,SD179,{block_code},1,1,\n"
                )
                self.assertEqual(
                    self.read_text(EquipmentMoveRepository, text, "equipment_history",
                                   method="read_yard_locations"),
                    {"SL.DUMMY.SD179": ("SD179", "REPAIR", 0, 0)},
                )
                # Raw movement readers retain the original source spellings.
                self.assertEqual(
                    self.read_text(EquipmentMoveRepository, text, "equipment_history",
                                   method="read_locations"),
                    {"SL.Dummy.SD179": ("SD179", block_code, 0, 0)},
                )

    def test_incompatible_profile_is_rejected(self):
        with self.assertRaisesRegex(InputError, "does not define"):
            self.read_text(
                RemovedSlotsRepository,
                "EQUIPMENT_CODE,EQUIPMENT_TYPE\nRTG01,RTG\n",
                "master_equipment", method="read_tuples",
            )

    def test_default_profiles_load_sample_inputs_into_yard(self):
        data = Path(__file__).resolve().parents[1] / "test_data"
        profiles = load_csv_mapping(DEFAULT_CSV_MAPPING_FILE)
        yard = Yard(
            yard_blocks_input=Repository(
                CSVLoader(data / "yard_block.csv"), profiles["yard_blocks"],
            ).read_records(),
            removed_slots_input=RemovedSlotsRepository(
                CSVLoader(data / "removed_slots.csv"), profiles["removed_slots"],
            ).read_tuples(),
            parameters_input=Repository(
                CSVLoader(data / "parameters2.csv"), profiles["parameters"],
            ).read_records(),
            yard_planning_input=YardPlanningRepository(
                CSVLoader(data / "yard_planning.csv"), profiles["yard_planning"],
            ).read_grouped(),
            containers_input=ContainerRepository(
                CSVLoader(data / "containers.csv"), profiles["existing_containers"],
            ).read_records(),
            equipment_input=Repository(
                CSVLoader(data / "master_equipment.csv"), profiles["master_equipment"],
            ).read_records(),
            equipment_locations_input=EquipmentMoveRepository(
                CSVLoader(data / "equipment_history.csv"), profiles["equipment_history"],
            ).read_locations(),
        )
        self.assertTrue(yard.blocks_by_id)
        self.assertTrue(yard.parameters)
        self.assertTrue(yard.containers)
        self.assertTrue(ContainerRepository(
            CSVLoader(data / "inbound.csv"), profiles["inbound_containers"],
        ).read_records())

    def test_application_startup_loads_profiles_and_builds_yard(self):
        import main
        from config import DEFAULT_CONFIG_FILE, load_config, load_input_config
        from unittest.mock import patch
        from tests import test_input_filters as filter_tests
        fixture = filter_tests.InputFilterTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with patch.object(main, "YardPresenter"), patch.object(main, "BadDataPresenter"), patch.object(
            main.ContainerFileWriter, "writeCSV",
        ), patch("builtins.print"):
            yard = main.run_yard(load_input_config(fixture.path), load_config(DEFAULT_CONFIG_FILE))
        self.assertTrue(yard.blocks_by_id)
        self.assertTrue(yard.containers)


if __name__ == "__main__":
    unittest.main()
