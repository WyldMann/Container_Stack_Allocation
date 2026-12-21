import unittest
from types import SimpleNamespace

from entities.block import Block
from entities.feasibility.equipment_access import (
    BlockBorderAccessPolicy, EquipmentAccessRule, ReceivingLocation,
)
from entities.feasibility.placement_proposal import PlacementProposal


class EquipmentAccessTests(unittest.TestCase):
    def setUp(self):
        self.block = Block(
            branch_id='B', block_id='A', block_code='A',
            slot_count='4', row_count='5', max_tier='3',
            pos_x='0', pos_y='0',
        )
        self.rule = EquipmentAccessRule()
        self.policy = BlockBorderAccessPolicy()
        # Full stacks form obstacles without receiving capacity.
        for row_index in range(5):
            for slot_index in range(4):
                self.set_stack(row_index, slot_index, count=3)

    def set_stack(self, row_index, slot_index, container_size='20', count=0):
        stack = self.block.getStack(row_index, slot_index)
        stack.containers = [None] * stack.getMaxTier()
        stack.setMode('0')
        container = SimpleNamespace(getContSize=lambda: container_size)
        for tier_index in range(count):
            stack.addContainer(container, tier_index)

    def proposal(self, row_index, slot_index, tier_index=0, container_size='20'):
        return PlacementProposal('A', row_index, slot_index, tier_index, container_size)

    def evaluate(self, proposal, policy=None, **capabilities):
        return self.rule.evaluate(
            self.block, proposal, self.policy if policy is None else policy,
            **capabilities,
        )

    def can_serve(self, row_index, slot_index, container_size='20', policy=None, **capabilities):
        policy = self.policy if policy is None else policy
        reachable = self.rule._reachable_ground(self.block, policy)
        return self.rule._can_serve(
            self.block, ReceivingLocation(row_index, slot_index, container_size), reachable, policy,
            **capabilities,
        )

    def test_dead_space_counts_unreachable_tiers_in_both_slots_of_a_pair(self):
        for slot in (0, 1):
            self.set_stack(0, slot, count=2)
            self.set_stack(1, slot, '40', count=1)

        self.assertEqual(self.rule.inaccessible_tiers(self.block, self.policy), 4)
        self.assertEqual(self.rule.inaccessible_tiers(
            self.block, self.policy, reach_stacker_jump_limits=(2, 2, -1),
        ), 2)
        self.assertEqual(self.rule.inaccessible_tiers(self.block, self.policy, overhead=True), 0)

    def test_dead_space_counts_tiers_above_a_placement_that_closes_its_own_approach(self):
        self.set_stack(0, 1)
        self.block.getStack(0, 0).makeVoid()
        self.block.getStack(1, 1).makeVoid()
        policy = BlockBorderAccessPolicy(above=False, below=False, right=False)

        self.assertTrue(self.can_serve(0, 1, policy=policy, receiving=True))
        self.assertEqual(self.rule.inaccessible_tiers(self.block, policy), 2)
        self.assertEqual(self.rule.inaccessible_tiers(self.block, policy, twenty_foot_side_access=True), 0)

    def test_closing_final_row_approach_rejects_placement(self):
        self.set_stack(0, 1)
        self.set_stack(1, 1, count=1)
        result = self.evaluate(self.proposal(0, 1))
        self.assertFalse(result.allowed)
        self.assertEqual(
            result.isolated_locations, (ReceivingLocation(1, 1, '20'),),
        )

    def test_alternate_row_approach_preserves_access(self):
        self.set_stack(0, 1)
        self.set_stack(1, 1, count=1)
        for row_index in (2, 3, 4):
            self.block.getStack(row_index, 1).makeVoid()
        self.assertTrue(self.evaluate(self.proposal(0, 1)).allowed)

    def test_slot_side_ground_does_not_provide_service(self):
        self.set_stack(2, 1, count=1)
        self.block.getStack(2, 0).makeVoid()
        self.assertFalse(self.can_serve(2, 1))

    def test_rs_can_serve_twenty_foot_from_reachable_left_or_right_ground(self):
        for target_slot, working_slot in ((1, 0), (2, 3)):
            with self.subTest(working_slot=working_slot):
                self.set_stack(2, target_slot, count=1)
                self.block.getStack(2, working_slot).makeVoid()
                self.assertTrue(self.can_serve(2, target_slot, twenty_foot_side_access=True))
                self.assertFalse(self.can_serve(2, target_slot))

    def test_rs_exterior_side_service_respects_corresponding_border(self):
        for slot, side in ((0, 'left'), (3, 'right')):
            with self.subTest(side=side):
                self.assertTrue(self.can_serve(2, slot, twenty_foot_side_access=True))
                self.assertFalse(self.can_serve(
                    2, slot, policy=BlockBorderAccessPolicy(**{side: False}), twenty_foot_side_access=True,
                ))

    def test_rs_cannot_serve_from_disconnected_side_ground(self):
        self.set_stack(2, 1, count=1)
        self.set_stack(2, 2)
        self.assertFalse(self.can_serve(2, 1, twenty_foot_side_access=True))

    def test_rs_side_service_does_not_apply_to_forty_foot(self):
        self.set_stack(2, 0, '40', 1)
        self.set_stack(2, 1, '40', 1)
        for slot in (2, 3):
            self.block.getStack(2, slot).makeVoid()
        self.assertFalse(self.can_serve(2, 1, '40', twenty_foot_side_access=True))
        self.assertFalse(self.can_serve(2, 3, '40', twenty_foot_side_access=True))

    def test_lateral_rs_approach_preserves_access_when_row_approach_closes(self):
        self.set_stack(0, 1)
        self.set_stack(1, 1, count=1)
        self.block.getStack(1, 0).makeVoid()
        target = ReceivingLocation(1, 1, '20')
        self.assertIn(target, self.evaluate(self.proposal(0, 1)).isolated_occupied_locations)
        result = self.evaluate(self.proposal(0, 1), twenty_foot_side_access=True)
        self.assertNotIn(target, result.isolated_occupied_locations)
        self.assertNotIn(target, result.isolated_locations)

    def test_closing_only_lateral_rs_approach_counts_occupied_and_future_loss(self):
        self.block.getStack(1, 0).makeVoid()
        self.set_stack(2, 0)
        self.set_stack(2, 1, count=1)
        target = ReceivingLocation(2, 1, '20')
        old = self.evaluate(self.proposal(2, 0))
        self.assertNotIn(target, old.isolated_occupied_locations)
        result = self.evaluate(self.proposal(2, 0), twenty_foot_side_access=True)
        self.assertIn(target, result.isolated_occupied_locations)
        self.assertIn(target, result.isolated_locations)

    def test_selected_sl_does_not_inherit_fleet_rs_destination_access(self):
        self.block.getStack(2, 0).makeVoid()
        self.set_stack(2, 1)
        proposal = self.proposal(2, 1)
        rs = self.evaluate(proposal, twenty_foot_side_access=True)
        sl = self.evaluate(proposal, twenty_foot_side_access=True, destination_side_access=False)
        self.assertTrue(rs.destination_accessible)
        self.assertFalse(sl.destination_accessible)
        self.assertEqual(rs.isolated_locations, sl.isolated_locations)
        self.assertEqual(rs.isolated_occupied_locations, sl.isolated_occupied_locations)

    def test_context_cannot_be_reused_with_different_loader_capabilities(self):
        self.set_stack(0, 1)
        context = self.rule.prepare_context(self.block, self.policy, twenty_foot_side_access=True)
        with self.assertRaisesRegex(ValueError, 'capability profile'):
            self.evaluate(self.proposal(0, 1), context=context)

    def test_forty_foot_requires_two_positions_on_same_side(self):
        self.set_stack(1, 0, '40', 1)
        self.set_stack(1, 1, '40', 1)
        self.set_stack(0, 0)
        self.set_stack(0, 1)
        self.assertTrue(self.can_serve(1, 1, '40'))
        result = self.evaluate(self.proposal(0, 1, container_size='40'))
        self.assertEqual(
            result.isolated_locations, (ReceivingLocation(1, 1, '40'),),
        )

    def test_one_working_position_is_insufficient_for_forty_foot(self):
        self.set_stack(1, 0, '40', 1)
        self.set_stack(1, 1, '40', 1)
        self.block.getStack(0, 0).makeVoid()
        self.assertFalse(self.can_serve(1, 1, '40'))

    def test_split_working_positions_are_insufficient_for_forty_foot(self):
        self.set_stack(2, 0, '40', 1)
        self.set_stack(2, 1, '40', 1)
        for position in ((0, 0), (1, 0), (3, 1), (4, 1)):
            self.block.getStack(*position).makeVoid()
        self.assertFalse(self.can_serve(2, 1, '40'))

    def test_removed_ground_connects_interior_working_area(self):
        for position in ((0, 0), (1, 0), (1, 1)):
            self.block.getStack(*position).makeVoid()
        self.set_stack(2, 1, count=1)
        self.assertTrue(self.can_serve(2, 1))
        locations = self.rule._receiving_locations(self.block)
        self.assertNotIn(ReceivingLocation(1, 1, '20'), locations)

    def test_corridor_closure_isolates_multiple_distant_locations(self):
        self.set_stack(0, 1)
        for position in ((1, 1), (2, 1), (2, 2)):
            self.block.getStack(*position).makeVoid()
        self.set_stack(3, 1, count=1)
        self.set_stack(3, 2, count=1)
        result = self.evaluate(self.proposal(0, 1))
        self.assertEqual(
            result.isolated_locations,
            (ReceivingLocation(3, 1, '20'), ReceivingLocation(3, 2, '20')),
        )

    def test_already_isolated_location_does_not_reject_placement(self):
        self.set_stack(2, 2, count=1)
        self.set_stack(0, 0)
        self.block.getStack(1, 0).makeVoid()
        self.assertFalse(self.can_serve(2, 2))
        self.assertTrue(self.evaluate(self.proposal(0, 0)).allowed)

    def test_placement_above_ground_does_not_change_routes(self):
        self.set_stack(0, 1, count=1)
        self.set_stack(1, 1, count=1)
        result = self.evaluate(self.proposal(0, 1, tier_index=1))
        self.assertTrue(result.destination_accessible)
        self.assertTrue(result.allowed)

    def test_inaccessible_destination_rejects_without_new_isolation(self):
        self.set_stack(2, 1)
        result = self.evaluate(self.proposal(2, 1))
        self.assertFalse(result.destination_accessible)
        self.assertEqual(result.isolated_locations, ())
        self.assertFalse(result.allowed)

    def test_destination_with_remaining_capacity_can_be_isolated(self):
        # An empty interior destination is initially its neighbour's
        # working position. Filling it removes that reciprocal access.
        self.block.getStack(2, 0).makeVoid()
        self.set_stack(2, 1)
        self.set_stack(3, 1)
        result = self.evaluate(self.proposal(2, 1))
        self.assertIn(ReceivingLocation(2, 1, '20'), result.isolated_locations)

    def test_full_destination_is_excluded_from_remaining_capacity(self):
        self.set_stack(0, 1, count=2)
        proposal = self.proposal(0, 1, tier_index=2)
        self.assertNotIn(
            ReceivingLocation(0, 1, '20'),
            self.rule._receiving_locations(self.block, proposal),
        )
        self.assertTrue(self.evaluate(proposal).allowed)

    def test_exterior_row_borders_provide_service(self):
        self.assertTrue(self.can_serve(0, 1))
        self.assertTrue(self.can_serve(4, 1, '40'))
        self.assertFalse(self.can_serve(
            0, 1, policy=BlockBorderAccessPolicy(above=False),
        ))

    def test_closed_entry_border_does_not_seed_reachability(self):
        self.block.getStack(2, 0).makeVoid()
        self.block.getStack(2, 1).makeVoid()
        self.set_stack(3, 1, count=1)
        self.assertTrue(self.can_serve(3, 1))
        self.assertFalse(self.can_serve(
            3, 1, policy=BlockBorderAccessPolicy(left=False),
        ))

    def test_unreachable_empty_area_does_not_provide_service(self):
        self.set_stack(2, 1)
        self.set_stack(3, 1, count=1)
        self.assertFalse(self.can_serve(3, 1))

    def test_invalid_proposals_raise_value_error(self):
        self.set_stack(0, 1)
        for proposal in (
            PlacementProposal('B', 0, 1, 0, '20'),
            self.proposal(5, 1),
            self.proposal(0, 4),
            self.proposal(0, 1, tier_index=1),
            self.proposal(0, 3, container_size='40'),
        ):
            with self.subTest(proposal=proposal):
                with self.assertRaises(ValueError):
                    self.evaluate(proposal)

    def test_removed_destination_is_rejected(self):
        self.block.getStack(0, 1).makeVoid()
        with self.assertRaises(ValueError):
            self.evaluate(self.proposal(0, 1))

    def test_evaluation_leaves_block_unchanged(self):
        self.set_stack(0, 1)
        self.set_stack(1, 1, count=1)

        def snapshot():
            return [
                (stack.getMode(), stack.getMaxTier(), tuple(stack.getContainers()))
                for slots in self.block.getSlots()
                for stack in slots
            ]

        before = snapshot()
        self.evaluate(self.proposal(0, 1))
        self.assertEqual(snapshot(), before)


if __name__ == '__main__':
    unittest.main()
