import math
import unittest
from functools import partial
from types import SimpleNamespace

import pandas as pd

from config import HeuristicSettings
from entities.assign_result import AssignResult, CandidateEvaluation
from entities.equipment import RTG
from entities.heuristic_model import HeuristicModel
from entities.yard import Yard
from presenter import YardPresenter

ALIGNED_MIXED_SIZE_DISTANCE = math.hypot(1, 0.5)
clustering_settings = partial(HeuristicSettings, size_cluster_20ft_multiplier=1.0)


class SizeClusteringTests(unittest.TestCase):
    def setUp(self):
        self.yard = Yard([{
            'branch_id': 'B', 'block_id': 'A', 'block_code': 'A',
            'slot_count': '12', 'row_count': '5', 'max_tier': '3',
            'pos_x': '0', 'pos_y': '0',
        }], heuristic_settings=clustering_settings())
        self.yard.getBlockByID('A').setRTG(RTG('RTG', ('A', 2, 4)))

    def container(self, container_size):
        return SimpleNamespace(getContSize=lambda: container_size, getWeight=lambda: 10000)

    def cluster(self, container, coordinate):
        return self.yard.model.sizeCluster(
            container, self.yard.getBlockByID(coordinate[0]), coordinate,
        )

    def occupy(self, row_index, anchor, container_size, height=1):
        slots = (anchor - 1, anchor) if container_size == '40' else (anchor,)
        container = self.container(container_size)
        for slot_index in slots:
            for tier_index in range(height):
                self.yard.getStack('A', row_index, slot_index).addContainer(container, tier_index)

    def test_empty_neighborhood_preserves_previous_scoring(self):
        multiplier = self.cluster(self.container('40'), ('A', 2, 3, 0))
        self.assertEqual(multiplier, 1)
        model = HeuristicModel()
        for delta_container_mass, distance in ((0, 0), (5000, 5), (None, 0), (-1, 0), (0, math.inf)):
            self.assertEqual(model.evaluate(delta_container_mass, distance, multiplier),
                             model.deltaContainerMass(delta_container_mass) * model.equipmentDistance(distance))

    def test_same_size_rewards_and_other_size_penalizes_both_sizes(self):
        for container_size in ('20', '40'):
            with self.subTest(container_size=container_size):
                self.setUp()
                self.occupy(2, 1, container_size)
                multiplier = self.cluster(self.container(container_size), ('A', 2, 3, 0))
                self.assertGreater(multiplier, 1)
                other_size = '40' if container_size == '20' else '20'
                multiplier = self.cluster(self.container(other_size), ('A', 2, 3, 0))
                self.assertLess(multiplier, 1)

    def test_forty_foot_pair_counts_once(self):
        self.occupy(2, 1, '40')
        self.yard.model = HeuristicModel(HeuristicSettings(size_cluster_reward_radius=1))
        multiplier = self.cluster(self.container('40'), ('A', 2, 3, 0))
        evidence = 2 ** (-2 / 1.5)
        self.assertAlmostEqual(multiplier, 2 ** (evidence / (evidence + 2)))

    def test_incoming_size_multiplier_scales_each_clustering_term(self):
        self.occupy(1, 3, '20')
        self.occupy(3, 3, '40')
        coordinate = ('A', 2, 3, 0)
        for reward, penalty in ((True, False), (False, True), (True, True)):
            terms = dict(enable_size_cluster_reward=reward, enable_size_cluster_penalty=penalty)
            for size, weight in (('20', 2.0), ('40', 0.5)):
                with self.subTest(size=size, reward=reward, penalty=penalty):
                    container = self.container(size)
                    self.yard.model = HeuristicModel(clustering_settings(**terms))
                    standard = self.cluster(container, coordinate)
                    self.assertNotEqual(standard, 1.0)
                    self.yard.model = HeuristicModel(HeuristicSettings(
                        **terms, size_cluster_20ft_multiplier=2.0, size_cluster_40ft_multiplier=0.5,
                    ))
                    self.assertAlmostEqual(self.cluster(container, coordinate), standard ** weight)
                    overrides = {'size_cluster_40ft_multiplier': 0} if size == '40' else {}
                    self.yard.model = HeuristicModel(HeuristicSettings(**terms, **overrides))
                    self.assertEqual(self.cluster(container, coordinate), 1.0)

    def test_forty_foot_reward_favors_aligned_rows_at_equal_footprint_gap(self):
        for row, anchor, center_distance in ((1, 3, 1), (3, 3, 1), (2, 1, 2), (2, 5, 2)):
            with self.subTest(row=row, anchor=anchor):
                self.setUp()
                self.occupy(row, anchor, '40')
                self.yard.model = HeuristicModel(HeuristicSettings(
                    size_cluster_reward_radius=1, hl_size_cluster_reward_distance=0.5,
                ))
                evidence = 2 ** (-center_distance / 0.5)
                expected = 2 ** (evidence / (evidence + 2))
                self.assertAlmostEqual(self.cluster(self.container('40'), ('A', 2, 3, 0)), expected)

    def test_mixed_size_penalty_uses_centers_in_either_size_direction(self):
        cases = (
            ('40', '20', 1, 3, ALIGNED_MIXED_SIZE_DISTANCE),
            ('20', '40', 1, 3, ALIGNED_MIXED_SIZE_DISTANCE),
            ('40', '20', 2, 4, 1.5),
            ('20', '40', 2, 5, 1.5),
        )
        for candidate_size, neighbor_size, row, anchor, center_distance in cases:
            with self.subTest(candidate_size=candidate_size, row=row, anchor=anchor):
                self.setUp()
                self.occupy(row, anchor, neighbor_size)
                self.yard.model = HeuristicModel(clustering_settings(
                    size_cluster_penalty_radius=1, hl_size_cluster_penalty_distance=0.5,
                ))
                evidence = 2 ** (-center_distance / 0.5)
                expected = 2 ** (-evidence / (evidence + 2))
                self.assertAlmostEqual(self.cluster(self.container(candidate_size), ('A', 2, 3, 0)), expected)

    def test_diagonal_reward_requires_both_footprint_gaps_in_range(self):
        self.occupy(1, 5, '40')
        self.occupy(4, 3, '40')
        candidate = self.container('40')
        coordinate = ('A', 2, 3, 0)
        evidence = 2 ** (-math.sqrt(5) / 0.5)
        diagonal_reward = 2 ** (evidence / (evidence + 2))
        for rows, slots, expected in ((0.9, 1, 1), (1, 0.9, 1), (1, 1, diagonal_reward), (1.5, 1, diagonal_reward)):
            with self.subTest(rows=rows, slots=slots):
                self.yard.model = HeuristicModel(HeuristicSettings(
                    size_cluster_reward_row_distance=rows, size_cluster_reward_slot_distance=slots,
                    hl_size_cluster_reward_distance=0.5,
                    enable_size_cluster_penalty=False,
                ))
                self.assertAlmostEqual(self.cluster(candidate, coordinate), expected)

    def test_switches_remove_only_their_own_axis_limit(self):
        for term, size, sign in (('reward', '40', 1), ('penalty', '20', -1)):
            self.setUp()
            self.occupy(0, 3, size)
            self.occupy(2, 9, size)
            across = 2 ** (-math.hypot(2, 0 if size == '40' else 0.5) / 1.5)
            along = 2 ** (-(6 if size == '40' else 6.5) / 1.5)
            for row_on, slot_on, evidence in ((True, True, 0), (False, True, across),
                                               (True, False, along), (False, False, across + along)):
                with self.subTest(term=term, row_on=row_on, slot_on=slot_on):
                    self.yard.model = HeuristicModel(HeuristicSettings(**{
                        'enable_size_cluster_reward': term == 'reward',
                        'enable_size_cluster_penalty': term == 'penalty',
                        f'enable_size_cluster_{term}_row_cutoff': row_on,
                        f'enable_size_cluster_{term}_slot_cutoff': slot_on,
                        f'size_cluster_{term}_row_distance': 0,
                        f'size_cluster_{term}_slot_distance': 0,
                    }))
                    expected = 2 ** (sign * evidence / (evidence + 2))
                    self.assertAlmostEqual(self.cluster(self.container('40'), ('A', 2, 3, 0)), expected)

    def test_reward_and_penalty_use_different_search_rectangles(self):
        self.occupy(0, 3, '40')
        self.occupy(2, 5, '40')
        self.occupy(1, 3, '20')
        self.occupy(2, 0, '20')
        self.yard.model = HeuristicModel(HeuristicSettings(
            size_cluster_reward_row_distance=2, size_cluster_reward_slot_distance=0,
            size_cluster_penalty_row_distance=0, size_cluster_penalty_slot_distance=2,
        ))
        same, other = 2 ** (-2 / 1.5), 2 ** (-2.5 / 1.5)
        expected = 2 ** (same / (same + 2) - other / (other + 2))
        self.assertAlmostEqual(self.cluster(self.container('40'), ('A', 2, 3, 0)), expected)

    def test_enable_switches_filter_each_direction_and_term(self):
        for term, size, sign in (('reward', '40', 1), ('penalty', '20', -1)):
            self.setUp()
            self.occupy(1, 3, size)
            self.occupy(2, 5, size)
            across = 2 ** (-(1 if size == '40' else ALIGNED_MIXED_SIZE_DISTANCE) / 1.5)
            along = 2 ** (-(2 if size == '40' else 2.5) / 1.5)
            for row, slot in ((False, False), (True, False), (False, True), (True, True)):
                with self.subTest(term=term, row=row, slot=slot):
                    self.yard.model = HeuristicModel(HeuristicSettings(
                        enable_size_cluster=False, **{
                            f'enable_size_cluster_{term}_row': row,
                            f'enable_size_cluster_{term}_slot': slot,
                        }))
                    self.assertEqual(self.yard.model.enable_size_cluster, row or slot)
                    total = row * across + slot * along
                    expected = 2 ** (sign * total / (total + 2))
                    self.assertAlmostEqual(self.cluster(self.container('40'), ('A', 2, 3, 0)), expected)

    def test_disabled_reward_axis_excludes_diagonals_and_keeps_the_enabled_support_share(self):
        self.occupy(2, 3, '20')
        self.occupy(1, 5, '20')
        for axis in ('row', 'slot'):
            with self.subTest(axis=axis):
                self.yard.model = HeuristicModel(clustering_settings(
                    enable_size_cluster_reward_row=axis == 'row',
                    enable_size_cluster_reward_slot=axis == 'slot',
                    size_cluster_reward_row_distance=1 if axis == 'row' else 0,
                    size_cluster_reward_slot_distance=2 if axis == 'slot' else 0,
                ))
                self.assertEqual(self.cluster(self.container('20'), ('A', 3, 4, 0)), 1.0)
                evidence = 0.5
                expected = 2 ** (evidence / (evidence + 2))
                self.assertAlmostEqual(self.cluster(self.container('20'), ('A', 2, 3, 1)), expected)

    def test_diagonal_penalty_requires_both_axes(self):
        self.occupy(1, 3, '40')
        evidence = 2 ** (-math.hypot(1, 1.5) / 1.5)
        for row, slot in ((True, False), (False, True), (True, True)):
            with self.subTest(row=row, slot=slot):
                self.yard.model = HeuristicModel(clustering_settings(
                    enable_size_cluster_reward=False,
                    enable_size_cluster_penalty_row=row,
                    enable_size_cluster_penalty_slot=slot,
                ))
                expected = 2 ** (-evidence / (evidence + 2)) if row and slot else 1.0
                self.assertAlmostEqual(self.cluster(self.container('20'), ('A', 2, 4, 0)), expected)

    def test_axis_scoring_is_independent_for_aligned_neighbors(self):
        for term, size, sign in (('reward', '40', 1), ('penalty', '20', -1)):
            for axis, row, slot in (('row', 1, 3), ('slot', 2, 5)):
                with self.subTest(term=term, axis=axis):
                    self.setUp()
                    self.occupy(row, slot, size)
                    other = 'row' if axis == 'slot' else 'slot'
                    self.yard.model = HeuristicModel(HeuristicSettings(**{
                        f'hl_size_cluster_{term}_{axis}_distance': 2,
                        f'size_cluster_{term}_{axis}_bias': 3,
                        f'size_cluster_{term}_{axis}_prior': 0.5,
                        f'hl_size_cluster_{term}_{other}_distance': 7,
                        f'size_cluster_{term}_{other}_bias': 0,
                        f'size_cluster_{term}_{other}_prior': 6,
                    }))
                    distance = math.hypot(2 - row, slot - (3 if size == '40' else 2.5))
                    evidence = 2 ** (-distance / 2)
                    expected = 2 ** (sign * 3 * evidence / (evidence + 0.5))
                    self.assertAlmostEqual(self.cluster(self.container('40'), ('A', 2, 3, 0)), expected)

    def test_diagonal_and_support_share_evidence_once(self):
        self.occupy(2, 3, '20')
        self.occupy(1, 5, '20')
        self.yard.model = HeuristicModel(clustering_settings(
            hl_size_cluster_reward_row_distance=1, hl_size_cluster_reward_slot_distance=2,
            size_cluster_reward_row_bias=3, size_cluster_reward_slot_bias=1,
            size_cluster_reward_row_prior=0.5, size_cluster_reward_slot_prior=2,
        ))
        distance = math.sqrt(5)
        row = 0.5 + 2 ** -distance / 3
        slot = 0.5 + 2 * 2 ** (-distance / 2) / 3
        total = row + slot
        expected = 2 ** (3 * row / (total + 0.5) + slot / (total + 2))
        self.assertAlmostEqual(self.cluster(self.container('20'), ('A', 2, 3, 1)), expected)

    def test_zero_strength_ignores_neighbors_on_that_axis(self):
        self.occupy(2, 5, '40')
        self.yard.model = HeuristicModel(HeuristicSettings(size_cluster_reward_row_bias=0))
        before = self.cluster(self.container('40'), ('A', 2, 3, 0))
        self.occupy(1, 3, '40')
        self.assertGreater(before, 1)
        self.assertEqual(self.cluster(self.container('40'), ('A', 2, 3, 0)), before)

    def test_height_does_not_change_multiplier(self):
        self.occupy(2, 1, '20')
        container = self.container('20')
        coordinate = ('A', 2, 3, 0)
        before = self.cluster(container, coordinate)
        self.yard.getStack('A', 2, 1).addContainer(container, 1)
        self.assertEqual(self.cluster(container, coordinate), before)

    def test_mixed_neighbors_use_separate_denominators_and_strengths(self):
        self.yard.model = HeuristicModel(clustering_settings(
            hl_size_cluster_distance=1,
            size_cluster_reward_bias=1, size_cluster_reward_prior=0.5,
            size_cluster_penalty_bias=3, size_cluster_penalty_prior=1.5,
        ))
        self.occupy(2, 2, '20')
        self.occupy(1, 3, '40')
        different_size_evidence = 2 ** -ALIGNED_MIXED_SIZE_DISTANCE
        penalty_exponent = 3 * different_size_evidence / (different_size_evidence + 1.5)
        self.assertAlmostEqual(self.cluster(self.container('20'), ('A', 2, 3, 0)), 2 ** (0.5 - penalty_exponent))

    def test_reward_and_penalty_use_their_own_distance_decay(self):
        self.yard.model = HeuristicModel(clustering_settings(
            hl_size_cluster_reward_distance=1, hl_size_cluster_penalty_distance=0.5,
        ))
        self.occupy(2, 2, '20')
        self.occupy(1, 3, '40')
        different_size_evidence = 2 ** (-ALIGNED_MIXED_SIZE_DISTANCE / 0.5)
        self.assertAlmostEqual(self.cluster(self.container('20'), ('A', 2, 3, 0)),
                               2 ** (0.5 / 2.5 - different_size_evidence / (different_size_evidence + 2)))

    def test_reward_and_penalty_switches_independently_control_scoring(self):
        self.occupy(2, 2, '20')
        self.occupy(1, 3, '40')
        evidence = 2 ** -ALIGNED_MIXED_SIZE_DISTANCE
        penalty_exponent = 3 * evidence / (evidence + 1.5)
        cases = ((True, True, 2 ** (0.5 - penalty_exponent)), (True, False, 2 ** 0.5),
                 (False, True, 2 ** -penalty_exponent), (False, False, 1))
        for reward, penalty, expected in cases:
            with self.subTest(reward=reward, penalty=penalty):
                self.yard.model = HeuristicModel(clustering_settings(
                    enable_size_cluster_reward=reward, enable_size_cluster_penalty=penalty,
                    hl_size_cluster_distance=1,
                    size_cluster_reward_bias=1, size_cluster_reward_prior=0.5,
                    size_cluster_penalty_bias=3, size_cluster_penalty_prior=1.5,
                ))
                multiplier = self.cluster(self.container('20'), ('A', 2, 3, 0))
                self.assertAlmostEqual(multiplier, expected)
                self.assertAlmostEqual(self.yard.model.evaluate(0, 0, multiplier), 100 * expected)

    def test_each_radius_filters_only_its_own_neighbor_type(self):
        self.occupy(2, 1, '20')
        self.occupy(0, 3, '40')
        evidence = 2 ** (-math.hypot(2, 0.5) / 2)
        for reward_radius, penalty_radius, expected in ((1, 2, 2 ** (-evidence / (evidence + 2))), (2, 1, 2 ** 0.2)):
            with self.subTest(reward_radius=reward_radius, penalty_radius=penalty_radius):
                self.yard.model = HeuristicModel(clustering_settings(
                    size_cluster_reward_radius=reward_radius, size_cluster_penalty_radius=penalty_radius,
                    hl_size_cluster_reward_distance=2, hl_size_cluster_penalty_distance=2,
                ))
                self.assertAlmostEqual(self.cluster(self.container('20'), ('A', 2, 3, 0)), expected)

    def test_penalty_without_cutoff_counts_far_stacks_once_and_preserves_reward_radius(self):
        self.occupy(0, 1, '20')
        self.occupy(4, 8, '20')
        self.occupy(4, 11, '40')
        reward_exponent = 0.5 / (0.5 + 2)
        penalty_evidence = 2 ** (-math.hypot(4, 10.5) / 4)
        penalty_exponent = penalty_evidence / (penalty_evidence + 2)
        for cutoff, enabled, expected in (
            (True, True, 2 ** reward_exponent),
            (False, True, 2 ** (reward_exponent - penalty_exponent)),
            (False, False, 2 ** reward_exponent),
        ):
            with self.subTest(cutoff=cutoff, penalty_enabled=enabled):
                self.yard.model = HeuristicModel(clustering_settings(
                    enable_size_cluster_penalty_cutoff=cutoff, enable_size_cluster_penalty=enabled,
                    size_cluster_penalty_radius=0, size_cluster_reward_radius=1,
                    hl_size_cluster_penalty_distance=4, hl_size_cluster_reward_distance=1,
                ))
                self.assertAlmostEqual(self.cluster(self.container('20'), ('A', 0, 0, 0)), expected)

    def test_reward_without_cutoff_counts_far_stacks_once_and_preserves_support(self):
        self.occupy(0, 1, '40')
        self.occupy(4, 11, '40')
        self.occupy(4, 8, '20')
        far_evidence = 2 ** (-math.hypot(4, 10) / 4)
        for cutoff, enabled, evidence in ((True, True, 1), (False, True, 1 + far_evidence), (False, False, 0)):
            with self.subTest(cutoff=cutoff, reward_enabled=enabled):
                self.yard.model = HeuristicModel(HeuristicSettings(
                    enable_size_cluster_reward_cutoff=cutoff, enable_size_cluster_reward=enabled,
                    size_cluster_reward_radius=0, size_cluster_penalty_radius=1,
                    hl_size_cluster_reward_distance=4,
                ))
                expected = 2 ** (evidence / (evidence + 2))
                self.assertAlmostEqual(self.cluster(self.container('40'), ('A', 0, 1, 1)), expected)

    def test_zero_radius_excludes_only_its_own_neighbor_evidence(self):
        self.occupy(2, 2, '20')
        self.occupy(1, 3, '40')
        coordinate = ('A', 2, 3, 0)
        evidence = 2 ** -ALIGNED_MIXED_SIZE_DISTANCE
        for term, expected in (('reward', 2 ** (-evidence / (evidence + 2))), ('penalty', 2 ** 0.2)):
            with self.subTest(term=term):
                self.yard.model = HeuristicModel(clustering_settings(
                    **{f'size_cluster_{term}_radius': 0},
                    hl_size_cluster_reward_distance=1, hl_size_cluster_penalty_distance=1,
                ))
                self.assertAlmostEqual(self.cluster(self.container('20'), coordinate), expected)

    def test_other_term_distance_does_not_change_single_size_neighborhood(self):
        self.occupy(2, 2, '20')
        coordinate = ('A', 2, 3, 0)
        before = self.cluster(self.container('20'), coordinate)
        self.yard.model = HeuristicModel(clustering_settings(hl_size_cluster_penalty_distance=100))
        self.assertEqual(self.cluster(self.container('20'), coordinate), before)

    def test_different_size_evidence_does_not_change_reward(self):
        self.yard.model = HeuristicModel(clustering_settings(size_cluster_penalty_bias=0))
        self.occupy(2, 2, '20')
        before = self.cluster(self.container('20'), ('A', 2, 3, 0))
        self.occupy(1, 3, '40')
        self.assertGreater(before, 1)
        self.assertEqual(self.cluster(self.container('20'), ('A', 2, 3, 0)), before)

    def test_same_size_evidence_does_not_change_penalty(self):
        self.yard.model = HeuristicModel(clustering_settings(size_cluster_reward_bias=0))
        self.occupy(1, 3, '40')
        before = self.cluster(self.container('20'), ('A', 2, 3, 0))
        self.occupy(2, 2, '20')
        self.assertLess(before, 1)
        self.assertEqual(self.cluster(self.container('20'), ('A', 2, 3, 0)), before)

    def test_term_smoothing_only_changes_its_own_neighbor_type(self):
        self.occupy(2, 2, '20')
        candidate = self.container('20')
        coordinate = ('A', 2, 3, 0)
        before = self.cluster(candidate, coordinate)
        self.yard.model = HeuristicModel(clustering_settings(size_cluster_penalty_prior=100))
        self.assertEqual(self.cluster(candidate, coordinate), before)
        self.yard.model = HeuristicModel(clustering_settings(size_cluster_reward_prior=100))
        self.assertLess(self.cluster(candidate, coordinate), before)

    def test_equal_balanced_terms_and_zero_strengths_are_neutral(self):
        self.yard.model = HeuristicModel(clustering_settings(
            hl_size_cluster_reward_distance=1, hl_size_cluster_penalty_distance=ALIGNED_MIXED_SIZE_DISTANCE,
        ))
        self.occupy(2, 2, '20')
        self.occupy(1, 3, '40')
        coordinate = ('A', 2, 3, 0)
        self.assertEqual(self.cluster(self.container('20'), coordinate), 1)
        self.yard.model = HeuristicModel(HeuristicSettings(
            size_cluster_reward_bias=0, size_cluster_penalty_bias=0,
        ))
        self.assertEqual(self.cluster(self.container('40'), coordinate), 1)

    def test_matching_support_counts_once_at_distance_zero(self):
        for container_size in ('20', '40'):
            with self.subTest(container_size=container_size):
                self.setUp()
                self.occupy(2, 3, container_size, height=2)
                self.occupy(2, 1 if container_size == '40' else 2, container_size)
                candidate = self.container(container_size)
                neighbor_distance = 2 if container_size == '40' else 1
                support_and_neighbor = 1 + 2 ** (-neighbor_distance / 1.5)
                self.assertAlmostEqual(self.cluster(candidate, ('A', 2, 3, 2)),
                                       2 ** (support_and_neighbor / (support_and_neighbor + 2)))
                self.yard.model = HeuristicModel(clustering_settings(
                    size_cluster_reward_radius=0, size_cluster_penalty_radius=0,
                ))
                self.assertAlmostEqual(self.cluster(candidate, ('A', 2, 3, 2)), 2 ** (1 / 3))

    def test_support_reward_requires_a_matching_container_and_enabled_reward(self):
        candidate = self.container('20')
        self.occupy(2, 3, '20')
        for enabled, radius, expected in ((True, 0.5, 2 ** (1 / 3)), (False, 0, 1), (False, 1, 1)):
            with self.subTest(enabled=enabled, radius=radius):
                self.yard.model = HeuristicModel(clustering_settings(
                    enable_size_cluster_reward=enabled, size_cluster_reward_radius=radius,
                ))
                self.assertAlmostEqual(self.cluster(candidate, ('A', 2, 3, 1)), expected)
        self.yard.model = HeuristicModel(clustering_settings())
        self.assertEqual(self.cluster(candidate, ('A', 2, 3, 2)), 1)
        self.assertEqual(self.cluster(self.container('40'), ('A', 2, 3, 1)), 1)

    def test_neighbors_outside_radius_are_ignored(self):
        self.occupy(2, 9, '40')
        self.assertEqual(self.cluster(self.container('40'), ('A', 2, 3, 0)), 1)

    def test_border_does_not_wrap_to_opposite_edge(self):
        self.occupy(4, 11, '20')
        self.assertEqual(self.cluster(self.container('20'), ('A', 0, 0, 0)), 1)

    def test_forty_foot_neighbors_on_either_side_have_equal_influence(self):
        self.occupy(2, 1, '40')
        left = self.cluster(self.container('40'), ('A', 2, 3, 0))
        self.setUp()
        self.occupy(2, 5, '40')
        right = self.cluster(self.container('40'), ('A', 2, 3, 0))
        self.assertEqual(left, right)

    def test_clustering_breaks_equal_mass_and_distance_tie(self):
        self.occupy(2, 3, '40')
        self.occupy(2, 8, '20')
        candidates = self.yard.bestCoordCandidate(
            self.container('40'), [('A', 2, 7, 0), ('A', 2, 1, 0)],
        )
        self.assertEqual(candidates[0].coordinates, ('A', 2, 1, 0))
        self.assertEqual(candidates[0].distance, candidates[1].distance)
        for candidate in candidates:
            self.assertAlmostEqual(candidate.evaluation_score,
                self.yard.model.evaluate(candidate.delta_container_mass, candidate.distance)
                * candidate.size_cluster_multiplier)

    def test_presenter_displays_multiplier_and_final_score(self):
        container = self.container('20')
        candidates = self.yard.bestCoordCandidate(container, [('A', 2, 3, 0)])
        result = AssignResult(container, {}, 0, candidates)
        output = []
        presenter = YardPresenter(lambda *args: output.append(args))
        presenter.outContainer = lambda container: None
        presenter.outAssignResult(result)
        tables = [
            arg
            for args in output
            for arg in args
            if isinstance(arg, pd.DataFrame)
        ]
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(table['Size Cluster Multiplier'].tolist(), result.getSizeClusterMultipliers())
        self.assertEqual(table['Score'].tolist(), result.getScores())
        self.assertNotIn('Size Affinity', table.columns)

    def test_candidate_construction_omits_affinity(self):
        candidate = CandidateEvaluation(('A', 0, 0, 0), [], None,
                                        RTG('RTG', ('A', 0, 0)), 0, 1, 1)
        self.assertFalse(hasattr(candidate, 'size_affinity'))
        self.assertEqual(candidate.size_cluster_multiplier, 1)


if __name__ == '__main__':
    unittest.main()
