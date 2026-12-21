import tempfile
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path

from config import (
    ConfigurationError,
    FeasibilitySettings,
    load_feasibility_settings,
)
from config.application.config_loader import parse_config


class FeasibilityConfigurationTests(unittest.TestCase):
    def load_text(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text(text, encoding="utf-8")
            return load_feasibility_settings(path)

    def test_weight_order_defaults_on_and_round_trips_independently_of_scoring(self):
        self.assertTrue(self.load_text("").reject_heavier_on_lighter)
        self.assertEqual(self.load_text("").max_support_weight_percent, 100)
        settings = parse_config({"feasibility": {"reject_heavier_on_lighter": False, "max_support_weight_percent": 110.5},
                                 "heuristic": {"enable_delta_container_mass": True}})
        restored = parse_config(settings.to_document())
        self.assertFalse(restored.feasibility.reject_heavier_on_lighter)
        self.assertTrue(restored.heuristic.enable_delta_container_mass)
        self.assertEqual(restored.feasibility.max_support_weight_percent, 110.5)
        for value in ("0", "-1", "inf", "nan", "true", '"90"'):
            with self.subTest(value=value), self.assertRaisesRegex(ConfigurationError, "max_support_weight_percent"):
                self.load_text(f'[feasibility]\nmax_support_weight_percent = {value}')
        with self.assertRaisesRegex(ConfigurationError, "reject_heavier_on_lighter"):
            self.load_text('[feasibility]\nreject_heavier_on_lighter = 1')

    def test_empty_file_uses_defaults(self):
        self.assertEqual(self.load_text(""), FeasibilitySettings())

    def test_explicit_options_are_loaded(self):
        settings = self.load_text(
            """
[feasibility]
stacking_safety = false
equipment_access = true
preserve_future_access = false
ignore_stacks_without_legal_next_tier = true
reach_stacker_20ft_side_access = false
"""
        )
        self.assertFalse(settings.stacking_safety)
        self.assertTrue(settings.equipment_access)
        self.assertFalse(settings.preserve_future_access)
        self.assertTrue(settings.ignore_stacks_without_legal_next_tier)
        self.assertFalse(settings.reach_stacker_20ft_side_access)

    def test_omitted_option_uses_default(self):
        settings = self.load_text(
            """
[feasibility]
equipment_access = false
"""
        )
        self.assertTrue(settings.stacking_safety)
        self.assertFalse(settings.equipment_access)
        self.assertTrue(settings.preserve_future_access)
        self.assertFalse(settings.ignore_stacks_without_legal_next_tier)
        self.assertFalse(settings.reach_stacker_20ft_side_access)

    def test_slot_adjacency_defaults_to_scoring_and_round_trips(self):
        defaults = parse_config({})
        self.assertEqual(defaults.feasibility.slot_adjacency_mode, "heuristic")
        self.assertEqual(defaults.heuristic.hl_slot_adjacency, 1.0)
        for mode in ("heuristic", "feasibility", "off"):
            settings = parse_config({"feasibility": {"slot_adjacency_mode": mode},
                                     "heuristic": {"hl_slot_adjacency": 0.5}})
            restored = parse_config(settings.to_document())
            self.assertEqual(restored.feasibility.slot_adjacency_mode, mode)
            self.assertEqual(restored.heuristic.hl_slot_adjacency, 0.5)
        for legacy, mode in ((True, "feasibility"), (False, "off")):
            document = parse_config({"feasibility": {"require_slot_adjacency": legacy}}).to_document()
            self.assertNotIn("require_slot_adjacency", document["feasibility"])
            self.assertEqual(document["feasibility"]["slot_adjacency_mode"], mode)
        for invalid in (0, -1, True, float("nan"), float("inf")):
            with self.assertRaisesRegex(ConfigurationError, "hl_slot_adjacency"):
                parse_config({"heuristic": {"hl_slot_adjacency": invalid}})
        with self.assertRaisesRegex(ConfigurationError, "slot_adjacency_mode"):
            parse_config({"feasibility": {"slot_adjacency_mode": "combined"}})
        with self.assertRaisesRegex(ConfigurationError, "require_slot_adjacency"):
            parse_config({"feasibility": {"slot_adjacency_mode": "off", "require_slot_adjacency": True}})
        with self.assertRaisesRegex(ConfigurationError, "require_slot_adjacency"):
            self.load_text('[feasibility]\nrequire_slot_adjacency = "false"')

    def test_reach_stacker_side_access_round_trips(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                settings = parse_config({"feasibility": {"reach_stacker_20ft_side_access": enabled}})
                document = settings.to_document()
                self.assertIs(document["feasibility"]["reach_stacker_20ft_side_access"], enabled)
                self.assertEqual(parse_config(document).to_document(), document)

    def test_reach_stacker_jump_defaults_and_config_overrides(self):
        self.assertEqual(self.load_text("").reach_stacker_jump_limits, (3, 5, -1))
        options = {
            "reach_stacker_jump_max_intervening_height": 2,
            "reach_stacker_jump_max_target_height": 4,
            "reach_stacker_jump_placement_offset": -2,
        }
        settings = parse_config({"feasibility": options})
        exported = settings.to_document()
        self.assertEqual(parse_config(exported).feasibility.reach_stacker_jump_limits, (2, 4, -2))
        self.assertEqual(parse_config({"feasibility": {"reach_stacker_jump_max_intervening_height": 0,
                                                      "reach_stacker_jump_placement_offset": 0}})
                         .feasibility.reach_stacker_jump_limits, (0, 5, 0))
        for name, invalid in (("reach_stacker_jump_max_target_height", -1),
                              ("reach_stacker_jump_max_intervening_height", -1),
                              ("reach_stacker_jump_placement_offset", 1)):
            for value in (invalid, 1.5, True, "2", None):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(ConfigurationError, name):
                    parse_config({"feasibility": {name: value}})

    def test_reach_stacker_linked_ranges_reject_invalid_combinations(self):
        for x, y, z in ((3, 3, -1), (4, 3, -1), (0, 0, 0), (0, 1, -1), (3, 5, -4)):
            with self.subTest(x=x, y=y, z=z), self.assertRaises(ConfigurationError):
                parse_config({"feasibility": {"reach_stacker_jump_max_intervening_height": x,
                                             "reach_stacker_jump_max_target_height": y,
                                             "reach_stacker_jump_placement_offset": z}})
        for x, y, z in ((0, 1, 0), (1, 2, -1), (3, 4, -3), (3, 5, 0)):
            with self.subTest(x=x, y=y, z=z):
                options = dict(reach_stacker_jump_max_intervening_height=x,
                               reach_stacker_jump_max_target_height=y, reach_stacker_jump_placement_offset=z)
                settings = parse_config({"feasibility": options})
                self.assertEqual(settings.feasibility.reach_stacker_jump_limits, (x, y, z))
                self.assertEqual(parse_config(settings.to_document()).feasibility.reach_stacker_jump_limits, (x, y, z))

    def test_legacy_reach_settings_migrate_into_linked_ranges(self):
        settings = self.load_text("[feasibility]\nreach_stacker_jump_max_target_height = 4\n"
                                  "reach_stacker_jump_max_height_difference = 1\n")
        self.assertEqual(settings.reach_stacker_jump_limits, (4, 5, -1))
        exported = parse_config({"feasibility": {"reach_stacker_jump_max_height_difference": 2}}).to_document()
        self.assertNotIn("reach_stacker_jump_max_height_difference", exported["feasibility"])
        self.assertEqual(parse_config(exported).feasibility.reach_stacker_jump_limits, (4, 5, -2))
        with self.assertRaisesRegex(ConfigurationError, "mix legacy"):
            parse_config({"feasibility": {"reach_stacker_jump_max_height_difference": 1,
                                         "reach_stacker_jump_placement_offset": -1}})

    def test_stacking_safety_maxima_defaults_and_round_trips(self):
        self.assertEqual(self.load_text("").stacking_safety_maxima, 2)
        for maxima in (1, 2, 3):
            with self.subTest(maxima=maxima):
                settings = self.load_text(f"[feasibility]\nstacking_safety_maxima = {maxima}\n")
                self.assertEqual(settings.stacking_safety_maxima, maxima)
                parsed = parse_config({"feasibility": {"stacking_safety_maxima": maxima}})
                document = parsed.to_document()
                self.assertEqual(document["feasibility"]["stacking_safety_maxima"], maxima)
                self.assertEqual(parse_config(document).to_document(), document)

    def test_stacking_safety_maxima_requires_a_positive_integer(self):
        for value in (0, -1, 2.5, 2.0, True, False, "2", None, []):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "stacking_safety_maxima"):
                    FeasibilitySettings(stacking_safety_maxima=value)
                with self.assertRaisesRegex(ConfigurationError, "stacking_safety_maxima"):
                    parse_config({"feasibility": {"stacking_safety_maxima": value}})

    def test_unknown_option_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_text(
                """
[feasibility]
loader_acess = false
"""
            )

    def test_equipment_access_mode_strength_is_validated_for_all_pairs(self):
        modes = ("off", "heuristic", "feasibility")
        for current_rank, current in enumerate(modes):
            for future_rank, future in enumerate(modes):
                with self.subTest(current=current, future=future):
                    options = dict(equipment_access_mode=current, preserve_future_access_mode=future)
                    if future_rank > current_rank:
                        with self.assertRaisesRegex(ValueError, "exceeds"):
                            FeasibilitySettings(**options)
                        with self.assertRaisesRegex(ConfigurationError, "exceeds"):
                            parse_config({"feasibility": options})
                    else:
                        parsed = parse_config({"feasibility": options})
                        self.assertEqual(parsed.feasibility.effective_equipment_access_mode, current)
                        self.assertEqual(parsed.feasibility.effective_future_access_mode, future)

    def test_legacy_loader_settings_round_trip_as_equipment_access(self):
        for options, current, future in (
            ({"loader_access": False, "preserve_future_loader_access": True}, "off", "off"),
            ({"loader_access": True, "preserve_future_loader_access": False}, "feasibility", "off"),
            ({"loader_access_mode": "heuristic"}, "heuristic", "heuristic"),
        ):
            with self.subTest(options=options):
                document = parse_config({"feasibility": options}).to_document()
                self.assertEqual(document["feasibility"]["equipment_access_mode"], current)
                self.assertEqual(document["feasibility"]["preserve_future_access_mode"], future)
                self.assertEqual(parse_config(document).to_document(), document)

    def test_legacy_and_current_names_for_the_same_option_conflict(self):
        with self.assertRaisesRegex(ConfigurationError, "Set either"):
            parse_config({"feasibility": {
                "loader_destination_access_mode": "off",
                "destination_access_mode": "heuristic",
            }})

    def test_invalid_or_conflicting_equipment_access_mode_settings_are_rejected(self):
        for key in ("equipment_access", "preserve_future_access"):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ConfigurationError, "Set either"):
                    parse_config({"feasibility": {key: True, key + "_mode": "feasibility"}})
                for value in (False, "invalid", 1, []):
                    with self.assertRaisesRegex(ConfigurationError, key + "_mode"):
                        parse_config({"feasibility": {key + "_mode": value}})

    def test_independent_legacy_modes_and_weights_round_trip(self):
        settings = parse_config({"feasibility": {
            "loader_destination_access_mode": "heuristic",
            "preserve_occupied_loader_access_mode": "off",
            "preserve_future_loader_access_mode": "feasibility",
            "ignore_full_stacks_for_loader_access": True,
        }, "heuristic": {
            "loader_inaccessible_destination_multiplier": 0.5,
            "loader_occupied_access_loss_weight": 0.75,
            "loader_future_access_loss_weight": 0.25,
        }})
        self.assertEqual(settings.feasibility.equipment_access_modes, ("heuristic", "off", "feasibility"))
        self.assertTrue(settings.feasibility.ignore_stacks_without_legal_next_tier)
        self.assertEqual(settings.heuristic.unreachable_destination_multiplier, 0.5)
        self.assertEqual(settings.heuristic.occupied_access_loss_weight, 0.75)
        self.assertEqual(settings.heuristic.future_access_loss_weight, 0.25)
        document = settings.to_document()
        self.assertNotIn("equipment_access_mode", document["feasibility"])
        self.assertEqual(parse_config(document).to_document(), document)

    def test_stacking_safety_mode_round_trips_and_accepts_legacy_booleans(self):
        for options, mode in (
            ({"stacking_safety": True}, "feasibility"),
            ({"stacking_safety": False}, "off"),
            ({"stacking_safety_mode": "heuristic"}, "heuristic"),
        ):
            with self.subTest(options=options):
                settings = parse_config({"feasibility": options})
                self.assertEqual(settings.feasibility.effective_stacking_safety_mode, mode)
                document = settings.to_document()
                self.assertEqual(document["feasibility"]["stacking_safety_mode"], mode)
                self.assertEqual(parse_config(document).to_document(), document)
        with self.assertRaisesRegex(ConfigurationError, "stacking_safety_mode"):
            parse_config({"feasibility": {"stacking_safety_mode": "invalid"}})
        with self.assertRaisesRegex(ConfigurationError, "Set either"):
            parse_config({"feasibility": {"stacking_safety": True, "stacking_safety_mode": "off"}})

    def test_non_boolean_options_are_rejected(self):
        for option in (
            "stacking_safety", "equipment_access", "preserve_future_access",
            "ignore_stacks_without_legal_next_tier", "reach_stacker_20ft_side_access",
        ):
            for value in ('"false"', "0", "1", "[]"):
                with self.subTest(option=option, value=value):
                    with self.assertRaises(ConfigurationError):
                        self.load_text(
                            f"[feasibility]\n{option} = {value}\n"
                        )

    def test_invalid_section_type_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_text("feasibility = false\n")

    def test_invalid_toml_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_text("[feasibility\n")

    def test_missing_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.toml"
            with self.assertRaises(ConfigurationError):
                load_feasibility_settings(path)

    def test_other_application_sections_are_permitted(self):
        settings = self.load_text(
            """
[application]
name = "Yard Management"

[feasibility]
equipment_access = false
"""
        )
        self.assertFalse(settings.equipment_access)

    def test_direct_settings_require_booleans(self):
        for option in (
            "stacking_safety", "equipment_access", "preserve_future_access",
            "ignore_stacks_without_legal_next_tier",
        ):
            with self.subTest(option=option):
                with self.assertRaises(TypeError):
                    FeasibilitySettings(**{option: "false"})

    def test_settings_are_immutable(self):
        settings = FeasibilitySettings()
        with self.assertRaises(FrozenInstanceError):
            settings.equipment_access = False


if __name__ == "__main__":
    unittest.main()
