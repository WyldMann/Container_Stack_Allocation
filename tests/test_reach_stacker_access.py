import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from entities import Container, Yard
from entities.bad_yard_data import PlacementRejected
from entities.equipment import Loader, RTG
from entities.feasibility import PlacementProposal
from entities.feasibility.equipment_access import BlockBorderAccessPolicy, ReceivingLocation
from entities.feasibility.placement_feasibility import RejectionReason
from tests.equipment_access_reference import ReferencePlacementFeasibility


class ReachStackerAccessIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.yard = Yard([
            dict(branch_id='BR', block_id=block_id, block_code=block_id,
                 slot_count='4', row_count='3', max_tier='3', pos_x=str(index * 10), pos_y='0')
            for index, block_id in enumerate(('A', 'B'))
        ])
        self.block = self.yard.getBlockByID('A')
        self.yard.feasibility.settings = replace(
            self.yard.feasibility.settings, preserve_future_access=False,
            ignore_stacks_without_legal_next_tier=True,
            reach_stacker_20ft_side_access=True,
        )
        for block in self.yard.blocks_by_id.values():
            for row, stacks in enumerate(block.getSlots()):
                for slot in range(len(stacks)):
                    self.set_stack(block, row, slot, 3)
        self.block.getStack(1, 0).makeVoid()
        self.set_stack(self.block, 1, 1, 0)
        self.incoming = Container(
            container_id='NEW', principal='', container_condition='', container_fill='',
            container_size='20', container_grade='', pol='', pod='', vessel='',
            voyage='', weight='', move_time='',
        )

    @staticmethod
    def set_stack(block, row, slot, count):
        stack = block.getStack(row, slot)
        stack.containers = [None] * stack.getMaxTier()
        stack.setMode('0')
        for tier in range(count):
            stack.addContainer(SimpleNamespace(getContSize=lambda: '20', getWeight=lambda: None), tier)

    def register(self, code, equipment_type, block_id='A', row=0, slot=3):
        self.yard.inputEquipment(
            [dict(equipment_code=code, equipment_type=equipment_type)],
            {code: ('BR', block_id, row, slot)},
        )
        return self.yard.master_loaders[-1]

    def test_import_retains_rs_capability_without_granting_it_to_sl_or_legacy_loaders(self):
        rs = self.register('RS1', ' rs ')
        sl = self.register('SL1', 'SL')
        self.assertEqual(rs.equipment_type, 'RS')
        self.assertTrue(rs.twenty_foot_side_access)
        self.assertFalse(sl.twenty_foot_side_access)
        self.assertFalse(Loader('LEGACY', ('A', 0, 0)).twenty_foot_side_access)

    def test_side_only_destination_rejects_sl_and_accepts_rs_at_commit(self):
        sl = self.register('SL1', 'SL', row=1, slot=1)
        rs = self.register('RS1', 'RS')
        coordinate = ('A', 1, 1, 0)
        with self.assertRaisesRegex(PlacementRejected, 'destination_inaccessible'):
            self.yard.placeContainer(self.incoming, coordinate, sl)
        self.assertEqual(sl.getCoords(), ('A', 1, 1))
        self.assertNotIn('NEW', self.yard.containers)
        self.yard.placeContainer(self.incoming, coordinate, rs)
        self.assertIs(self.block.getStack(1, 1).getContainer(0), self.incoming)
        self.assertEqual(rs.getCoords(), ('A', 1, 1))

    def test_assignment_selects_remote_rs_instead_of_nearer_local_sl(self):
        sl = self.register('SL1', 'SL', row=1, slot=1)
        rs = self.register('RS1', 'RS', block_id='B')
        result = self.yard.assign_and_place(self.incoming)
        self.assertEqual(result.getBestCoordinate(), ('A', 1, 1, 0))
        self.assertIs(result.getBestEquipment(), rs)
        self.assertTrue(result.getBestCandidate().equipment_access.destination_accessible)
        self.assertEqual(result.getBestCandidate().distance, float('inf'))
        self.assertEqual(sl.getCoords(), ('A', 1, 1))
        self.assertEqual(rs.getCoords(), ('A', 1, 1))
        self.assertNotIn(rs, self.yard.getBlockByID('B').getLoaders())
        self.assertIn(rs, self.block.getLoaders())

    def test_disabling_rs_side_access_applies_to_search_commit_and_manual_equipment(self):
        rs = self.register('RS1', 'RS', block_id='B')
        proposal = PlacementProposal('A', 1, 1, 0, '20')
        self.assertIs(self.yard.assignContainer(self.incoming).getBestEquipment(), rs)
        self.assertEqual(self.yard.manualPlacementEquipment(proposal), [rs])

        self.yard.feasibility.settings = replace(
            self.yard.feasibility.settings, reach_stacker_20ft_side_access=False,
        )
        self.assertIsNone(self.yard.assignContainer(self.incoming))
        self.assertEqual(self.yard.manualPlacementEquipment(proposal), [])
        with self.assertRaisesRegex(PlacementRejected, 'destination_inaccessible'):
            self.yard.addContainerByCoords(self.incoming, proposal.coordinates)
        with self.assertRaisesRegex(PlacementRejected, 'destination_inaccessible'):
            self.yard.placeContainer(self.incoming, proposal.coordinates, rs)
        with self.assertRaisesRegex(PlacementRejected, 'cannot reach the selected stack'):
            self.yard.placeContainerManually(self.incoming, proposal, rs)

        self.set_stack(self.block, 0, 1, 0)
        self.assertEqual(self.yard.manualPlacementEquipment(proposal), [rs])
        self.yard.placeContainer(self.incoming, proposal.coordinates, rs)
        self.assertIs(self.block.getStack(1, 1).getContainer(0), self.incoming)

    def test_rs_selection_honors_destination_modes(self):
        sl = self.register('SL1', 'SL', row=1, slot=1)
        rs = self.register('RS1', 'RS', block_id='B')
        for mode, expected in (('feasibility', rs), ('heuristic', rs), ('off', sl)):
            with self.subTest(mode=mode):
                self.yard.feasibility.settings = replace(
                    self.yard.feasibility.settings, destination_access_mode=mode,
                )
                result = self.yard.assignContainer(self.incoming)
                self.assertIs(result.getBestEquipment(), expected)

    def test_rs_access_obeys_closed_borders_during_search_and_commit(self):
        rs = self.register('RS1', 'RS')
        self.yard.border_access_policies['A'] = BlockBorderAccessPolicy(left=False)
        self.assertIsNone(self.yard.assignContainer(self.incoming))
        with self.assertRaisesRegex(PlacementRejected, 'destination_inaccessible'):
            self.yard.placeContainer(self.incoming, ('A', 1, 1, 0), rs)

    def test_explicit_rs_and_sl_are_checked_even_when_block_has_rtg(self):
        sl = self.register('SL1', 'SL')
        rs = self.register('RS1', 'RS')
        rtg = RTG('RTG1', ('A', 0, 0))
        self.block.setRTG(rtg)
        self.assertIs(self.yard.assignContainer(self.incoming).getBestEquipment(), rtg)
        with self.assertRaisesRegex(PlacementRejected, 'destination_inaccessible'):
            self.yard.placeContainer(self.incoming, ('A', 1, 1, 0), sl)
        self.yard.placeContainer(self.incoming, ('A', 1, 1, 0), rs)

    def test_forced_loader_controls_destination_access_and_placement_in_rtg_block(self):
        sl = self.register('SL1', 'SL')
        rs = self.register('RS1', 'RS', block_id='B')
        self.block.setRTG(RTG('RTG1', ('A', 0, 0)))

        trace = {}
        self.assertIsNone(self.yard.assignContainer(self.incoming, forced_equipment_code='SL1', trace=trace))
        self.assertEqual(trace['rejections']['destination_inaccessible'], 1)
        self.assertNotIn('NEW', self.yard.containers)

        result = self.yard.assign_and_place(self.incoming, forced_equipment_code='RS1')
        self.assertEqual(result.getBestCoordinate(), ('A', 1, 1, 0))
        self.assertIs(result.getBestEquipment(), rs)
        self.assertTrue(result.getBestCandidate().equipment_access.destination_accessible)
        self.assertEqual(result.getBestCandidate().distance, float('inf'))
        self.assertIs(self.block.getStack(1, 1).getContainer(0), self.incoming)
        self.assertEqual(sl.getCoords(), ('A', 0, 3))
        self.assertEqual(rs.getCoords(), ('A', 1, 1))

    def test_removing_rs_refreshes_access_and_invalidates_assignment(self):
        self.register('SL1', 'SL')
        rs = self.register('RS1', 'RS', block_id='B')
        result = self.yard.assignContainer(self.incoming)
        self.assertIs(result.getBestEquipment(), rs)
        self.yard.master_loaders.remove(rs)
        self.yard.getBlockByID('B').removeLoader(rs)
        self.assertIsNone(self.yard.assignContainer(self.incoming))
        with self.assertRaises(PlacementRejected):
            self.yard.placeContainerWithAssignResult(result)
        self.assertNotIn('NEW', self.yard.containers)

    def test_rs_fleet_protects_sole_lateral_approach_during_sl_placement(self):
        sl = self.register('SL1', 'SL')
        self.register('RS1', 'RS', block_id='B')
        self.yard.border_access_policies['A'] = BlockBorderAccessPolicy(left=False)
        self.block.getStack(0, 1).makeVoid()
        self.set_stack(self.block, 1, 2, 1)
        result = self.yard.feasibility.evaluate(
            self.incoming, self.block, 1, 1, loader=sl, twenty_foot_side_access=True,
            border_policy=self.yard.border_access_policies['A'],
        )
        self.assertTrue(result.equipment_access.destination_accessible)
        self.assertEqual(result.rejection_reason, RejectionReason.OCCUPIED_ACCESS_BLOCKED)
        self.assertIn(ReceivingLocation(1, 2, '20'), result.equipment_access.isolated_occupied_locations)
        with self.assertRaisesRegex(PlacementRejected, 'occupied_access_blocked'):
            self.yard.placeContainer(self.incoming, ('A', 1, 1, 0), sl)

    def test_rs_access_heuristics_count_lateral_losses(self):
        self.register('RS1', 'RS')
        self.yard.border_access_policies['A'] = BlockBorderAccessPolicy(left=False)
        self.block.getStack(0, 1).makeVoid()
        self.set_stack(self.block, 1, 2, 1)
        self.yard.feasibility.settings = replace(
            self.yard.feasibility.settings, equipment_access_mode='heuristic',
            preserve_future_access=True,
        )
        candidate, = self.yard.bestCoordCandidate(self.incoming, [('A', 1, 1, 0)])
        self.assertIn(ReceivingLocation(1, 2, '20'), candidate.equipment_access.isolated_occupied_locations)
        self.assertIn(ReceivingLocation(1, 2, '20'), candidate.equipment_access.isolated_locations)
        self.assertLess(candidate.occupied_access_multiplier, 1.0)
        self.assertLess(candidate.future_access_multiplier, 1.0)

        self.yard.feasibility.settings = replace(
            self.yard.feasibility.settings, reach_stacker_20ft_side_access=False,
        )
        candidate, = self.yard.bestCoordCandidate(self.incoming, [('A', 1, 1, 0)])
        self.assertTrue(candidate.equipment_access.destination_accessible)
        self.assertEqual(candidate.occupied_access_multiplier, 1.0)
        self.assertEqual(candidate.future_access_multiplier, 1.0)

    def test_forced_equipment_uses_its_own_access_loss_rules_for_search_and_commit(self):
        sl = self.register('SL1', 'SL')
        self.register('RS1', 'RS', block_id='B')
        self.yard.border_access_policies['A'] = BlockBorderAccessPolicy(left=False)
        self.block.getStack(0, 1).makeVoid()
        self.set_stack(self.block, 1, 2, 1)
        coordinate = ('A', 1, 1, 0)
        target = ReceivingLocation(1, 2, '20')
        settings = self.yard.feasibility.settings

        self.yard.feasibility.settings = replace(
            settings, preserve_occupied_access_mode='heuristic', preserve_future_access_mode='heuristic',
        )
        for equipment in (None, 'SL1', 'RS1'):
            with self.subTest(equipment=equipment):
                result = self.yard.assignContainer(self.incoming, forced_equipment_code=equipment)
                candidate = next(item for item in result.sorted_candidate_evaluations if item.coordinates == coordinate)
                losses = () if equipment == 'SL1' else (target,)
                self.assertEqual(candidate.equipment_access.isolated_occupied_locations, losses)
                self.assertEqual(candidate.equipment_access.isolated_locations, losses)
                self.assertEqual(candidate.occupied_access_multiplier < 1.0, bool(losses))
                self.assertEqual(candidate.future_access_multiplier < 1.0, bool(losses))

        for occupied_mode, future_mode, rejection in (
            ('feasibility', 'off', 'occupied_access_blocked'),
            ('off', 'feasibility', 'future_access_blocked'),
        ):
            with self.subTest(rejection=rejection):
                self.yard.feasibility.settings = replace(
                    settings, preserve_occupied_access_mode=occupied_mode, preserve_future_access_mode=future_mode,
                )
                trace = {}
                reach_stacker = self.yard.assignContainer(self.incoming, forced_equipment_code='RS1', trace=trace)
                self.assertNotIn(coordinate, reach_stacker.getCoords())
                self.assertEqual(trace['rejections'][rejection], 1)
                loader = self.yard.assignContainer(self.incoming, forced_equipment_code='SL1', trace=trace)
                self.assertEqual(loader.getBestCoordinate(), coordinate)
                self.assertNotIn(rejection, trace['rejections'])

        self.yard.feasibility.settings = replace(
            settings, preserve_occupied_access_mode='feasibility', preserve_future_access_mode='feasibility',
        )
        placed = self.yard.assign_and_place(self.incoming, forced_equipment_code='SL1')
        self.assertEqual(placed.getBestCoordinate(), coordinate)
        self.assertIs(placed.getBestEquipment(), sl)
        self.assertIs(self.block.getStack(1, 1).getContainer(0), self.incoming)

    def test_placement_jump_respects_target_tier_and_intervening_height(self):
        sl = self.register('SL1', 'SL')
        rs = self.register('RS1', 'RS', block_id='B')
        self.yard.border_access_policies['A'] = BlockBorderAccessPolicy(below=False, left=False, right=False)
        self.yard.feasibility.settings = replace(
            self.yard.feasibility.settings, reach_stacker_20ft_side_access=False, stacking_safety=False,
        )
        self.block.getStack(1, 1).max_tier = 6
        self.block.getStack(0, 1).max_tier = 6

        for target_tier, intervening, can_reach in (
            (1, 1, True), (1, 2, False), (3, 3, True), (3, 4, False),
            (4, 3, True), (4, 4, False), (5, 3, True), (5, 4, False), (6, 3, False),
        ):
            with self.subTest(target_tier=target_tier, intervening=intervening):
                self.set_stack(self.block, 1, 1, target_tier - 1)
                self.set_stack(self.block, 0, 1, intervening)
                proposal = PlacementProposal('A', 1, 1, target_tier - 1, '20')
                self.assertEqual(self.yard.manualPlacementEquipment(proposal), [rs] if can_reach else [])
                for loader, expected in ((sl, False), (rs, can_reach)):
                    result = self.yard.feasibility.evaluate(
                        self.incoming, self.block, 1, 1, loader=loader,
                        border_policy=self.yard.border_access_policies['A'],
                    )
                    self.assertEqual(result.equipment_access.destination_accessible, expected)
        original_settings = self.yard.feasibility.settings
        self.yard.feasibility.settings = replace(original_settings, reach_stacker_jump_max_target_height=2,
                                                   reach_stacker_jump_max_intervening_height=1)
        self.set_stack(self.block, 0, 1, 1)
        self.set_stack(self.block, 1, 1, 0)
        self.assertEqual(self.yard.manualPlacementEquipment(PlacementProposal('A', 1, 1, 0, '20')), [rs])
        self.set_stack(self.block, 1, 1, 2)
        self.assertEqual(self.yard.manualPlacementEquipment(PlacementProposal('A', 1, 1, 2, '20')), [])
        self.yard.feasibility.settings = original_settings

        self.set_stack(self.block, 1, 1, 4)
        self.block.getStack(0, 1).max_tier = 5
        self.set_stack(self.block, 0, 1, 3)
        result = self.yard.assignContainer(self.incoming)
        self.assertEqual(result.getBestCoordinate(), ('A', 1, 1, 4))
        self.assertIs(result.getBestEquipment(), rs)
        self.yard.feasibility.settings = replace(original_settings, reach_stacker_jump_max_intervening_height=2)
        self.assertEqual(self.yard.manualPlacementEquipment(PlacementProposal('A', 1, 1, 4, '20')), [])
        self.yard.feasibility.settings = original_settings
        self.yard.placeContainerWithAssignResult(result)
        self.assertIs(self.block.getStack(1, 1).getContainer(4), self.incoming)

    def test_pickup_jump_loses_clearance_when_intervening_stack_becomes_taller(self):
        rs = self.register('RS1', 'RS')
        self.yard.border_access_policies['A'] = BlockBorderAccessPolicy(below=False, left=False, right=False)
        self.yard.feasibility.settings = replace(
            self.yard.feasibility.settings, stacking_safety=False, reach_stacker_20ft_side_access=False,
            ignore_stacks_without_legal_next_tier=False,
        )
        self.block.getStack(0, 1).max_tier = 5
        self.block.getStack(1, 1).max_tier = 5
        self.set_stack(self.block, 1, 1, 4)
        for intervening, expected_loss in ((2, False), (3, True), (4, False)):
            with self.subTest(intervening=intervening):
                self.set_stack(self.block, 0, 1, intervening)
                result = self.yard.feasibility.evaluate(
                    self.incoming, self.block, 0, 1, loader=rs,
                    border_policy=self.yard.border_access_policies['A'],
                )
                self.assertTrue(result.equipment_access.destination_accessible)
                self.assertEqual(
                    ReceivingLocation(1, 1, '20') in result.equipment_access.isolated_occupied_locations,
                    expected_loss,
                )
                self.assertEqual(result.rejection_reason, RejectionReason.OCCUPIED_ACCESS_BLOCKED if expected_loss else None)

    def test_ignoring_full_stacks_protects_placement_access_instead_of_pickup(self):
        rs = self.register('RS1', 'RS')
        policy = BlockBorderAccessPolicy(below=False, left=False, right=False)
        self.yard.border_access_policies['A'] = policy
        self.block.getStack(0, 1).max_tier = 5
        self.block.getStack(1, 1).max_tier = 5
        base = replace(
            self.yard.feasibility.settings, stacking_safety=False, reach_stacker_20ft_side_access=False,
            reach_stacker_jump_max_target_height=5, reach_stacker_jump_max_intervening_height=4,
        )
        target = ReceivingLocation(1, 1, '20')
        for target_height, intervening_height, ignore_full, blocked in (
            (4, 3, False, True),   # Filling the intervening stack cuts off pickup of tier 4.
            (4, 3, True, False),   # Placement at tier 5 stays above the obstruction.
            (3, 4, False, False),  # Pickup of tier 3 was already beyond the allowance.
            (3, 4, True, True),    # Placement at tier 4 loses its approach over the intervening stack.
        ):
            with self.subTest(target_height=target_height, intervening_height=intervening_height, ignore_full=ignore_full):
                self.set_stack(self.block, 0, 1, intervening_height)
                self.set_stack(self.block, 1, 1, target_height)
                self.yard.feasibility.settings = replace(base, ignore_stacks_without_legal_next_tier=ignore_full)
                context = self.yard.feasibility.prepare_access_context(self.block, policy)
                result = self.yard.feasibility.evaluate(
                    self.incoming, self.block, 0, 1, loader=rs, border_policy=policy, access_context=context,
                )
                self.assertTrue(result.equipment_access.destination_accessible)
                self.assertEqual(target in result.equipment_access.isolated_occupied_locations, blocked)
                self.assertEqual(result.rejection_reason, RejectionReason.OCCUPIED_ACCESS_BLOCKED if blocked else None)

    def test_mixed_fleet_search_matches_independent_reference_and_reuses_contexts(self):
        self.register('SL1', 'SL')
        self.register('RS1', 'RS', block_id='B')
        optimized = self.yard.feasibility
        # The reference protects full stacks, so use the same policy on both sides.
        optimized.settings = replace(optimized.settings, ignore_stacks_without_legal_next_tier=False)
        actual_rejections = {}
        with patch.object(optimized.equipment_access, 'prepare_context', wraps=optimized.equipment_access.prepare_context) as prepare:
            actual = self.yard.findCoordsCandidates(self.incoming, rejection_counts=actual_rejections)
        self.assertEqual(prepare.call_count, 2)
        self.assertTrue(all(call.kwargs['twenty_foot_side_access'] for call in prepare.call_args_list))
        self.yard.feasibility = ReferencePlacementFeasibility(optimized.settings)
        expected_rejections = {}
        expected = self.yard.findCoordsCandidates(self.incoming, rejection_counts=expected_rejections)
        self.assertEqual(actual, expected)
        self.assertEqual(actual_rejections, expected_rejections)


class ReachStackerTierEnvelopeTests(unittest.TestCase):
    def setUp(self):
        from entities.block import Block
        from entities.feasibility.equipment_access import EquipmentAccessRule
        self.block = Block(branch_id='BR', block_id='A', block_code='A', slot_count='4',
                           row_count='3', max_tier='8', pos_x='0', pos_y='0')
        self.rule = EquipmentAccessRule()
        self.policy = BlockBorderAccessPolicy(below=False, left=False, right=False)
        for row in range(3):
            for slot in range(4):
                self.fill(row, slot, 8)

    def fill(self, row, slot, height, size='20'):
        stack = self.block.getStack(row, slot)
        stack.containers = [None] * stack.getMaxTier()
        stack.setMode('0')
        for tier in range(height):
            stack.addContainer(SimpleNamespace(getContSize=lambda: size), tier)

    def serve(self, *, receiving, limits=(3, 5, -1), proposal=None, size='20'):
        return self.rule._can_serve(
            self.block, ReceivingLocation(1, 1, size),
            self.rule._reachable_ground(self.block, self.policy, proposal), self.policy,
            receiving=receiving, reach_stacker_jump_limits=limits, proposal=proposal,
        )

    def test_three_tier_obstruction_shades_placement_3_to_5_and_pickup_4_to_5(self):
        self.fill(0, 1, 3)
        for tier in range(1, 8):
            with self.subTest(tier=tier):
                self.fill(1, 1, tier - 1)
                self.assertEqual(self.serve(receiving=True), tier in (3, 4, 5))
                self.fill(1, 1, tier)
                self.assertEqual(self.serve(receiving=False), tier in (4, 5))

    def test_x_and_y_apply_independently_and_zero_disables_reaching_over(self):
        self.fill(0, 1, 4)
        self.fill(1, 1, 4)
        self.assertFalse(self.serve(receiving=True))
        self.assertTrue(self.serve(receiving=True, limits=(4, 5, -1)))
        self.fill(0, 1, 1)
        self.fill(1, 1, 5)
        self.assertFalse(self.serve(receiving=True))
        self.assertTrue(self.serve(receiving=True, limits=(3, 6, -1)))
        self.assertFalse(self.serve(receiving=True, limits=(0, 6, -1)))
        self.assertFalse(self.serve(receiving=True, limits=(3, 0, -1)))

    def test_negative_offset_only_extends_placement_and_clamps_at_ground(self):
        self.fill(0, 1, 3)
        self.fill(1, 1, 0)
        self.assertFalse(self.serve(receiving=True, limits=(3, 5, -2)))
        self.assertTrue(self.serve(receiving=True, limits=(3, 5, -3)))
        self.fill(1, 1, 3)
        self.assertFalse(self.serve(receiving=False, limits=(3, 5, -3)))
        self.fill(1, 1, 2)
        self.assertFalse(self.serve(receiving=True, limits=(3, 5, 0)))

    def test_forty_foot_uses_tallest_intervening_half_and_both_working_cells(self):
        self.fill(1, 0, 3, '40')
        self.fill(1, 1, 3, '40')
        self.fill(0, 0, 3)
        self.fill(0, 1, 4)
        self.assertFalse(self.serve(receiving=True, size='40'))
        self.fill(0, 1, 3)
        self.assertTrue(self.serve(receiving=True, size='40'))
        self.assertFalse(self.serve(receiving=False, size='40'))
        self.fill(1, 0, 4, '40')
        self.fill(1, 1, 4, '40')
        self.assertTrue(self.serve(receiving=False, size='40'))
        self.policy = BlockBorderAccessPolicy(above=False, below=False, left=False, right=False)
        self.assertFalse(self.serve(receiving=True, size='40'))

    def test_future_access_accepts_replacement_jump_and_detects_x_height_crossing(self):
        self.fill(0, 1, 0)
        self.fill(1, 1, 2)
        target = ReceivingLocation(1, 1, '20')
        result = self.rule.evaluate(self.block, PlacementProposal('A', 0, 1, 0, '20'), self.policy,
                                    reach_stacker_jump_limits=(3, 5, -1))
        self.assertNotIn(target, result.isolated_locations)
        self.fill(0, 1, 3)
        self.fill(1, 1, 3)
        result = self.rule.evaluate(self.block, PlacementProposal('A', 0, 1, 3, '20'), self.policy,
                                    reach_stacker_jump_limits=(3, 5, -1))
        self.assertIn(target, result.isolated_locations)

    def test_dead_space_stops_at_target_tier_y(self):
        self.fill(0, 1, 3)
        self.fill(1, 1, 2)
        # Five vacancies at the exterior stack are reachable directly; three of
        # six target vacancies can be filled at tiers 3, 4 and 5.
        self.assertEqual(self.rule.inaccessible_tiers(self.block, self.policy,
                                                      reach_stacker_jump_limits=(3, 5, -1)), 3)
        self.assertEqual(self.rule.inaccessible_tiers(self.block, self.policy,
                                                      reach_stacker_jump_limits=(2, 5, -1)), 6)

    def test_direct_service_keeps_its_existing_height_behavior(self):
        self.fill(0, 1, 0)
        self.fill(1, 1, 6)
        self.assertTrue(self.serve(receiving=True, limits=(0, 0, 0)))


if __name__ == '__main__':
    unittest.main()
