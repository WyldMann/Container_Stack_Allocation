"""Block settings affect placements and survive simulator data exports."""

from io import BytesIO
import base64
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from config.application.config_loader import parse_config
from config.application.heuristic_settings import BlockStackingStart, DistancePattern, StackingStartPreference
from entities.feasibility.equipment_access import BlockBorderAccessPolicy
from repository.block_settings import (
    BlockSettings, access_policies, block_settings_csv, policies_csv, read_block_settings, read_policies,
    update_block_settings_csv,
)
from stacking_ui.configuration import PROJECT_ROOT, dump_toml
from stacking_ui.scenario import prepare_scenario, public_preview
from stacking_ui.session import SimulationSession
from stacking_ui.simulation import SimulationError
from tests import test_stacking_scenario


class BlockSettingsTests(unittest.TestCase):
    def test_active_csv_does_not_restore_removed_start_preferences(self):
        old = BlockSettings(BlockBorderAccessPolicy(), StackingStartPreference(
            "row", 2, enabled=True, distance_pattern={"enabled": True, "intervals": [{"length": 2, "rate": 0}]},
        ))
        other = BlockSettings(BlockBorderAccessPolicy(left=False), block_priority_multiplier=3)
        source = block_settings_csv({"10": old, "11": other})
        desired = BlockSettings(BlockBorderAccessPolicy(above=False), "inherit", 2)
        updated = update_block_settings_csv(source, "10", desired, {
            field.lower(): field for field in source.splitlines()[0].split(",")
        })
        self.assertEqual(read_block_settings(updated), {"10": desired, "11": other})

    def test_saved_active_input_survives_reset_without_saving_other_blocks(self):
        for source in ("upload", "bundle", "folder"):
            for custom_mapping in (False, True):
                with self.subTest(source=source, custom_mapping=custom_mapping):
                    fixture = self.fixture()
                    fixture.rows["yard_blocks"].append(fixture.rows["yard_blocks"][0] | {
                        "block_id": "11", "block_code": "B",
                    })
                    fixture.rows["block_settings"] = [dict(
                        block_id="11", above="TRUE", below="TRUE", left="TRUE", right="TRUE",
                        block_priority_multiplier="3",
                    )]
                    fixture.write_files()
                    draft = fixture.payload | {"file_source": source}
                    if source == "folder":
                        # Keep fixture data in memory; exercise folder precedence for the saved input below.
                        draft["file_source"] = "bundle"
                    if custom_mapping:
                        mapping = tomllib.loads(draft["mapping_toml"])
                        mapping["csv"]["block_settings"]["columns"]["block_id"] = "Custom ID"
                        mapping["csv"]["block_settings"]["columns"]["block_priority_multiplier"] = "Priority"
                        draft["mapping_toml"] = dump_toml(mapping)
                        upload = draft["files"]["block_settings"]
                        upload["content"] = upload["content"].replace("BLOCK_ID", "Custom ID").replace(
                            "BLOCK_PRIORITY_MULTIPLIER", "Priority")
                    session = SimulationSession()
                    response = session.request({"op": "preview", "draft": draft})
                    identity = {"id": response["simulation"]["id"], "branch": "JKT74"}
                    for block_id, multiplier in (("10", 2), ("11", 5)):
                        session.request({"op": "update_block_priority_multiplier", **identity,
                                         "block_id": block_id, "block_priority_multiplier": multiplier})
                    persisted = {"name": "block_settings.csv", "text": block_settings_csv({})}
                    def write(settings):
                        persisted["text"] = block_settings_csv(settings)
                        return dict(persisted)
                    with patch.object(session, "read_block_settings_csv", side_effect=lambda: dict(persisted)), \
                            patch.object(session, "write_block_settings", side_effect=write):
                        request = {"op": "save_block_settings", **identity, "block_id": "10",
                                   "input_csv": draft["files"]["block_settings"]["content"],
                                   "mapping_toml": draft["mapping_toml"]}
                        saved = session.request(request)
                        self.assertEqual(set(read_block_settings(persisted["text"])), {"10"})
                        # A repeated save (including a browser-storage retry) still returns the active input.
                        self.assertEqual(session.request(request)["input_csv"], saved["input_csv"])
                    draft["files"]["block_settings"]["content"] = saved["input_csv"]
                    draft["files"]["block_settings"]["saved"] = True
                    if source == "folder":
                        from stacking_ui.configuration import configuration, draft_files
                        folder_draft = draft | {"file_source": "folder"}
                        _, _, profiles, document = configuration(folder_draft)
                        active_files = draft_files(folder_draft, profiles, document)
                        self.assertEqual(active_files["block_settings"]["content"], saved["input_csv"])
                    reset = session.request({"op": "preview", "draft": draft})
                    blocks = reset["preview"]["branches"][0]["yard_map"]["blocks"]
                    self.assertEqual({block["id"]: block["block_priority_multiplier"] for block in blocks},
                                     {"10": 2, "11": 3})

    def fixture(self):
        fixture = test_stacking_scenario.ScenarioTests()
        fixture.setUp()
        fixture.rows["master_equipment"] = []
        fixture.rows["equipment_history"] = []
        fixture.rows["existing_containers"] = []
        fixture.write_files()
        return fixture

    def test_csv_round_trip_and_strict_values(self):
        policies = {"10": BlockBorderAccessPolicy(above=False, left=False)}
        self.assertEqual(read_policies(policies_csv(policies)), policies)
        row = dict(block_id="10", above="FALSE", below="TRUE", left="TRUE", right="TRUE")
        for records in ([row, row], [row | {"above": "maybe"}], [row | {"block_id": ""}]):
            with self.subTest(records=records), self.assertRaises(ValueError):
                access_policies(records)
        with self.assertRaisesRegex(ValueError, "STACKING_START_ENABLED must be TRUE or FALSE"):
            access_policies([row | {"stacking_start_enabled": "maybe"}])

    def test_csv_import_reaches_map_and_loader_checks(self):
        fixture = self.fixture()
        fixture.rows["block_settings"] = [dict(block_id="10", **dict.fromkeys(("above", "below", "left", "right"), "FALSE"))]
        fixture.write_files()
        scenario = prepare_scenario(fixture.payload)
        branch, = scenario["branches"]
        block, = public_preview(scenario)["branches"][0]["yard_map"]["blocks"]
        self.assertEqual(block["id"], "10")
        self.assertEqual(block["border_access"], dict.fromkeys(("above", "below", "left", "right"), False))
        self.assertEqual(branch["yard"].findCoordsCandidates(SimpleNamespace(getContSize=lambda: "20"))[2], [])

    def test_priority_multiplier_rejects_invalid_csv_values(self):
        csv = "BLOCK_ID,ABOVE,BELOW,LEFT,RIGHT,BLOCK_PRIORITY_MULTIPLIER\n10,TRUE,TRUE,TRUE,TRUE,"
        for value in ("-0.5", "NaN", "inf", "TRUE"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "Block 10: Block priority multiplier"):
                read_block_settings(csv + value)
        self.assertEqual(read_block_settings(csv)["10"].block_priority_multiplier, 1)
        self.assertEqual(read_block_settings(csv + "0")["10"].block_priority_multiplier, 0)

    def test_priority_multiplier_changes_ranking_and_survives_save(self):
        fixture = self.fixture()
        fixture.rows["yard_blocks"].append(fixture.rows["yard_blocks"][0] | {"block_id": "11", "block_code": "B"})
        fixture.write_files()
        session = SimulationSession()
        response = session.request({"op": "preview", "draft": fixture.payload})
        blocks = response["preview"]["branches"][0]["yard_map"]["blocks"]
        self.assertEqual([block["block_priority_multiplier"] for block in blocks], [1, 1])
        identity = {"id": response["simulation"]["id"], "branch": "JKT74"}
        suggest = {"op": "suggest", **identity}
        baseline = session.request(suggest)
        baseline_scores = {candidate["block"]: candidate["score"] for candidate in baseline["calculation"]["candidates"]}

        edit = {"op": "update_block_priority_multiplier", **identity, "block_id": "11"}
        for multiplier, winner in ((0.5, "A"), (2.0, "B")):
            with self.subTest(multiplier=multiplier):
                self.assertEqual(session.request(edit | {"block_priority_multiplier": multiplier}), multiplier)
                result = session.request(suggest)
                self.assertNotEqual(result["suggestion_id"], baseline["suggestion_id"])
                calculation = result["calculation"]
                self.assertIn("block_priority_multiplier", calculation["enabled_multipliers"])
                self.assertEqual(next(candidate["block"] for candidate in calculation["candidates"] if candidate["selected"]), winner)
                for candidate in calculation["candidates"]:
                    factor = multiplier if candidate["block"] == "B" else 1
                    self.assertEqual(candidate["block_priority_multiplier"], factor)
                    self.assertAlmostEqual(candidate["score"], baseline_scores[candidate["block"]] * factor)

        with TemporaryDirectory(dir=PROJECT_ROOT) as directory:
            path = Path(directory) / "block_settings.csv"
            with patch.object(session, "block_settings_path", return_value=path):
                save = {"op": "save_block_settings", **identity, "block_id": "11"}
                saved = session.request(save)
                self.assertEqual(read_block_settings(saved["text"])["11"].block_priority_multiplier, 2)
                upload = fixture.payload["files"]["block_settings"]
                upload["content"] = saved["text"]
                reloaded = public_preview(prepare_scenario(fixture.payload))["branches"][0]["yard_map"]["blocks"]
                self.assertEqual([block["block_priority_multiplier"] for block in reloaded], [1, 2])

                session.request(edit | {"block_priority_multiplier": 1})
                reset = session.request(save)["text"]
                self.assertIn("BLOCK_PRIORITY_MULTIPLIER", reset.splitlines()[0])
                self.assertEqual(read_block_settings(reset)["11"].block_priority_multiplier, 1)
                session.request({"op": "step", **identity, "position": 1})
                with self.assertRaisesRegex(SimulationError, "locked"):
                    session.request(edit | {"block_priority_multiplier": 2})

    def test_combined_save_reload_and_inherit_override(self):
        fixture = self.fixture()
        fixture.rows["yard_blocks"].append(fixture.rows["yard_blocks"][0] | {"block_id": "11", "block_code": "B"})
        fixture.write_files()
        draft = fixture.payload
        config = tomllib.loads(draft["config_toml"])
        config["stacking_start_by_block"] = {"JKT74": {"10": {"axis": "slot", "position": 2}}}
        draft["config_toml"] = dump_toml(config)
        session = SimulationSession()
        response = session.request({"op": "preview", "draft": draft})
        identity = {"id": response["simulation"]["id"], "branch": "JKT74"}
        session.request({"op": "update_block_access", **identity, "policies": [
            dict(block_id="10", above=False, below=True, left=True, right=True),
        ]})
        desired = {"axis": "row", "position": 2, "half_distance": 1.5, "enabled": True, "distance_pattern": {
            "enabled": True, "intervals": [{"length": 2, "rate": 0}, {"length": 1, "rate": -0.5}],
        }}
        slot = {"axis": "slot", "position": 2, "half_distance": None, "enabled": False}
        edit = {"op": "update_block_stacking_start", **identity, "block_id": "10"}
        session.request(edit | {"preference": desired})
        session.request(edit | {"block_id": "11", "preference": {"axis": "off"}})
        other = BlockSettings(BlockBorderAccessPolicy(right=False), StackingStartPreference("slot", 3))

        with TemporaryDirectory(dir=PROJECT_ROOT) as directory:
            path = Path(directory) / "block_settings.csv"
            with patch.object(session, "block_settings_path", return_value=path):
                session.request({"op": "restore_block_settings", "text": block_settings_csv({"999": other})})
                save = {"op": "save_block_settings", **identity, "block_id": "10"}
                saved = session.request(save)
                self.assertEqual(read_block_settings(saved["text"]), {
                    "10": BlockSettings(BlockBorderAccessPolicy(above=False),
                                        BlockStackingStart(StackingStartPreference(**desired), StackingStartPreference(**slot))),
                    "999": other,
                })
                records = draft["files"]["block_settings"]
                records["content"] = saved["text"]
                branch = public_preview(prepare_scenario(draft))["branches"][0]
                blocks = {block["id"]: block for block in branch["yard_map"]["blocks"]}
                self.assertEqual(blocks["10"]["stacking_start"]["override"], {"row": desired, "slot": slot})
                self.assertFalse(blocks["10"]["border_access"]["above"])
                self.assertIsNone(blocks["11"]["stacking_start"]["override"])

                disabled = desired | {"enabled": False}
                session.request(edit | {"preference": disabled})
                records["content"] = session.request(save)["text"]
                block = public_preview(prepare_scenario(draft))["branches"][0]["yard_map"]["blocks"][0]
                self.assertEqual(block["stacking_start"]["override"], {"row": disabled, "slot": slot})
                self.assertEqual(block["stacking_start"]["effective"], {"row": None, "slot": None})

                session.request(edit | {"preference": None})
                saved = session.request(save)
                self.assertEqual(read_block_settings(saved["text"])["10"].stacking_start, "inherit")
                records["content"] = saved["text"]
                branch = public_preview(prepare_scenario(draft))["branches"][0]
                blocks = {block["id"]: block for block in branch["yard_map"]["blocks"]}
                self.assertIsNone(blocks["10"]["stacking_start"]["override"])
                self.assertFalse(blocks["10"]["border_access"]["above"])

    def test_distance_pattern_repeats_from_original_decay_and_round_trips_toml(self):
        intervals = [{"length": 2, "rate": 0}, {"length": 3, "rate": 0.5}, {"length": 1, "rate": -0.5}]
        pattern = DistancePattern(True, intervals)
        expected = [0, 0, 2, 2.5, 3, 5.5, 6, 6, 8, 8.5, 9, 11.5]
        self.assertEqual([pattern.effective_distance(distance) for distance in range(len(expected))], expected)
        held = DistancePattern(True, [{"length": 3, "rate": 0}])
        self.assertEqual([held.effective_distance(distance) for distance in range(10)], [0, 0, 0, 3, 3, 3, 6, 6, 6, 9])
        reflected = DistancePattern(True, [{"length": 2, "rate": 0}, {"length": 2, "rate": -1}])
        self.assertEqual([reflected.effective_distance(distance) for distance in range(8)], [0, 0, 4, 3, 4, 4, 8, 7])
        document = {"stacking_start_by_block": {"JKT74": {"10": {"row": {
            "position": 2, "enabled": True, "distance_pattern": pattern.to_document(),
        }}}}}
        settings = parse_config(document)
        round_trip = parse_config(tomllib.loads(dump_toml(settings.to_document())))
        self.assertEqual(round_trip.stacking_start_by_block, settings.stacking_start_by_block)
        for interval in ({"length": 0, "rate": 1}, {"length": 1.5, "rate": 1}, {"length": 1, "rate": float("inf")}):
            with self.subTest(interval=interval), self.assertRaises(ValueError):
                DistancePattern(True, [interval])

    def test_legacy_missing_optional_upload_defaults_to_open(self):
        fixture = self.fixture()
        del fixture.payload["files"]["block_settings"]
        inputs = tomllib.loads(fixture.payload["input_toml"])
        del inputs["input"]["sources"]["block_settings"]
        del inputs["csv"]["files"]["block_settings"]
        fixture.payload["input_toml"] = dump_toml(inputs)
        mapping = tomllib.loads(fixture.payload["mapping_toml"])
        del mapping["csv"]["block_settings"]
        fixture.payload["mapping_toml"] = dump_toml(mapping)
        branch, = public_preview(prepare_scenario(fixture.payload))["branches"]
        self.assertTrue(all(branch["yard_map"]["blocks"][0]["border_access"].values()))

    def test_legacy_dataset_keys_load_saved_draft_and_custom_mapping(self):
        fixture = self.fixture()
        fixture.rows["block_settings"] = [dict(block_id="10", above="false", below="true", left="true", right="true",
                                               stacking_start_axis="row", stacking_start_position="2",
                                               stacking_start_enabled="true")]
        fixture.write_files()
        draft = fixture.payload
        uploaded = draft["files"].pop("block_settings")
        draft["files"]["block_accessibility"] = {
            "name": "block_accessibility.csv", "content": uploaded["content"].replace("ABOVE", "NORTH"),
        }
        draft["input_toml"] = draft["input_toml"].replace("block_settings", "block_accessibility")
        mapping = tomllib.loads(draft["mapping_toml"])
        profile = mapping["csv"].pop("block_settings")
        profile["columns"]["above"] = "NORTH"
        mapping["csv"]["block_accessibility"] = profile
        draft["mapping_toml"] = dump_toml(mapping)

        preview = public_preview(prepare_scenario(draft))
        block, = preview["branches"][0]["yard_map"]["blocks"]
        self.assertFalse(block["border_access"]["above"])
        self.assertEqual(block["stacking_start"]["effective"]["row"]["position"], 2)
        self.assertIn("block_settings", preview["datasets"])

    def test_live_changes_affect_first_step_and_lock_after_start(self):
        fixture = self.fixture()
        session = SimulationSession()
        response = session.request({"op": "preview", "draft": fixture.payload})
        request = dict(op="update_block_access", id=response["simulation"]["id"], branch="JKT74",
                       policies=[dict(block_id="10", **dict.fromkeys(("above", "below", "left", "right"), False))])
        session.request(request)
        step = session.request(dict(op="step", id=request["id"], branch="JKT74", position=1))
        self.assertEqual(step["row"]["status"], "unplaced")
        with self.assertRaisesRegex(SimulationError, "locked"):
            session.request(request)

    def test_unknown_blocks_and_stale_preview_are_rejected(self):
        session = SimulationSession()
        response = session.request({"op": "preview", "draft": self.fixture().payload})
        request = dict(op="update_block_access", id=response["simulation"]["id"], branch="JKT74",
                       policies=[dict(block_id="other", **dict.fromkeys(("above", "below", "left", "right"), True))])
        with self.assertRaisesRegex(SimulationError, "unknown block"):
            session.request(request)
        with self.assertRaisesRegex(SimulationError, "fresh preview"):
            session.request(request | {"id": "old"})

    def test_saved_csv_keeps_other_blocks_and_is_in_bundled_download(self):
        session = SimulationSession()
        response = session.request({"op": "preview", "draft": self.fixture().payload})
        session.request(dict(op="update_block_access", id=response["simulation"]["id"], branch="JKT74",
                             policies=[dict(block_id="10", above=False, below=True, left=False, right=True)]))
        with TemporaryDirectory(dir=PROJECT_ROOT) as directory:
            path = Path(directory) / "block_settings.csv"
            other = BlockBorderAccessPolicy(right=False)
            original = policies_csv({"999": other})
            path.write_text(original, encoding="utf-8", newline="")
            with patch.object(session, "block_settings_path", return_value=path):
                self.assertEqual(session.request({"op": "block_settings_csv"}),
                                 {"name": "block_settings.csv", "text": original})
                saved = session.request({"op": "save_block_access", "id": response["simulation"]["id"],
                                         "branch": "JKT74", "block_id": "10"})
                self.assertEqual(read_policies(saved["text"])["999"], other)
                self.assertFalse(read_policies(saved["text"])["10"].above)
                self.assertEqual(session.request({"op": "block_settings_csv"}), saved)
                with patch("stacking_ui.session.load_input_config", return_value={"csv_files": {"block_settings": path}}):
                    archive = session.request({"op": "bundled_csvs"})
                with ZipFile(BytesIO(base64.b64decode(archive["base64"]))) as bundle:
                    self.assertEqual(bundle.read(path.relative_to(PROJECT_ROOT).as_posix()).decode(), saved["text"])
                restored = SimulationSession()
                with patch.object(restored, "block_settings_path", return_value=path):
                    restored.request({"op": "restore_block_access", "text": saved["text"]})
                    self.assertEqual(read_policies(path.read_text()), read_policies(saved["text"]))

    def test_each_save_only_persists_its_block_and_preserves_other_dirty_baselines(self):
        fixture = self.fixture()
        fixture.rows["yard_blocks"].append(fixture.rows["yard_blocks"][0] | {"block_id": "11", "block_code": "B"})
        fixture.write_files()
        session = SimulationSession()
        response = session.request({"op": "preview", "draft": fixture.payload})
        identity = {"id": response["simulation"]["id"], "branch": "JKT74"}
        session.request({"op": "update_block_access", **identity, "policies": [
            dict(block_id="10", above=False, below=True, left=True, right=True),
            dict(block_id="11", above=True, below=True, left=False, right=True),
        ]})
        with TemporaryDirectory(dir=PROJECT_ROOT) as directory:
            path = Path(directory) / "block_settings.csv"
            path.write_text(policies_csv({}), encoding="utf-8", newline="")
            with patch.object(session, "block_settings_path", return_value=path):
                saved = session.request({"op": "save_block_access", **identity, "block_id": "10"})
            policies = read_policies(saved["text"])
            self.assertEqual(set(policies), {"10"})
            self.assertFalse(policies["10"].above)
            repaired = session.request({"op": "repair_tier_gaps", **identity})
            blocks = {block["id"]: block for block in repaired["yard_map"]["blocks"]}
            self.assertEqual(blocks["10"]["border_access"], blocks["10"]["saved_border_access"])
            self.assertFalse(blocks["11"]["border_access"]["left"])
            self.assertTrue(blocks["11"]["saved_border_access"]["left"])

    def test_round_trip_on_empty_csv_does_not_add_a_default_row(self):
        session = SimulationSession()
        response = session.request({"op": "preview", "draft": self.fixture().payload})
        identity = {"id": response["simulation"]["id"], "branch": "JKT74"}
        row = dict(block_id="10", above=False, below=True, left=True, right=True)
        session.request({"op": "update_block_access", **identity, "policies": [row]})
        session.request({"op": "update_block_access", **identity, "policies": [row | {"above": True}]})
        with TemporaryDirectory(dir=PROJECT_ROOT) as directory:
            path = Path(directory) / "block_settings.csv"
            path.write_text(policies_csv({}), encoding="utf-8", newline="")
            original = path.read_bytes()
            with patch.object(session, "block_settings_path", return_value=path), patch.object(session, "write_block_settings") as write:
                saved = session.request({"op": "save_block_access", **identity, "block_id": "10"})
                write.assert_not_called()
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(read_policies(saved["text"]), {})

    def test_save_requires_current_preview_and_one_known_block(self):
        session = SimulationSession()
        response = session.request({"op": "preview", "draft": self.fixture().payload})
        request = {"op": "save_block_access", "id": response["simulation"]["id"], "branch": "JKT74", "block_id": "10"}
        for overrides in ({"id": "stale"}, {"branch": "unknown"}, {"block_id": "unknown"}, {"block_id": None}):
            with self.subTest(overrides=overrides), self.assertRaises(SimulationError):
                session.request(request | overrides)


if __name__ == "__main__":
    unittest.main()
