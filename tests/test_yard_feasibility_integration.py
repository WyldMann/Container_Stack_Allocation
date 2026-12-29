import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from config import FeasibilitySettings, HeuristicSettings
from config.application.heuristic_settings import StackingStartPreference
from entities import Container
from entities.bad_yard_data import PlacementRejected
from entities.equipment import RTG
from entities.feasibility import BlockBorderAccessPolicy, PlacementProposal
from entities.yard import Yard
from tests.test_parameter_evaluation import make_container, make_parameter


class YardFeasibilityIntegrationTests(unittest.TestCase):
    def test_weight_order_is_independent_of_scoring_and_checked_again_at_placement(self):
        for size, anchor in (('20', 0), ('40', 1)):
            for scoring in (True, False):
                with self.subTest(size=size, scoring=scoring):
                    block = dict(branch_id='B', block_id='A', block_code='A', slot_count=str(anchor + 1),
                                 row_count='1', max_tier='4', pos_x='0', pos_y='0')
                    yard = Yard([block], feasibility_settings=FeasibilitySettings(
                        equipment_access=False, stacking_safety=False, heavy_container_start_mode='off'),
                        heuristic_settings=HeuristicSettings(enable_delta_container_mass=scoring))

                    def box(weight, name='NEW'):
                        return make_container(container_id=name, container_size=size, container_fill='F', weight=weight)

                    yard.placeContainer(box('25000', 'BASE'), ('A', 0, anchor, 0), None)
                    yard.placeContainer(box('15000', 'TOP'), ('A', 0, anchor, 1), None)
                    above = ('A', 0, anchor, 2)
                    for weight in ('15000', '14999', '12000', ''):
                        self.assertEqual(yard.assignContainer(box(weight)).getCoords(), [above])
                    trace = {}
                    self.assertIsNone(yard.assignContainer(box('15001'), trace=trace))
                    self.assertEqual(trace['rejections']['heavier_than_support'], 1)
                    with self.assertRaisesRegex(PlacementRejected, 'heavier_than_support'):
                        yard.placeContainer(box('15001'), above, None)
                    yard.placeContainer(box('15000'), above, None)

    def test_weight_limit_can_allow_heavier_incoming_containers(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='1',
                     row_count='1', max_tier='2', pos_x='0', pos_y='0')
        for percent, limit in ((90, 90), (100, 100), (110, 110), (110.5, 110.5)):
            with self.subTest(percent=percent):
                yard = Yard([block], feasibility_settings=FeasibilitySettings(
                    equipment_access=False, max_support_weight_percent=percent))
                support = make_container(container_id='BASE', container_size='20', container_fill='F', weight='100')
                yard.placeContainer(support, ('A', 0, 0, 0), None)
                for weight, eligible in ((limit - 0.01, True), (limit, True), (limit + 0.01, False)):
                    incoming = make_container(container_size='20', container_fill='F', weight=str(weight))
                    self.assertEqual(yard.assignContainer(incoming) is not None, eligible)

    def test_disabling_weight_order_preserves_heavier_fallback_score(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='1',
                     row_count='1', max_tier='2', pos_x='0', pos_y='0')
        yard = Yard([block], feasibility_settings=FeasibilitySettings(
            equipment_access=False, reject_heavier_on_lighter=False),
            heuristic_settings=HeuristicSettings(enable_delta_container_mass=True, heavier_container_fallback_score=0.37,
                                                  enable_equipment_distance=False, enable_size_cluster=False))
        yard.placeContainer(make_container(container_size='20', container_id='EMPTY'), ('A', 0, 0, 0), None)
        incoming = make_container(container_size='20', container_fill='F', weight='12000')
        result = yard.assignContainer(incoming)
        self.assertEqual(result.getBestCoordinate(), ('A', 0, 0, 1))
        self.assertEqual(result.sorted_candidate_evaluations[0].evaluation_score, 0.37)

    def test_slot_adjacency_scores_gaps_and_updates_after_placement(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='1',
                     row_count='7', max_tier='3', pos_x='0', pos_y='0')
        yard = Yard([block], feasibility_settings=FeasibilitySettings(equipment_access=False),
                    heuristic_settings=HeuristicSettings(enable_delta_container_mass=False,
                        enable_equipment_distance=False, enable_size_cluster=False))
        incoming = make_container(container_size='20')

        def scores():
            ranked = yard.assignContainer(incoming).sorted_candidate_evaluations
            self.assertTrue(all(c.evaluation_score == c.slot_adjacency_multiplier for c in ranked))
            return [c.slot_adjacency_multiplier for c in sorted(ranked, key=lambda c: c.coordinates)]

        self.assertEqual(scores(), [1] * 7)
        yard.placeContainer(make_container(container_id='OLD', container_size='20', weight='3000'), ('A', 3, 0, 0), None)
        self.assertEqual(scores(), [0.25, 0.5, 1, 1, 1, 0.5, 0.25])
        self.assertEqual(yard.assignContainer(incoming).getBestCoordinate(), ('A', 2, 0, 0))
        yard.placeContainer(make_container(container_id='EDGE', container_size='20', weight='3000'), ('A', 0, 0, 0), None)
        self.assertEqual(scores(), [1, 1, 1, 1, 1, 0.5, 0.25])

    def test_forty_foot_uses_worse_gap_once_and_off_skips_scoring(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='2',
                     row_count='5', max_tier='1', pos_x='0', pos_y='0')
        for mode, expected in (('heuristic', 0.0625), ('off', 1)):
            yard = Yard([block], feasibility_settings=FeasibilitySettings(
                equipment_access=False, slot_adjacency_mode=mode),
                heuristic_settings=HeuristicSettings(hl_slot_adjacency=0.5))
            for slot, row in ((0, 2), (1, 3)):
                yard.getStack('A', row, slot).addContainer(make_container(container_size='20'), 0)
            ranked = yard.assignContainer(make_container(container_size='40')).sorted_candidate_evaluations
            candidate = next(c for c in ranked if c.coordinates == ('A', 0, 1, 0))
            self.assertEqual(candidate.slot_adjacency_multiplier, expected)
            yard.border_access_policies['A'] = BlockBorderAccessPolicy(above=False)
            ranked = yard.assignContainer(make_container(container_size='40')).sorted_candidate_evaluations
            candidate = next(c for c in ranked if c.coordinates == ('A', 0, 1, 0))
            self.assertEqual(candidate.slot_adjacency_multiplier, 1)

    def test_closed_row_borders_score_as_occupied_for_forty_foot_placements(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='2',
                     row_count='5', max_tier='1', pos_x='0', pos_y='0')
        for policy, expected in (
            (BlockBorderAccessPolicy(above=False), [1, 0.5, 0.25, 0.125, 0.0625]),
            (BlockBorderAccessPolicy(below=False), [0.0625, 0.125, 0.25, 0.5, 1]),
            (BlockBorderAccessPolicy(above=False, below=False), [1, 0.5, 0.25, 0.5, 1]),
            (BlockBorderAccessPolicy(left=False, right=False), [1] * 5),
        ):
            with self.subTest(policy=policy):
                yard = Yard([block], border_access_policies={'A': policy},
                            feasibility_settings=FeasibilitySettings(equipment_access=False))
                ranked = yard.assignContainer(make_container(container_size='40')).sorted_candidate_evaluations
                by_row = sorted(ranked, key=lambda candidate: candidate.coordinates)
                self.assertEqual([candidate.slot_adjacency_multiplier for candidate in by_row], expected)

    def test_slot_adjacency_filters_candidates_and_rechecks_on_placement(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='1',
                     row_count='5', max_tier='3', pos_x='0', pos_y='0')
        yard = Yard([block], feasibility_settings=FeasibilitySettings(
            equipment_access=False, slot_adjacency_mode='feasibility'))
        incoming = make_container(container_size='20')
        self.assertEqual(len(yard.assignContainer(incoming).getCoords()), 5)
        yard.placeContainer(make_container(container_id='OLD', container_size='20', weight='3000'),
                            ('A', 2, 0, 0), None)
        trace = {}
        result = yard.assignContainer(incoming, trace=trace)
        self.assertCountEqual(result.getCoords(), [('A', 1, 0, 0), ('A', 2, 0, 1), ('A', 3, 0, 0)])
        self.assertEqual(trace['rejections'], {'slot_adjacency_required': 2})
        with self.assertRaisesRegex(PlacementRejected, 'slot_adjacency_required'):
            yard.placeContainer(incoming, ('A', 0, 0, 0), None)
        yard.placeContainer(incoming, ('A', 1, 0, 0), None)
        self.assertIn(('A', 0, 0, 0), yard.assignContainer(
            make_container(container_id='NEXT', container_size='20')).getCoords())

    def test_closed_row_borders_allow_starts_at_the_edges_and_require_contiguous_growth(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='1',
                     row_count='5', max_tier='3', pos_x='0', pos_y='0')
        yard = Yard([block], border_access_policies={'A': BlockBorderAccessPolicy(above=False, below=False)},
                    feasibility_settings=FeasibilitySettings(equipment_access=False, slot_adjacency_mode='feasibility'))
        incoming = make_container(container_size='20')
        upper_edge = ('A', 0, 0, 0)
        lower_edge = ('A', 4, 0, 0)
        next_row = ('A', 1, 0, 0)
        self.assertCountEqual(yard.assignContainer(incoming).getCoords(), [upper_edge, lower_edge])
        with self.assertRaisesRegex(PlacementRejected, 'slot_adjacency_required'):
            yard.placeContainer(incoming, next_row, None)
        yard.placeContainer(make_container(container_id='EDGE', container_size='20'), upper_edge, None)
        self.assertCountEqual(yard.assignContainer(incoming).getCoords(), [('A', 0, 0, 1), next_row, lower_edge])

    def test_scan_order_breaks_ties_without_overriding_higher_scores(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='2',
                     row_count='2', max_tier='1', pos_x='0', pos_y='0')
        across = ('A', 0, 1, 0)
        down = ('A', 1, 0, 0)
        for mode, first, second in (('row_wise', across, down), ('slot_wise', down, across)):
            with self.subTest(mode=mode):
                yard = Yard([block], removed_slots_input=[('A', 0, 0), ('A', 1, 1)],
                            heuristic_settings=HeuristicSettings(scan_order=mode))
                container = make_container(container_size='20')
                for trace in (None, {}):
                    result = yard.assignContainer(container, trace=trace)
                    self.assertEqual(result.getCoords(), [first, second])

                yard.getBlockByID('A').setRTG(RTG('RTG', second[:3]))
                self.assertEqual(yard.assignContainer(container).getBestCoordinate(), second)

    def test_stacking_start_ranks_placements_independently_of_scan_order(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='3',
                     row_count='3', max_tier='1', pos_x='0', pos_y='0')
        container = make_container(container_size='20')
        for axis, order, winner, full, half in (
            ('row', 'slot_wise', ('A', 2, 0, 0), ('A', 2, 2, 0), ('A', 0, 2, 0)),
            ('slot', 'row_wise', ('A', 0, 2, 0), ('A', 2, 2, 0), ('A', 2, 0, 0)),
        ):
            with self.subTest(axis=axis):
                yard = Yard([block], heuristic_settings=HeuristicSettings(
                    scan_order=order,
                    enable_delta_container_mass=False, enable_equipment_distance=False, enable_size_cluster=False,
                ), stacking_start_by_block={'A': StackingStartPreference(axis, 3, enabled=True)})
                result = yard.assignContainer(container, trace={})
                candidates = {candidate.coordinates: candidate for candidate in result.sorted_candidate_evaluations}
                self.assertEqual(result.getBestCoordinate(), winner)
                self.assertEqual(candidates[full].stacking_start_multiplier, 1)
                self.assertEqual(candidates[half].stacking_start_multiplier, 0.5)
                self.assertEqual(candidates[half].evaluation_score, 0.5)

    def test_stacking_start_slot_uses_the_nearest_cell_of_a_40_foot_placement(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='4',
                     row_count='1', max_tier='1', pos_x='0', pos_y='0')
        yard = Yard([block], heuristic_settings=HeuristicSettings(
            enable_delta_container_mass=False, enable_equipment_distance=False, enable_size_cluster=False,
        ), stacking_start_by_block={'A': StackingStartPreference('slot', 3, enabled=True)})
        result = yard.assignContainer(make_container(container_size='40'))
        best, other = result.sorted_candidate_evaluations
        self.assertEqual(best.coordinates, ('A', 0, 3, 0))
        self.assertEqual(best.stacking_start_multiplier, 1)
        self.assertAlmostEqual(other.stacking_start_multiplier, 2 ** -0.5)

    def test_stacking_start_distance_pattern_scores_recovery_and_uses_nearest_40_foot_slot(self):
        block = dict(branch_id='B', block_id='A', block_code='A', slot_count='4',
                     row_count='1', max_tier='1', pos_x='0', pos_y='0')
        pattern = {"enabled": True, "intervals": [{"length": 1, "rate": 1}, {"length": 3, "rate": -1}]}
        yard = Yard([block], heuristic_settings=HeuristicSettings(
            enable_delta_container_mass=False, enable_equipment_distance=False, enable_size_cluster=False,
        ), stacking_start_by_block={'A': StackingStartPreference('slot', 1, enabled=True, distance_pattern=pattern)})
        twenty_foot = yard.assignContainer(make_container(container_size='20'))
        by_slot = {candidate.coordinates[2]: candidate.stacking_start_multiplier
                   for candidate in twenty_foot.sorted_candidate_evaluations}
        self.assertAlmostEqual(by_slot[2], 2 ** -1.5)
        self.assertEqual(by_slot[3], 0.5)
        forty_foot = yard.assignContainer(make_container(container_size='40'))
        by_slot = {candidate.coordinates[2]: candidate.stacking_start_multiplier
                   for candidate in forty_foot.sorted_candidate_evaluations}
        self.assertAlmostEqual(by_slot[3], 2 ** -1.5)

    def test_candidate_selection_applies_feasibility(self):
        yard = Yard(
            yard_blocks_input=[
                {
                    'branch_id': 'B',
                    'block_id': 'A',
                    'block_code': 'A',
                    'slot_count': '2',
                    'row_count': '1',
                    'max_tier': '5',
                    'pos_x': '0',
                    'pos_y': '0',
                }
            ]
        )

        # A positive parameter score lets feasible stacks become candidates.
        parameter = Mock()
        parameter.evaluate.return_value = 1.0
        yard.parameters['P'] = parameter

        for stack in yard.getBlockByID('A').getSlots()[0]:
            stack.addParameter(parameter)

        container = SimpleNamespace(getContSize=lambda: '40')
        score, _, coordinates = yard.findCoordsCandidates(container)

        # Slot 0 is an invalid anchor; slot 1 is a valid empty pair.
        self.assertEqual(score, 1.0)
        self.assertEqual(coordinates, [('A', 0, 1, 0)])

        # Removing the partner makes the remaining anchor infeasible.
        yard.getStack('A', 0, 0).makeVoid()
        score, _, coordinates = yard.findCoordsCandidates(container)

        self.assertEqual(score, 0)
        self.assertEqual(coordinates, [])

    def test_search_checks_stacks_with_overlapping_parameters_once(self):
        yard = Yard([dict(
            branch_id='B', block_id='A', block_code='A', slot_count='4',
            row_count='1', max_tier='1', pos_x='0', pos_y='0',
        )])
        for parameter_id, score in (('A', '4'), ('B', '3'), ('C', '2'), ('D', '1')):
            yard.parameters[parameter_id] = make_parameter(parameter_id=parameter_id, and_score=score)

        # Put Z first in scan order, followed by the full stacks W, X, and Y.
        for slot_index, (name, parameter_ids) in enumerate((('Z', 'D'), ('W', 'ABC'), ('X', 'AB'), ('Y', 'A'))):
            stack = yard.getStack('A', 0, slot_index)
            for parameter_id in parameter_ids:
                stack.addParameter(yard.parameters[parameter_id])
            if name != 'Z':
                stack.addContainer(make_container(container_id=name, container_size='20'), 0)

        incoming = make_container(container_size='20')
        evaluator = yard.feasibility
        for traced, expected_slots in ((False, [1, 2, 3, 0]), (True, [0, 1, 2, 3])):
            with self.subTest(traced=traced):
                trace = {} if traced else None
                with patch.object(evaluator, 'evaluate', wraps=evaluator.evaluate) as evaluate:
                    result = yard.assignContainer(incoming, trace=trace)

                self.assertIsNotNone(result)
                self.assertEqual(result.max_parameter_score, 1)
                self.assertEqual(result.getCoords(), [('A', 0, 0, 0)])
                self.assertEqual([call.args[3] for call in evaluate.call_args_list], expected_slots)
                if trace is not None:
                    self.assertEqual(trace['rejections'], {'stack_unavailable': 3})


class UnplannedStackSelectionTests(unittest.TestCase):
    def setUp(self):
        self.yard = Yard([dict(
            branch_id='B', block_id='A', block_code='A',
            slot_count='3', row_count='1', max_tier='1',
            pos_x='0', pos_y='0',
        )])
        self.container = SimpleNamespace(getContSize=lambda: '20')

    def add_parameter(self, slot_index, score):
        parameter = Mock()
        parameter.evaluate.return_value = score
        self.yard.parameters[str(parameter)] = parameter
        self.yard.getStack('A', 0, slot_index).addParameter(parameter)

    def test_unplanned_stacks_are_candidates_with_zero_score(self):
        score, _, coordinates = self.yard.findCoordsCandidates(self.container)
        self.assertEqual(score, 0)
        self.assertEqual(coordinates, [('A', 0, slot_index, 0) for slot_index in range(3)])

    def test_zero_scoring_parameterized_stacks_are_excluded(self):
        self.add_parameter(1, 0)
        score, _, coordinates = self.yard.findCoordsCandidates(self.container)
        self.assertEqual(score, 0)
        self.assertEqual(coordinates, [('A', 0, 0, 0), ('A', 0, 2, 0)])

    def test_positive_feasible_score_supersedes_unplanned_stacks_in_either_order(self):
        self.add_parameter(1, 2)
        score, _, coordinates = self.yard.findCoordsCandidates(self.container)
        self.assertEqual(score, 2)
        # Unplanned slots before and after the positive candidate are excluded.
        self.assertEqual(coordinates, [('A', 0, 1, 0)])

    def test_infeasible_positive_match_does_not_prevent_zero_score_fallback(self):
        self.add_parameter(1, 2)
        self.yard.getStack('A', 0, 1).addContainer(self.container, 0)
        self.yard.getStack('A', 0, 2).makeVoid()
        score, parameter_scores, coordinates = self.yard.findCoordsCandidates(self.container)
        self.assertEqual(max(parameter_scores.values()), 2)
        self.assertEqual(score, 0)
        self.assertEqual(coordinates, [('A', 0, 0, 0)])

    def test_search_checks_all_top_score_ties_and_skips_lower_scores(self):
        self.add_parameter(0, 2)
        self.add_parameter(1, 1)
        self.add_parameter(2, 2)
        evaluator = self.yard.feasibility
        with patch.object(evaluator, 'evaluate', wraps=evaluator.evaluate) as evaluate:
            score, _, coordinates = self.yard.findCoordsCandidates(self.container)

        self.assertEqual(score, 2)
        self.assertEqual(coordinates, [('A', 0, 0, 0), ('A', 0, 2, 0)])
        self.assertEqual([call.args[3] for call in evaluate.call_args_list], [0, 2])

    def test_search_falls_back_to_next_positive_score_before_unplanned_stacks(self):
        self.add_parameter(1, 3)
        self.add_parameter(2, 5)
        self.yard.getStack('A', 0, 2).addContainer(self.container, 0)
        evaluator = self.yard.feasibility
        with patch.object(evaluator, 'evaluate', wraps=evaluator.evaluate) as evaluate:
            score, _, coordinates = self.yard.findCoordsCandidates(self.container)

        self.assertEqual(score, 3)
        self.assertEqual(coordinates, [('A', 0, 1, 0)])
        self.assertEqual([call.args[3] for call in evaluate.call_args_list], [2, 1])

    def test_trace_checks_lower_scores_and_preserves_winning_access_results(self):
        self.add_parameter(0, 2)
        self.add_parameter(1, 1)
        self.add_parameter(2, 2)
        self.yard.getStack('A', 0, 1).makeVoid()
        access = {}
        expected = self.yard.findCoordsCandidates(self.container, equipment_access_results=access)
        traced_access = {}
        rejections = {}
        evaluator = self.yard.feasibility
        with patch.object(evaluator, 'evaluate', wraps=evaluator.evaluate) as evaluate:
            actual = self.yard.findCoordsCandidates(
                self.container, rejection_counts=rejections, equipment_access_results=traced_access,
            )

        self.assertEqual(actual, expected)
        self.assertEqual(traced_access, access)
        self.assertEqual(rejections, {'stack_unavailable': 1})
        self.assertEqual([call.args[3] for call in evaluate.call_args_list], [0, 1, 2])


class FortyFootParameterSelectionTests(unittest.TestCase):
    def make_yard(self, slot_parameters):
        yard = Yard([dict(
            branch_id='B', block_id='A', block_code='A', slot_count=str(len(slot_parameters)),
            row_count='1', max_tier='2', pos_x='0', pos_y='0',
        )])
        parameters = {
            'P1': make_parameter(parameter_id='P1', and_score='30'),
            'P2': make_parameter(parameter_id='P2', and_score='20'),
            'P3': make_parameter(parameter_id='P3', and_score='4'),
            'P4': make_parameter(parameter_id='P4', principal='OTHER', and_score='40'),
        }
        for slot, parameter_ids in enumerate(slot_parameters):
            for parameter_id in parameter_ids:
                parameter = parameters[parameter_id]
                yard.parameters[parameter_id] = parameter
                yard.getStack('A', 0, slot).addParameter(parameter)
        return yard

    def test_ranking_uses_only_shared_parameters_and_keeps_unplanned_fallback(self):
        yard = self.make_yard([('P1',), ('P2',), ('P1', 'P3'), ('P2', 'P3'), (), ()])
        incoming = make_container()
        for trace in (None, {}):
            result = yard.assignContainer(incoming, trace=trace)
            self.assertEqual(result.max_parameter_score, 4)
            self.assertEqual(result.getCoords(), [('A', 0, 3, 0)])
            self.assertEqual(result.getStrParameters(), [['P3']])

        yard.placeContainerWithAssignResult(result)
        manual = make_container(container_id='MANUAL')
        yard.placeContainerManually(manual, PlacementProposal('A', 0, 3, 1, '40'))
        self.assertIs(yard.getStack('A', 0, 2).getContainer(1), manual)
        fallback = yard.assignContainer(make_container(container_id='NEXT'), trace={})
        self.assertEqual(fallback.max_parameter_score, 0)
        self.assertEqual(fallback.getCoords(), [('A', 0, 5, 0)])

    def test_no_positive_shared_parameter_rejects_all_placement_paths(self):
        proposal = PlacementProposal('A', 0, 1, 0, '40')
        for slot_parameters in (
            [('P1',), ('P2',)],
            [('P1',), ()],
            [(), ('P1',)],
            [('P1', 'P4'), ('P2', 'P4')],
        ):
            with self.subTest(slot_parameters=slot_parameters):
                yard = self.make_yard(slot_parameters)
                incoming = make_container()
                for trace in (None, {}):
                    self.assertIsNone(yard.assignContainer(incoming, trace=trace))
                for place, args in (
                    (yard.addContainerByCoords, (proposal.coordinates,)),
                    (yard.placeContainer, (proposal.coordinates, None)),
                    (yard.placeContainerManually, (proposal,)),
                ):
                    with self.assertRaisesRegex(PlacementRejected, 'matching parameter assigned to both stacks'):
                        place(incoming, *args)
                self.assertNotIn(incoming.getId(), yard.containers)
                self.assertTrue(all(yard.getStack('A', 0, slot).isTierEmpty(0) for slot in (0, 1)))


class AnomalousStackSelectionTests(unittest.TestCase):
    def make_yard(self, container_size='20', *, slots=4, tiers=3, floating=True, settings=None, heuristic=None):
        record = dict(
            container_id='FLOATING', principal='', container_condition='',
            container_fill='', container_size=container_size, container_grade='',
            pol='', pod='', vessel='', voyage='', weight='', move_time='',
            branch_id='BR', block_code='A', row_no='1',
            slot_no='2' if container_size == '40' else '1', tier_no='3',
        )
        yard = Yard(
            yard_blocks_input=[dict(
                branch_id='BR', block_id='A', block_code='A',
                row_count='1', slot_count=str(slots), max_tier=str(tiers),
                pos_x='0', pos_y='0',
            )],
            containers_input=[record] if floating else [],
            equipment_input=[dict(equipment_code='L', equipment_type='SL')],
            equipment_locations_input={'L': ('BR', 'A', 0, 0)},
            feasibility_settings=settings,
            heuristic_settings=heuristic,
        )
        incoming = Container(**(record | {
            'container_id': 'NEW', 'branch_id': '', 'block_code': '',
            'row_no': '', 'slot_no': '', 'tier_no': '',
        }))
        return yard, incoming, record

    def test_pyramid_modes_reject_penalize_or_ignore_the_same_placement(self):
        for size, unsafe_slot, safe_slot in (('20', 1, 0), ('40', 1, 3)):
            for mode in ('feasibility', 'heuristic', 'off'):
                with self.subTest(size=size, mode=mode):
                    yard, incoming, record = self.make_yard(
                        size, floating=False,
                        settings=FeasibilitySettings(stacking_safety_mode=mode, equipment_access=False),
                        heuristic=HeuristicSettings(
                            enable_delta_container_mass=False, enable_equipment_distance=False,
                            enable_size_cluster=False, unsafe_stacking_multiplier=0.2,
                        ),
                    )
                    for tier in ('1', '2'):
                        yard.addContainerInput(Container(**(record | {
                            'container_id': f'SUPPORT-{tier}', 'tier_no': tier, 'slot_no': '2',
                        })))
                    unsafe = ('A', 0, unsafe_slot, 2)
                    safe = ('A', 0, safe_slot, 0)
                    trace = {}
                    result = yard.assignContainer(incoming, trace=trace)
                    scores = {candidate.coordinates: candidate for candidate in result.sorted_candidate_evaluations}
                    # A one-tier gap is halfway through the default scoring range.
                    safe_factor = 0.6 if mode == 'heuristic' else 1.0
                    self.assertAlmostEqual(scores[safe].stacking_safety_multiplier, safe_factor)
                    if mode == 'feasibility':
                        self.assertNotIn(unsafe, scores)
                        self.assertEqual(trace['rejections']['unsafe_stacking'], 1)
                        with self.assertRaisesRegex(PlacementRejected, 'unsafe_stacking'):
                            yard.addContainerByCoords(incoming, unsafe)
                    else:
                        factor = 0.2 if mode == 'heuristic' else 1.0
                        self.assertEqual(scores[unsafe].stacking_safety_multiplier, factor)
                        self.assertEqual(scores[unsafe].evaluation_score, factor)
                        if mode == 'heuristic':
                            self.assertLess(result.getCoords().index(safe), result.getCoords().index(unsafe))
                        yard.addContainerByCoords(incoming, unsafe)
                        self.assertIs(yard.getStack(*unsafe[:3]).getContainer(2), incoming)

    def test_configured_pyramid_maxima_affects_rejection_scoring_and_placement(self):
        for size, slot in (('20', 1), ('40', 1)):
            for maxima in (1, 2, 3):
                for mode in ('feasibility', 'heuristic', 'off'):
                    with self.subTest(size=size, maxima=maxima, mode=mode):
                        yard, incoming, record = self.make_yard(
                            size, floating=False,
                            settings=FeasibilitySettings(
                                stacking_safety_mode=mode, stacking_safety_maxima=maxima,
                                equipment_access=False,
                            ),
                            heuristic=HeuristicSettings(
                                enable_delta_container_mass=False, enable_equipment_distance=False,
                                enable_size_cluster=False, unsafe_stacking_multiplier=0.2,
                            ),
                        )
                        for tier in ('1', '2'):
                            yard.addContainerInput(Container(**(record | {
                                'container_id': f'SUPPORT-{tier}', 'tier_no': tier, 'slot_no': '2',
                            })))
                        coordinate = ('A', 0, slot, 2)
                        result = yard.assignContainer(incoming)
                        scores = {candidate.coordinates: candidate for candidate in result.sorted_candidate_evaluations}
                        if mode == 'feasibility' and maxima <= 2:
                            self.assertNotIn(coordinate, scores)
                            with self.assertRaisesRegex(PlacementRejected, 'unsafe_stacking'):
                                yard.addContainerByCoords(incoming, coordinate)
                        else:
                            expected = 0.2 if mode == 'heuristic' else 1.0
                            self.assertEqual(scores[coordinate].stacking_safety_multiplier, expected)
                            self.assertEqual(scores[coordinate].evaluation_score, expected)
                            yard.addContainerByCoords(incoming, coordinate)
                            self.assertIs(yard.getStack(*coordinate[:3]).getContainer(2), incoming)

    def test_stack_capacity_modes_with_equipment_access_and_paired_placement(self):
        for size, anchor in (('20', 0), ('40', 1)):
            for mode in ('feasibility', 'heuristic', 'off'):
                with self.subTest(size=size, mode=mode):
                    yard, incoming, record = self.make_yard(
                        size, slots=2, tiers=1, floating=False,
                        settings=FeasibilitySettings(
                            stack_capacity_mode=mode, stacking_safety=False,
                        ),
                        heuristic=HeuristicSettings(
                            enable_delta_container_mass=False, enable_equipment_distance=False,
                            enable_size_cluster=False, overcapacity_tier_multiplier=0.5,
                        ),
                    )
                    yard.addContainerInput(Container(**(record | {'tier_no': '1'})))
                    stack = yard.getStack('A', 0, anchor)
                    coordinates = ('A', 0, anchor, 1)
                    result = yard.assignContainer(incoming)
                    context = yard.feasibility.prepare_access_context(yard.getBlockByID('A'))
                    self.assertEqual(any(location.slot_index == anchor and location.container_size == size
                                         for location in context.receiving_locations), mode != 'feasibility')
                    self.assertEqual(stack.occupancy(), 1)
                    if mode == 'feasibility':
                        self.assertNotIn(coordinates, result.getCoords() if result else [])
                        with self.assertRaises(PlacementRejected):
                            yard.placeContainer(incoming, coordinates, yard.master_loaders[0])
                        continue

                    candidates = {candidate.coordinates: candidate for candidate in result.sorted_candidate_evaluations}
                    self.assertEqual(candidates[coordinates].evaluation_score, 0.5 if mode == 'heuristic' else 1)
                    if size == '20' and mode == 'heuristic':
                        self.assertEqual(result.getBestCoordinate(), ('A', 0, 1, 0))
                    yard.placeContainer(incoming, coordinates, yard.master_loaders[0])
                    self.assertEqual(stack.getMaxTier(), 1)
                    self.assertEqual(stack.occupancy(), 2)
                    if size == '40':
                        self.assertIs(yard.getStack('A', 0, 0).getContainer(1), incoming)
                    next_container = Container(**(record | {'container_id': 'NEXT'}))
                    next_result = yard.assignContainer(next_container)
                    next_candidate = next(candidate for candidate in next_result.sorted_candidate_evaluations
                                          if candidate.coordinates == ('A', 0, anchor, 2))
                    self.assertEqual(next_candidate.capacity_multiplier, 0.25 if mode == 'heuristic' else 1)

    def test_heavy_containers_prefer_or_require_the_ground_tier(self):
        for size, occupied_slot, empty_slot, threshold in (('20', 0, 1, 24000), ('40', 1, 3, 28000)):
            for mode in ('off', 'heuristic', 'feasibility'):
                with self.subTest(size=size, mode=mode):
                    yard, _, record = self.make_yard(
                        size, floating=False, settings=FeasibilitySettings(
                            stacking_safety=False, equipment_access=False, heavy_container_start_mode=mode,
                        ),
                        heuristic=HeuristicSettings(
                            enable_delta_container_mass=False, enable_equipment_distance=False,
                            enable_size_cluster=False, heavy_container_penalty_multiplier=0.4,
                        ),
                    )
                    yard.addContainerInput(Container(**(record | {'tier_no': '1'})))
                    on_stack = ('A', 0, occupied_slot, 1)
                    on_ground = ('A', 0, empty_slot, 0)
                    trace = {}
                    incoming = Container(**(record | {'container_id': 'HEAVY', 'weight': str(threshold)}))
                    result = yard.assignContainer(incoming, trace=trace)
                    candidates = {candidate.coordinates: candidate for candidate in result.sorted_candidate_evaluations}
                    self.assertEqual(candidates[on_ground].heavy_container_multiplier, 1)
                    self.assertEqual(candidates[on_ground].evaluation_score, 1)
                    if mode == 'feasibility':
                        reason = 'heavy_container_requires_new_stack'
                        self.assertNotIn(on_stack, candidates)
                        self.assertEqual(trace['rejections'][reason], 1)
                        with self.assertRaisesRegex(PlacementRejected, reason):
                            yard.addContainerByCoords(incoming, on_stack)
                    else:
                        expected = 0.4 if mode == 'heuristic' else 1
                        self.assertEqual(candidates[on_stack].heavy_container_multiplier, expected)
                        self.assertEqual(candidates[on_stack].evaluation_score, expected)
                        if mode == 'heuristic':
                            self.assertLess(result.getCoords().index(on_ground), result.getCoords().index(on_stack))

                    for weight in (str(threshold - 1), ''):
                        lighter = Container(**(record | {'container_id': 'OTHER', 'weight': weight}))
                        lighter_result = yard.assignContainer(lighter)
                        candidate = next(item for item in lighter_result.sorted_candidate_evaluations
                                         if item.coordinates == on_stack)
                        self.assertEqual(candidate.heavy_container_multiplier, 1)

    @staticmethod
    def snapshot(yard):
        return (
            dict(yard.containers),
            tuple((container, container.getCoordsStrTuple())
                  for container in yard.containers.values()),
            tuple((stack.getMode(), tuple(stack.getContainers()),
                   tuple(stack.getParameters()))
                  for block in yard.blocks_by_id.values()
                  for row in block.getSlots() for stack in row),
            tuple((loader, loader.getCoords()) for loader in yard.master_loaders),
            tuple(yard.bad_data.getAnomalousStacks()),
            tuple(yard.bad_data.stacks_with_dummy_containers),
            yard.bad_data.getImportErrors(),
        )

    def test_assignment_uses_valid_alternative_when_repaired_footprint_is_full(self):
        for container_size in ('20', '40'):
            with self.subTest(container_size=container_size):
                yard, incoming, _ = self.make_yard(container_size)
                yard.fillDummyContainer()
                yard.anomalyCheck()
                before = self.snapshot(yard)
                floating = yard.containers['FLOATING']
                floating_coords = floating.getCoordsStrTuple()
                self.assertEqual(yard.bad_data.getTotalAnomalousStacks(), 0)

                result = yard.assignContainer(incoming)

                self.assertIsNotNone(result)
                slot_index = 3 if container_size == '40' else 1
                self.assertEqual(result.getBestCoordinate(), ('A', 0, slot_index, 0))
                self.assertEqual(self.snapshot(yard), before)
                yard.placeContainerWithAssignResult(result)
                self.assertIs(yard.containers['NEW'], incoming)
                self.assertEqual(floating.getCoordsStrTuple(), floating_coords)
                for slot in ((0, 1) if container_size == '40' else (0,)):
                    self.assertIs(yard.getStack('A', 0, slot).getContainer(2), floating)

    def test_anomaly_rescan_refreshes_the_report(self):
        yard, _, record = self.make_yard('40', floating=False)
        yard.addContainerInput(Container(**record))
        yard.anomalyCheck()
        initial = yard.bad_data.getAnomalousStacks().copy()
        self.assertEqual(len(initial), 2)

        yard.anomalyCheck()
        self.assertEqual(yard.bad_data.getAnomalousStacks(), initial)

        for tier in ('1', '2'):
            yard.addContainerInput(Container(**(record | {
                'container_id': f'SUPPORT-{tier}', 'tier_no': tier,
            })))
        yard.anomalyCheck()
        self.assertEqual(yard.bad_data.getAnomalousStacks(), [])

    def test_full_repaired_high_scoring_stack_does_not_exclude_valid_lower_score(self):
        yard, incoming, _ = self.make_yard()
        yard.fillDummyContainer()
        for slot_index, score in ((0, 10), (1, 1)):
            parameter = Mock()
            parameter.getId.return_value = f'P{slot_index}'
            parameter.evaluate.return_value = score
            yard.parameters[parameter.getId()] = parameter
            yard.getStack('A', 0, slot_index).addParameter(parameter)

        result = yard.assign_and_place(incoming)

        self.assertIsNotNone(result)
        self.assertEqual(result.max_parameter_score, 1)
        self.assertEqual(result.getBestCoordinate(), ('A', 0, 1, 0))
        self.assertIs(yard.containers['NEW'], incoming)

    def test_full_repaired_yard_returns_no_assignment_without_mutation(self):
        for container_size, slots in (('20', 1), ('40', 2)):
            with self.subTest(container_size=container_size):
                yard, incoming, _ = self.make_yard(container_size, slots=slots)
                yard.fillDummyContainer()
                before = self.snapshot(yard)

                self.assertIsNone(yard.assign_and_place(incoming))

                self.assertEqual(self.snapshot(yard), before)
                self.assertEqual(yard.bad_data.getIncompleteInboundContainers(), [])

    def test_direct_placement_rejects_unrepaired_anomalies_with_optional_rules_disabled(self):
        settings = FeasibilitySettings(stacking_safety=False, equipment_access=False)
        for container_size in ('20', '40'):
            with self.subTest(container_size=container_size):
                yard, incoming, record = self.make_yard(container_size, floating=False, settings=settings)
                yard.addContainerInput(Container(**record))
                coordinates = ('A', 0, 1 if container_size == '40' else 0, 0)
                before = self.snapshot(yard)
                incoming_coords = incoming.getCoordsStrTuple()
                for action in (
                    lambda: yard.addContainerByCoords(incoming, coordinates),
                    lambda: yard.placeContainer(incoming, coordinates, yard.master_loaders[0]),
                ):
                    with self.assertRaisesRegex(PlacementRejected, 'anomalous_stack'):
                        action()
                    self.assertEqual(self.snapshot(yard), before)
                    self.assertEqual(incoming.getCoordsStrTuple(), incoming_coords)

    def test_commit_rechecks_new_anomaly_even_when_next_available_tier_is_unchanged(self):
        for container_size in ('20', '40'):
            with self.subTest(container_size=container_size):
                yard, incoming, record = self.make_yard(container_size, floating=False)
                result = yard.assignContainer(incoming)
                self.assertIsNotNone(result)
                self.assertEqual(result.getBestCoordinate()[3], 0)
                yard.addContainerInput(Container(**record))
                self.assertEqual(yard.getStack(*result.getBestCoordinate()[:3]).availableTierInt(), 0)
                before = self.snapshot(yard)

                with self.assertRaisesRegex(PlacementRejected, 'anomalous_stack'):
                    yard.placeContainerWithAssignResult(result)

                self.assertEqual(self.snapshot(yard), before)

    def test_assignment_above_repaired_tiers_preserves_dummies(self):
        settings = FeasibilitySettings(stacking_safety=False, equipment_access_mode='feasibility')
        for size, slot_count in (('20', 1), ('40', 2)):
            with self.subTest(size=size):
                yard, incoming, _ = self.make_yard(size, slots=slot_count, tiers=4, settings=settings)
                yard.fillDummyContainer()
                block = yard.getBlockByID('A')
                stacks = block.getSlots()[0]
                dummy = stacks[0].getContainer(0)
                for stack in stacks:
                    self.assertIs(stack.getContainer(0), dummy)
                    self.assertEqual(stack.getDummyTiers(), [0, 1])
                    self.assertEqual(stack.getMode(), size)
                    self.assertEqual(stack.occupancy(), 3)
                context = yard.feasibility.prepare_access_context(block)
                self.assertIn((0, slot_count - 1, size), {
                    (location.row_index, location.slot_index, location.container_size)
                    for location in context.accessible_occupied_locations
                })
                before = self.snapshot(yard)
                yard.fillDummyContainer()
                self.assertEqual(self.snapshot(yard), before)

                dummy_coords = ('A', 0, slot_count - 1, 0)
                with self.assertRaises(PlacementRejected):
                    yard.addContainerByCoords(incoming, dummy_coords)
                with self.assertRaises(PlacementRejected):
                    yard.placeContainer(incoming, dummy_coords, yard.master_loaders[0])
                self.assertEqual(self.snapshot(yard), before)

                result = yard.assign_and_place(incoming)
                self.assertEqual(result.getBestCoordinate(), ('A', 0, slot_count - 1, 3))
                self.assertEqual(set(yard.containers), {'FLOATING', 'NEW'})
                for stack in stacks:
                    self.assertIs(stack.getContainer(3), incoming)
                    self.assertIs(stack.getContainer(0), dummy)
                    self.assertEqual(stack.getDummyTiers(), [0, 1])

    def test_existing_data_correction_replaces_dummy_in_both_slots(self):
        yard, _, record = self.make_yard('40', slots=2)
        yard.fillDummyContainer()
        stacks = yard.getBlockByID('A').getSlots()[0]
        before = self.snapshot(yard)
        yard.addContainerInput(Container(**(record | {
            'container_id': 'WRONG-SIZE', 'container_size': '20', 'tier_no': '1',
        })))
        self.assertEqual(self.snapshot(yard)[:-1], before[:-1])
        self.assertEqual(yard.bad_data.getTotalContainerCoordsInvalid(), 1)

        for tier in ('1', '2'):
            real = Container(**(record | {'container_id': f'FOUND-{tier}', 'tier_no': tier}))
            yard.addContainerInput(real)
            for stack in stacks:
                self.assertIs(stack.getContainer(int(tier) - 1), real)
            self.assertIs(yard.containers[real.getId()], real)
            expected = stacks if tier == '1' else []
            self.assertEqual(yard.bad_data.stacks_with_dummy_containers, expected)
        self.assertEqual(yard.bad_data.getTotalOverlapping(), 0)

    def test_repair_fills_an_internal_gap_and_leaves_open_tiers_above_it(self):
        yard, _, record = self.make_yard(slots=1, tiers=4, floating=False)
        base = Container(**(record | {'container_id': 'BASE', 'tier_no': '1'}))
        top = Container(**record)
        yard.addContainerInput(base)
        yard.addContainerInput(top)
        stack = yard.getStack('A', 0, 0)

        yard.fillDummyContainer()
        self.assertIsNone(stack.getContainer(1))

        yard.anomalyCheck()
        self.assertEqual(yard.bad_data.getAnomalousStacks(), [stack])
        self.assertIsNone(stack.getContainer(1))

        yard.fillDummyContainer()
        self.assertEqual(stack.getDummyTiers(), [1])
        self.assertIs(stack.getContainer(0), base)
        self.assertIs(stack.getContainer(2), top)
        self.assertEqual(stack.availableTierInt(), 3)
        self.assertEqual(yard.bad_data.getAnomalousStacks(), [stack])

        yard.anomalyCheck()
        self.assertEqual(yard.bad_data.getAnomalousStacks(), [])
        self.assertEqual(yard.bad_data.stacks_with_dummy_containers, [stack])

    def test_repair_leaves_an_inconsistent_forty_foot_footprint_unrepaired(self):
        yard, _, record = self.make_yard('40', slots=2, floating=False)
        yard.addContainerInput(Container(**record))
        yard.getStack('A', 0, 0).removeContainer(2)
        yard.anomalyCheck()
        before = self.snapshot(yard)

        yard.fillDummyContainer()

        self.assertEqual(self.snapshot(yard), before)
        self.assertEqual(yard.bad_data.getTotalAnomalousStacks(), 1)

    def test_every_returned_candidate_passes_the_same_placement_validation(self):
        for container_size in ('20', '40'):
            with self.subTest(container_size=container_size):
                yard, incoming, _ = self.make_yard(container_size)
                result = yard.assignContainer(incoming)
                self.assertIsNotNone(result)
                before = self.snapshot(yard)
                for candidate in result.sorted_candidate_evaluations:
                    validated = yard.bad_data.validateInboundPlacement(
                        incoming, candidate.coordinates, candidate.equipment,
                        blocks_by_id=yard.blocks_by_id,
                        registered_containers=yard.containers,
                        master_loaders=yard.master_loaders,
                        feasibility=yard.feasibility,
                        border_policies=yard.border_access_policies,
                    )
                    self.assertEqual(validated.proposal.coordinates, candidate.coordinates)
                self.assertEqual(self.snapshot(yard), before)


if __name__ == '__main__':
    unittest.main()
