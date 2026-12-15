import math
import tempfile
import tomllib
import unittest
from dataclasses import fields, FrozenInstanceError
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from config import (
    ApplicationSettings, ConfigurationError, DEFAULT_CONFIG_FILE, FeasibilitySettings,
    HeuristicSettings, load_config, load_feasibility_settings,
    load_heuristic_settings,
)
from entities.block import Block
from entities.heuristic_model import HeuristicModel
from entities.yard import Yard
from config.application.config_loader import parse_config


FACTOR_SWITCHES = (
    'enable_delta_container_mass', 'enable_equipment_distance', 'enable_size_cluster',
    'enable_size_cluster_reward', 'enable_size_cluster_penalty', 'enable_block_stacking_start',
    'enable_size_cluster_penalty_cutoff', 'enable_size_cluster_reward_cutoff',
    'enable_size_cluster_reward_row', 'enable_size_cluster_reward_slot',
    'enable_size_cluster_penalty_row', 'enable_size_cluster_penalty_slot',
    'enable_size_cluster_reward_row_cutoff', 'enable_size_cluster_reward_slot_cutoff',
    'enable_size_cluster_penalty_row_cutoff', 'enable_size_cluster_penalty_slot_cutoff',
)


class HeuristicConfigTests(unittest.TestCase):
    def load_text(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.toml'
            path.write_text(text, encoding='utf-8')
            return load_config(path)

    def test_missing_sections_preserve_defaults(self):
        self.assertEqual(self.load_text(''), ApplicationSettings())

    def test_both_sections_are_loaded_with_partial_defaults(self):
        result = self.load_text(
            '[feasibility]\nequipment_access = false\n'
            '[heuristic]\nw_delta_container_mass = 20\nsize_cluster_radius = 0\n'
        )
        self.assertEqual(result.feasibility, FeasibilitySettings(equipment_access=False))
        self.assertEqual(result.heuristic.w_delta_container_mass, 20)
        self.assertEqual(result.heuristic.size_cluster_radius, 0)
        self.assertEqual(result.heuristic.hl_delta_container_mass, 5000)
        self.assertEqual(result.heuristic.size_cluster_20ft_multiplier, 0.0)
        self.assertEqual(result.heuristic.size_cluster_40ft_multiplier, 1.0)

    def test_project_file_configures_independent_clustering_terms(self):
        document = tomllib.loads(DEFAULT_CONFIG_FILE.read_text(encoding='utf-8'))['heuristic']
        settings = load_config(DEFAULT_CONFIG_FILE).heuristic
        for term in ('reward', 'penalty'):
            self.assertNotIn(f'size_cluster_{term}_radius', document)
            self.assertNotIn(f'enable_size_cluster_{term}_cutoff', document)
            self.assertNotIn(f'enable_size_cluster_{term}', document)
            for axis in ('row', 'slot'):
                for suffix in ('', '_cutoff'):
                    name = f'enable_size_cluster_{term}_{axis}{suffix}'
                    self.assertEqual(document[name], term == 'reward')
                    self.assertEqual(getattr(settings, name), document[name])
                base = f'size_cluster_{term}_{axis}'
                for key in (f'{base}_distance', f'hl_{base}_distance', f'{base}_bias', f'{base}_prior'):
                    self.assertIn(key, document)
                    self.assertEqual(getattr(settings, key), document[key])
            for key in (f'hl_size_cluster_{term}_distance', f'size_cluster_{term}_bias', f'size_cluster_{term}_prior'):
                self.assertNotIn(key, document)
        self.assertNotIn('size_cluster_radius', document)
        self.assertNotIn('hl_size_cluster_distance', document)
        self.assertNotIn('size_cluster_prior', document)
        self.assertNotIn('size_cluster_bias', document)
        self.assertNotIn('enable_size_cluster', document)
        model = HeuristicModel(settings)
        self.assertTrue(model.enable_size_cluster_reward)
        self.assertFalse(model.enable_size_cluster_penalty)
        for size, multiplier in ((20, 0.0), (40, 1.0)):
            name = f'size_cluster_{size}ft_multiplier'
            self.assertEqual(document[name], multiplier)
            self.assertEqual(getattr(settings, name), multiplier)

    def test_unknown_options_and_wrong_section_type_are_rejected(self):
        for text in ('[heuristic]\nunknown = 1\n', 'heuristic = false\n'):
            with self.subTest(text=text):
                with self.assertRaises(ConfigurationError):
                    self.load_text(text)

    def test_scan_order_accepts_both_modes_and_rejects_other_values(self):
        self.assertEqual(self.load_text('').heuristic.scan_order, 'slot_wise')
        for mode in ('row_wise', 'slot_wise'):
            with self.subTest(mode=mode):
                settings = self.load_text(f'[heuristic]\nscan_order = "{mode}"\n')
                self.assertEqual(settings.to_document()['heuristic']['scan_order'], mode)
        for value in ('"diagonal"', 'true', '1', '[]'):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ConfigurationError, 'scan_order'):
                    self.load_text(f'[heuristic]\nscan_order = {value}\n')

    def test_stacking_start_config_round_trips_and_validates_axis(self):
        self.assertEqual(self.load_text('').heuristic.stacking_start_axis, 'off')
        for axis in ('off', 'row', 'slot'):
            with self.subTest(axis=axis):
                settings = self.load_text(
                    f'heuristic = {{ stacking_start_axis = "{axis}", stacking_start_position = 3, '
                    'hl_stacking_start_distance = 1.5 }\n'
                )
                self.assertEqual(settings.heuristic.stacking_start_axis, axis)
                self.assertEqual(settings.heuristic.stacking_start_position, 3)
                self.assertEqual(settings.heuristic.hl_stacking_start_distance, 1.5)
                self.assertEqual(parse_config(settings.to_document()).heuristic, settings.heuristic)
        for literal in ('"tier"', 'true', '1', '[]'):
            with self.subTest(literal=literal):
                with self.assertRaisesRegex(ConfigurationError, 'stacking_start_axis'):
                    self.load_text(f'[heuristic]\nstacking_start_axis = {literal}\n')

    def test_invalid_numeric_values_are_rejected(self):
        for field in fields(HeuristicSettings):
            if field.name in (*FACTOR_SWITCHES, 'scan_order', 'stacking_start_axis'):
                continue
            values = ('true', '"1"', '[]', '-1')
            if field.name in ('size_cluster_radius', 'size_cluster_penalty_radius',
                              'size_cluster_penalty_row_distance', 'size_cluster_penalty_slot_distance'):
                values += ('1.5',)
            else:
                values += ('nan', 'inf', '-inf')
                if field.name not in (
                    'size_cluster_reward_radius', 'size_cluster_reward_row_distance', 'size_cluster_reward_slot_distance',
                    'size_cluster_bias', 'size_cluster_reward_bias', 'size_cluster_penalty_bias',
                    'size_cluster_reward_row_bias', 'size_cluster_reward_slot_bias',
                    'size_cluster_penalty_row_bias', 'size_cluster_penalty_slot_bias',
                    'size_cluster_20ft_multiplier', 'size_cluster_40ft_multiplier',
                    'unreachable_destination_multiplier',
                    'occupied_access_loss_weight', 'future_access_loss_weight',
                    'unsafe_stacking_multiplier', 'overcapacity_tier_multiplier',
                    'stacking_safety_limit_multiplier', 'heavy_container_penalty_multiplier',
                    'no_delta_container_mass_value', 'heavier_container_fallback_score',
                ):
                    values += ('0',)
                if field.name == 'stacking_start_position':
                    values += ('1.5',)
            for value in values:
                with self.subTest(field=field.name, value=value):
                    with self.assertRaises(ConfigurationError):
                        self.load_text(f'[heuristic]\n{field.name} = {value}\n')

    def test_zero_unknown_weight_score_only_applies_when_weight_is_unknown(self):
        settings = self.load_text('[heuristic]\nno_delta_container_mass_value = 0\n').heuristic
        model = HeuristicModel(settings)
        self.assertEqual(model.deltaContainerMass(None), 0)
        self.assertEqual(model.evaluate(None, 0), 0)
        self.assertEqual(model.deltaContainerMass(0), settings.w_delta_container_mass)

    def test_heavy_container_settings_round_trip_and_validate(self):
        settings = self.load_text('')
        self.assertEqual(settings.feasibility.heavy_container_start_mode, 'off')
        self.assertEqual(settings.feasibility.heavy_container_20ft_threshold, 24000)
        self.assertEqual(settings.feasibility.heavy_container_40ft_threshold, 28000)
        self.assertEqual(settings.heuristic.heavy_container_penalty_multiplier, 0.5)

        custom = self.load_text(
            '[feasibility]\nheavy_container_start_mode = "feasibility"\n'
            'heavy_container_20ft_threshold = 23500.5\nheavy_container_40ft_threshold = 0\n'
            '[heuristic]\nheavy_container_penalty_multiplier = 0.25\n'
        )
        document = custom.to_document()
        self.assertEqual(parse_config(document).to_document(), document)
        for section, option, literal in (
            ('feasibility', 'heavy_container_start_mode', '"combined"'),
            ('feasibility', 'heavy_container_20ft_threshold', '-1'),
            ('feasibility', 'heavy_container_20ft_threshold', 'true'),
            ('feasibility', 'heavy_container_40ft_threshold', 'inf'),
            ('heuristic', 'heavy_container_penalty_multiplier', '1.1'),
        ):
            with self.subTest(option=option, literal=literal), self.assertRaisesRegex(ConfigurationError, option):
                self.load_text(f'[{section}]\n{option} = {literal}\n')

    def test_clustering_settings_use_legacy_fallbacks_only_for_omitted_values(self):
        settings = self.load_text(
            '[heuristic]\nsize_cluster_prior = 4\nsize_cluster_bias = 3\n'
            'size_cluster_radius = 4\nhl_size_cluster_distance = 2\n'
            'size_cluster_reward_prior = 1\nsize_cluster_penalty_bias = 0\n'
            'size_cluster_reward_radius = 0\nhl_size_cluster_penalty_distance = 0.25\n'
        )
        self.assertEqual(settings.heuristic.size_cluster_reward_prior, 1)
        self.assertEqual(settings.heuristic.size_cluster_reward_bias, 3)
        self.assertEqual(settings.heuristic.size_cluster_penalty_prior, 4)
        self.assertEqual(settings.heuristic.size_cluster_penalty_bias, 0)
        self.assertEqual(settings.heuristic.size_cluster_reward_radius, 0)
        self.assertEqual(settings.heuristic.size_cluster_penalty_radius, 4)
        self.assertEqual(settings.heuristic.hl_size_cluster_reward_distance, 2)
        self.assertEqual(settings.heuristic.hl_size_cluster_penalty_distance, 0.25)
        self.assertEqual(parse_config(settings.to_document()).heuristic, settings.heuristic)

    def test_independent_clustering_settings_round_trip_through_toml(self):
        settings = self.load_text(
            '[heuristic]\nsize_cluster_reward_bias = 0\nsize_cluster_reward_prior = 0.5\n'
            'size_cluster_penalty_bias = 3\nsize_cluster_penalty_prior = 4\n'
            'size_cluster_reward_radius = 1.5\nsize_cluster_penalty_radius = 5\n'
            'enable_size_cluster_penalty_cutoff = false\nenable_size_cluster_penalty_slot_cutoff = true\n'
            'size_cluster_reward_slot_distance = 0\nsize_cluster_penalty_row_distance = 2\n'
            'hl_size_cluster_reward_distance = 0.25\nhl_size_cluster_penalty_distance = 2\n'
        )
        self.assertEqual(settings.heuristic.size_cluster_reward_radius, 1.5)
        self.assertEqual(settings.heuristic.size_cluster_reward_row_distance, 1.5)
        self.assertEqual(settings.heuristic.size_cluster_reward_slot_distance, 0)
        self.assertEqual(settings.heuristic.size_cluster_penalty_row_distance, 2)
        self.assertEqual(settings.heuristic.size_cluster_penalty_slot_distance, 5)
        self.assertFalse(settings.heuristic.enable_size_cluster_penalty_row_cutoff)
        self.assertTrue(settings.heuristic.enable_size_cluster_penalty_slot_cutoff)
        from stacking_ui.configuration import dump_toml
        self.assertEqual(self.load_text(dump_toml(settings.to_document())).heuristic, settings.heuristic)

    def test_axis_scoring_overrides_legacy_term_and_shared_fallbacks(self):
        loaded = self.load_text(
            '[heuristic]\nsize_cluster_bias = 3\nsize_cluster_prior = 4\nhl_size_cluster_distance = 5\n'
            'size_cluster_reward_bias = 2\nsize_cluster_penalty_prior = 1\nhl_size_cluster_reward_distance = 2\n'
            'size_cluster_reward_slot_bias = 0\nsize_cluster_penalty_row_prior = 0.5\n'
            'hl_size_cluster_reward_row_distance = 1.5\n'
        )
        settings = loaded.heuristic
        self.assertEqual(settings.size_cluster_reward_slot_bias, 0)
        self.assertEqual(settings.size_cluster_reward_row_bias, 2)
        self.assertEqual(settings.size_cluster_penalty_row_bias, 3)
        self.assertEqual(settings.size_cluster_penalty_row_prior, 0.5)
        self.assertEqual(settings.size_cluster_penalty_slot_prior, 1)
        self.assertEqual(settings.size_cluster_reward_row_prior, 4)
        self.assertEqual(settings.hl_size_cluster_reward_row_distance, 1.5)
        self.assertEqual(settings.hl_size_cluster_reward_slot_distance, 2)
        self.assertEqual(settings.hl_size_cluster_penalty_slot_distance, 5)
        self.assertEqual(parse_config(loaded.to_document()).heuristic, settings)

    def test_loader_weights_allow_zero_and_limit_destination_multiplier(self):
        for name in (
            'unreachable_destination_multiplier', 'occupied_access_loss_weight',
            'future_access_loss_weight',
        ):
            with self.subTest(name=name):
                settings = self.load_text(f'[heuristic]\n{name} = 0\n').heuristic
                self.assertEqual(getattr(settings, name), 0)
        with self.assertRaisesRegex(ConfigurationError, 'between 0 and 1'):
            self.load_text('[heuristic]\nunreachable_destination_multiplier = 1.1\n')

    def test_unsafe_stacking_multiplier_enforces_inclusive_bounds(self):
        for value in (0, 0.25, 1):
            settings = self.load_text(f'[heuristic]\nunsafe_stacking_multiplier = {value}\n')
            self.assertEqual(settings.heuristic.unsafe_stacking_multiplier, value)
        for value in (-0.01, 1.01):
            with self.assertRaisesRegex(ConfigurationError, 'between 0 and 1'):
                self.load_text(f'[heuristic]\nunsafe_stacking_multiplier = {value}\n')

    def test_factor_switches_accept_booleans_and_preserve_other_defaults(self):
        for name in FACTOR_SWITCHES:
            for enabled in (True, False):
                with self.subTest(name=name, enabled=enabled):
                    result = self.load_text(f'[heuristic]\n{name} = {str(enabled).lower()}\n')
                    self.assertEqual(result.heuristic, HeuristicSettings(**{name: enabled}))

    def test_factor_switches_reject_non_booleans(self):
        for name in FACTOR_SWITCHES:
            for value in ('0', '1', '1.0', '"false"', '[]', 'nan', 'inf'):
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ConfigurationError):
                        self.load_text(f'[heuristic]\n{name} = {value}\n')
            invalid = (0, 1, 1.0, 'false')
            if HeuristicSettings.__dataclass_fields__[name].type is bool:
                invalid += (None,)
            for value in invalid:
                with self.subTest(name=name, direct_value=value):
                    with self.assertRaises(TypeError):
                        HeuristicSettings(**{name: value})

    def test_separate_switches_override_legacy_switch_and_round_trip(self):
        for legacy in (True, False):
            for term in ('reward', 'penalty'):
                with self.subTest(legacy=legacy, term=term):
                    settings = self.load_text(
                        f'[heuristic]\nenable_size_cluster = {str(legacy).lower()}\n'
                        f'enable_size_cluster_{term} = {str(not legacy).lower()}\n'
                    )
                    other = 'penalty' if term == 'reward' else 'reward'
                    self.assertEqual(getattr(settings.heuristic, f'enable_size_cluster_{term}'), not legacy)
                    self.assertEqual(getattr(settings.heuristic, f'enable_size_cluster_{other}'), legacy)
                    self.assertEqual(parse_config(settings.to_document()).heuristic, settings.heuristic)

    def test_axis_switches_override_only_their_legacy_default(self):
        loaded = self.load_text(
            '[heuristic]\nenable_size_cluster = false\nenable_size_cluster_reward = true\n'
            'enable_size_cluster_reward_slot = false\nenable_size_cluster_penalty_slot = true\n'
        )
        settings = loaded.heuristic
        self.assertTrue(settings.enable_size_cluster_reward_row)
        self.assertFalse(settings.enable_size_cluster_reward_slot)
        self.assertFalse(settings.enable_size_cluster_penalty_row)
        self.assertTrue(settings.enable_size_cluster_penalty_slot)
        self.assertEqual(parse_config(loaded.to_document()).heuristic, settings)

    def test_disabled_factors_still_validate_numeric_settings(self):
        with self.assertRaises(ConfigurationError):
            self.load_text(
                '[heuristic]\nenable_delta_container_mass = false\nhl_delta_container_mass = 0\n'
            )

    def test_direct_settings_validation_and_immutability(self):
        for value in (True, '1', math.inf, math.nan, -1, 0, 10 ** 1000):
            with self.subTest(value=str(value)[:20]):
                with self.assertRaises((TypeError, ValueError)):
                    HeuristicSettings(hl_delta_container_mass=value)
        settings = HeuristicSettings()
        with self.assertRaises(FrozenInstanceError):
            settings.w_delta_container_mass = 20

    def test_legacy_feasibility_loader_remains_available(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.toml'
            path.write_text(
                '[feasibility]\nequipment_access = false\n'
                '[heuristic]\nw_delta_container_mass = 20\n', encoding='utf-8',
            )
            self.assertEqual(
                load_feasibility_settings(path),
                FeasibilitySettings(equipment_access=False),
            )

    def test_heuristic_only_loader_uses_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.toml'
            path.write_text('', encoding='utf-8')
            self.assertEqual(load_heuristic_settings(path), HeuristicSettings())

    def test_heuristic_only_loader_reads_partial_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.toml'
            path.write_text(
                'feasibility = false\n'
                '[heuristic]\nw_delta_container_mass = 20\n', encoding='utf-8',
            )
            # Like the feasibility-only loader, it validates its own section.
            self.assertEqual(
                load_heuristic_settings(path), HeuristicSettings(w_delta_container_mass=20),
            )

    def test_heuristic_only_loader_rejects_invalid_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.toml'
            for text in (
                '[heuristic]\nunknown = 1\n',
                '[heuristic]\nhl_delta_container_mass = 0\n',
                'heuristic = false\n',
                '[heuristic\n',
            ):
                with self.subTest(text=text):
                    path.write_text(text, encoding='utf-8')
                    with self.assertRaises(ConfigurationError):
                        load_heuristic_settings(path)
            with self.assertRaises(ConfigurationError):
                load_heuristic_settings(Path(directory) / 'missing.toml')


class ConfiguredHeuristicModelTests(unittest.TestCase):
    def test_default_scores_preserve_previous_formula(self):
        model = HeuristicModel()
        for delta_container_mass, distance in ((0, 0), (5000, 5), (None, 0), (-1, 0), (0, math.inf)):
            with self.subTest(delta_container_mass=delta_container_mass, distance=distance):
                container_mass_score = (
                    0.1 if delta_container_mass is None else
                    0.001 if delta_container_mass < 0 else
                    10 * math.exp(-math.log(2) / 5000 * delta_container_mass)
                )
                distance_score = (
                    0.001 if distance == math.inf else
                    10 * math.exp(-math.log(2) / 5 * distance)
                )
                self.assertEqual(model.evaluate(delta_container_mass, distance), container_mass_score * distance_score)

    def test_factor_switch_combinations(self):
        for container_mass_enabled, distance_enabled, cluster_enabled in product((True, False), repeat=3):
            with self.subTest(delta_container_mass=container_mass_enabled, distance=distance_enabled, cluster=cluster_enabled):
                model = HeuristicModel(HeuristicSettings(
                    enable_delta_container_mass=container_mass_enabled,
                    enable_equipment_distance=distance_enabled,
                    enable_size_cluster=cluster_enabled,
                ))
                expected = (
                    (5 if container_mass_enabled else 1)
                    * (5 if distance_enabled else 1)
                    * (1.5 if cluster_enabled else 1)
                )
                self.assertAlmostEqual(model.evaluate(5000, 5, 1.5), expected)

    def test_disabled_container_mass_and_distance_skip_scoring_and_fallbacks(self):
        model = HeuristicModel(HeuristicSettings(
            enable_delta_container_mass=False, enable_equipment_distance=False,
        ))
        model.decayFormula = Mock(side_effect=AssertionError('Decay should be skipped.'))
        for delta_container_mass in (None, -1, 0, 5000):
            with self.subTest(delta_container_mass=delta_container_mass):
                self.assertEqual(model.deltaContainerMass(delta_container_mass), 1.0)
        for distance in (0, 5, math.inf):
            with self.subTest(distance=distance):
                self.assertEqual(model.equipmentDistance(distance), 1.0)
        model.decayFormula.assert_not_called()

    def test_disabled_clustering_skips_neighborhood_scan(self):
        for settings in (HeuristicSettings(enable_size_cluster=False), HeuristicSettings(
            enable_size_cluster_reward=False, enable_size_cluster_penalty=False,
        )):
            with self.subTest(settings=settings):
                model = HeuristicModel(settings)
                container, block = Mock(), Mock()
                self.assertEqual(model.sizeCluster(container, block, ('A', 1, 2, 0)), 1.0)
                self.assertEqual(model.evaluate(0, 0, 0.5), 100)
                block.getSlots.assert_not_called()
                container.getContSize.assert_not_called()

    def test_all_factors_disabled_ignore_fallbacks_and_supplied_multiplier(self):
        model = HeuristicModel(HeuristicSettings(
            enable_delta_container_mass=False,
            enable_equipment_distance=False,
            enable_size_cluster=False,
        ))
        for delta_container_mass, distance in ((0, 0), (None, math.inf), (-1, 5)):
            with self.subTest(delta_container_mass=delta_container_mass, distance=distance):
                self.assertEqual(model.evaluate(delta_container_mass, distance, 0.25), 1.0)

    def test_custom_weights_and_half_lives(self):
        model = HeuristicModel(HeuristicSettings(
            w_delta_container_mass=20, hl_delta_container_mass=1000,
            w_equipment_distance=8, hl_equipment_distance=10,
            min_value=0.02, no_delta_container_mass_value=0.4,
        ))
        self.assertAlmostEqual(model.deltaContainerMass(1000), 10)
        self.assertAlmostEqual(model.equipmentDistance(10), 4)
        self.assertAlmostEqual(model.evaluate(1000, 10), 40)
        self.assertEqual(model.deltaContainerMass(None), 0.4)
        self.assertEqual(model.deltaContainerMass(-1), 0.02)
        self.assertEqual(model.equipmentDistance(math.inf), 0.02)

    def test_fallback_scores_can_override_the_legacy_value_independently(self):
        cases = (
            ("", 0.02, 0.02),
            ("heavier_container_fallback_score = 0\n", 0, 0.02),
            ("heavier_container_fallback_score = 0.03\n", 0.03, 0.02),
            ("equipment_outside_block_fallback_score = 0.04\n", 0.02, 0.04),
        )
        for overrides, weight_score, distance_score in cases:
            with self.subTest(overrides=overrides):
                settings = parse_config(tomllib.loads("[heuristic]\nmin_value = 0.02\n" + overrides))
                model = HeuristicModel(settings.heuristic)
                self.assertEqual(model.deltaContainerMass(-1), weight_score)
                self.assertEqual(model.equipmentDistance(math.inf), distance_score)
                document = settings.to_document()["heuristic"]
                self.assertEqual(HeuristicSettings(**document), settings.heuristic)

    def test_custom_clustering_constants_and_zero_controls(self):
        block = Block(
            branch_id='B', block_id='A', block_code='A', slot_count='4',
            row_count='3', max_tier='3', pos_x='0', pos_y='0',
        )
        container = SimpleNamespace(getContSize=lambda: '20')
        block.getStack(1, 1).addContainer(container, 0)
        coordinate = ('A', 1, 2, 0)
        model = HeuristicModel(HeuristicSettings(
            size_cluster_radius=1, hl_size_cluster_distance=1,
            size_cluster_prior=4, size_cluster_bias=2, size_cluster_20ft_multiplier=1.0,
        ))
        self.assertAlmostEqual(model.sizeCluster(container, block, coordinate), 2 ** (2 * 0.5 / 4.5))
        for controls in ({'size_cluster_radius': 0}, {'size_cluster_bias': 0}):
            settings = HeuristicSettings(**controls, size_cluster_20ft_multiplier=1.0)
            with self.subTest(settings=settings):
                self.assertEqual(HeuristicModel(settings).sizeCluster(container, block, coordinate), 1)

    def test_yards_have_independent_configured_models(self):
        first = Yard([], heuristic_settings=HeuristicSettings(w_delta_container_mass=20))
        second = Yard([])
        self.assertIsNot(first.model, second.model)
        self.assertEqual(first.model.evaluate(0, 0), 200)
        self.assertEqual(second.model.evaluate(0, 0), 100)
        first.model.w_delta_container_mass = 30
        self.assertEqual(second.model.evaluate(0, 0), 100)

    def test_file_settings_reach_yard_model(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.toml'
            path.write_text('[heuristic]\nw_delta_container_mass = 25\n', encoding='utf-8')
            settings = load_config(path)
        yard = Yard([], feasibility_settings=settings.feasibility, heuristic_settings=settings.heuristic)
        self.assertEqual(yard.model.evaluate(0, 0), 250)

    def test_file_factor_switches_reach_yard_model(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.toml'
            path.write_text(
                '[heuristic]\nenable_delta_container_mass = false\n'
                'enable_equipment_distance = false\nenable_size_cluster = false\n',
                encoding='utf-8',
            )
            settings = load_config(path)
        yard = Yard([], heuristic_settings=settings.heuristic)
        self.assertFalse(yard.model.enable_delta_container_mass)
        self.assertFalse(yard.model.enable_equipment_distance)
        self.assertFalse(yard.model.enable_size_cluster)
        self.assertEqual(yard.model.evaluate(0, 0, 2), 1.0)


if __name__ == '__main__':
    unittest.main()
