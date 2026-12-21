import itertools
import random
import unittest
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from unittest.mock import Mock, patch

from config import FeasibilitySettings
from entities.block import Block
from entities.equipment import RTG
from entities.feasibility.equipment_access import EquipmentAccessRule, BlockBorderAccessPolicy
from entities.feasibility.placement_feasibility import PlacementFeasibility
from entities.feasibility.placement_proposal import PlacementProposal
from entities.yard import Yard
from tests.equipment_access_reference import (
    EquipmentAccessRule as ReferenceAccessRule,
    ReferencePlacementFeasibility,
)


def block_input(rows=3, slots=4, tiers=3, block_id='A'):
    return dict(
        branch_id='B', block_id=block_id, block_code=block_id,
        slot_count=str(slots), row_count=str(rows), max_tier=str(tiers),
        pos_x='0', pos_y='0',
    )


def fill(block, row_index, slot_index, container_size='20', count=1):
    container = SimpleNamespace(getContSize=lambda: container_size)
    for tier_index in range(count):
        block.getStack(row_index, slot_index).addContainer(container, tier_index)


def locations(values):
    return {(location.row_index, location.slot_index, location.container_size) for location in values}


def result_signature(result):
    return (
        result.destination_accessible,
        tuple((loc.row_index, loc.slot_index, loc.container_size) for loc in result.isolated_locations),
        tuple((loc.row_index, loc.slot_index, loc.container_size) for loc in result.isolated_occupied_locations),
    )


class EquipmentAccessContextTests(unittest.TestCase):
    def setUp(self):
        self.rule = EquipmentAccessRule()
        self.policy = BlockBorderAccessPolicy()
        self.block = Block(**block_input())

    def test_snapshot_is_immutable_and_does_not_mutate_block(self):
        fill(self.block, 1, 1)
        before = [
            (stack.getMode(), tuple(stack.getContainers()))
            for row_stacks in self.block.getSlots() for stack in row_stacks
        ]
        context = self.rule.prepare_context(self.block, self.policy)
        with self.assertRaises(FrozenInstanceError):
            context.policy = BlockBorderAccessPolicy(False, False, False, False)
        for values in (context.ground, context.reachable_ground,
                       context.receiving_locations, context.accessible_locations):
            self.assertIsInstance(values, frozenset)
        self.rule.evaluate(
            self.block, PlacementProposal('A', 0, 1, 0, '40'),
            self.policy, context=context,
        )
        after = [
            (stack.getMode(), tuple(stack.getContainers()))
            for row_stacks in self.block.getSlots() for stack in row_stacks
        ]
        self.assertEqual(before, after)

    def test_context_requires_same_block_object_and_policy(self):
        context = self.rule.prepare_context(self.block, self.policy)
        proposal = PlacementProposal('A', 0, 0, 0, '20')
        for block, policy in (
            (Block(**block_input()), self.policy),
            (self.block, BlockBorderAccessPolicy(above=False)),
        ):
            with self.subTest(block=block, policy=policy), self.assertRaises(ValueError):
                self.rule.evaluate(block, proposal, policy, context=context)

    def test_supplied_context_does_not_bypass_proposal_validation(self):
        context = self.rule.prepare_context(self.block, self.policy)
        for proposal in (
            PlacementProposal('OTHER', 0, 0, 0, '20'),
            PlacementProposal('A', 3, 0, 0, '20'),
            PlacementProposal('A', 0, 0, 1, '20'),
        ):
            with self.subTest(proposal=proposal), self.assertRaises(ValueError):
                self.rule.evaluate(self.block, proposal, self.policy, context=context)

    def test_occupied_footprint_skips_search_but_checks_destination_access(self):
        for row_index in range(3):
            for slot_index in range(4):
                fill(self.block, row_index, slot_index)
        context = self.rule.prepare_context(self.block, self.policy)
        with patch.object(self.rule, '_reachable_after', wraps=self.rule._reachable_after) as search:
            border = self.rule.evaluate(
                self.block, PlacementProposal('A', 0, 0, 1, '20'), self.policy, context=context,
            )
            interior = self.rule.evaluate(
                self.block, PlacementProposal('A', 1, 1, 1, '20'), self.policy, context=context,
            )
        search.assert_not_called()
        self.assertTrue(border.allowed)
        self.assertFalse(interior.destination_accessible)
        self.assertEqual(interior.isolated_locations, ())

    def test_shortcut_uses_occupancy_even_when_next_tier_is_zero(self):
        # Preserve the original access semantics for an anomalous imported stack.
        self.block.getStack(0, 0).addContainer(SimpleNamespace(getContSize=lambda: '20'), 2)
        proposal = PlacementProposal('A', 0, 0, 0, '20')
        context = self.rule.prepare_context(self.block, self.policy)
        with patch.object(self.rule, '_reachable_after', wraps=self.rule._reachable_after) as search:
            actual = self.rule.evaluate(self.block, proposal, self.policy, context=context)
        search.assert_not_called()
        self.assertEqual(result_signature(actual), result_signature(
            ReferenceAccessRule().evaluate(self.block, proposal, self.policy),
        ))

    def test_floating_stack_is_occupied_but_excluded_from_receiving_footprints(self):
        container = SimpleNamespace(getContSize=lambda: '20')
        for slot_index in (0, 1):
            with self.subTest(slot_index=slot_index):
                block = Block(**block_input())
                block.getStack(1, slot_index).addContainer(container, 2)
                context = self.rule.prepare_context(block, self.policy)

                self.assertNotIn((1, slot_index), context.ground)
                self.assertIn((1, slot_index, '20'), locations(context.accessible_occupied_locations))
                self.assertNotIn((1, slot_index, '20'), locations(context.receiving_locations))
                self.assertNotIn((1, 1, '40'), locations(context.receiving_locations))
                self.assertIn((1, 3, '40'), locations(context.receiving_locations))

    def test_future_equipment_access_does_not_protect_an_unusable_destination(self):
        fill(self.block, 0, 0)
        container = SimpleNamespace(getContSize=lambda: '20')
        self.block.getStack(1, 0).addContainer(container, 2)
        for mode in ('feasibility', 'heuristic'):
            with self.subTest(mode=mode):
                feasibility = PlacementFeasibility(FeasibilitySettings(
                    equipment_access_mode=mode, preserve_future_access_mode=mode,
                ))
                result = feasibility.evaluate(container, self.block, 2, 1)

                self.assertEqual(result.coordinates, ('A', 2, 1, 0))
                self.assertEqual(result.equipment_access.isolated_locations, ())

    def test_ground_placement_runs_one_search_and_no_whole_block_receiving_scan(self):
        context = self.rule.prepare_context(self.block, self.policy)
        with (
            patch.object(self.rule, '_reachable_after', wraps=self.rule._reachable_after) as search,
            patch.object(self.rule, '_receiving_locations', wraps=self.rule._receiving_locations) as scan,
        ):
            self.rule.evaluate(
                self.block, PlacementProposal('A', 0, 1, 0, '40'), self.policy, context=context,
            )
        search.assert_called_once()
        scan.assert_not_called()

    def test_ground_forest_skips_a_safe_pair_and_refloods_a_cut_pair(self):
        block = Block(**block_input(rows=3, slots=2))
        border = BlockBorderAccessPolicy(below=False, left=False, right=False)
        safe = PlacementProposal("A", 2, 1, 0, "40")
        cut = PlacementProposal("A", 1, 1, 0, "40")
        context = self.rule.prepare_context(block, border)
        with patch.object(self.rule, "_search_ground", wraps=self.rule._search_ground) as search:
            first = self.rule.evaluate(block, safe, border, context=context)
            search.assert_not_called()
            second = self.rule.evaluate(block, cut, border, context=context)
            search.assert_called_once()
        reference = ReferenceAccessRule()
        for proposal, result in ((safe, first), (cut, second)):
            self.assertEqual(result_signature(result), result_signature(reference.evaluate(block, proposal, border)))

    def test_generated_layouts_match_standalone_algorithm_and_local_receiving_changes(self):
        self.assert_generated_layouts_match_reference(twenty_foot_side_access=False)

    def test_generated_rs_layouts_match_standalone_algorithm_and_local_receiving_changes(self):
        for occupied_access_for_placement in (False, True):
            with self.subTest(occupied_access_for_placement=occupied_access_for_placement):
                self.assert_generated_layouts_match_reference(
                    twenty_foot_side_access=True, reach_stacker_jump_limits=(3, 4, -1),
                    occupied_access_for_placement=occupied_access_for_placement,
                )

    def assert_generated_layouts_match_reference(
        self, *, twenty_foot_side_access, reach_stacker_jump_limits=None, occupied_access_for_placement=False,
    ):
        rng = random.Random(90210)
        reference = ReferenceAccessRule()
        comparisons = 0
        capabilities = {
            "twenty_foot_side_access": twenty_foot_side_access,
            "reach_stacker_jump_limits": reach_stacker_jump_limits,
            "occupied_access_for_placement": occupied_access_for_placement,
        }
        for row_count, slot_count in ((1, 1), (1, 2), (2, 3), (3, 4), (4, 5)):
            for layout in range(5):
                block = Block(**block_input(row_count, slot_count, tiers=1 + layout % 3))
                for row_index in range(row_count):
                    slot_index = 0
                    while slot_index < slot_count:
                        choice = rng.randrange(4)
                        count = rng.randrange(block.getStack(row_index, slot_index).getMaxTier() + 1)
                        if choice == 0:
                            block.getStack(row_index, slot_index).makeVoid()
                        elif choice == 1 and slot_index % 2 == 0 and slot_index + 1 < slot_count:
                            fill(block, row_index, slot_index, '40', count)
                            fill(block, row_index, slot_index + 1, '40', count)
                            slot_index += 1
                        elif choice == 2:
                            fill(block, row_index, slot_index, '20', count)
                        slot_index += 1

                for borders in itertools.product((False, True), repeat=4):
                    policy = BlockBorderAccessPolicy(*borders)
                    context = self.rule.prepare_context(block, policy, **capabilities)
                    for row_index in range(row_count):
                        for slot_index in range(slot_count):
                            tier_index = block.getStack(row_index, slot_index).availableTierInt()
                            if tier_index is None:
                                continue
                            for container_size in ('20', '40'):
                                if container_size == '40' and slot_index % 2 == 0:
                                    continue
                                proposal = PlacementProposal('A', row_index, slot_index, tier_index, container_size)
                                try:
                                    reference._validate_proposal(block, proposal)
                                except ValueError:
                                    continue
                                with self.subTest(shape=(row_count, slot_count), layout=layout,
                                                  borders=borders, proposal=proposal):
                                    expected = reference.evaluate(block, proposal, policy, **capabilities)
                                    actual = self.rule.evaluate(block, proposal, policy, context=context, **capabilities)
                                    standalone = self.rule.evaluate(block, proposal, policy, **capabilities)
                                    self.assertEqual(result_signature(expected), result_signature(actual))
                                    self.assertEqual(result_signature(expected), result_signature(standalone))
                                    before = locations(reference._receiving_locations(block))
                                    after = locations(reference._receiving_locations(block, proposal))
                                    removed, added = self.rule._receiving_changes(block, proposal, context)
                                    self.assertEqual(locations(removed), before - after)
                                    self.assertEqual(locations(added), after - before)
                                    comparisons += 1
        self.assertGreater(comparisons, 1000)


class EquipmentAccessContextIntegrationTests(unittest.TestCase):
    def make_yard(self, settings=None):
        yard = Yard([block_input(block_id='A'), block_input(block_id='B')],
                    feasibility_settings=settings)
        parameter = Mock()
        parameter.evaluate.return_value = 1.0
        yard.parameters['P'] = parameter
        for block in yard.blocks_by_id.values():
            for row_stacks in block.getSlots():
                for stack in row_stacks:
                    stack.addParameter(parameter)
        return yard

    def test_context_prepared_once_per_block_and_refreshed_after_changes(self):
        yard = self.make_yard()
        container = SimpleNamespace(getContSize=lambda: '20')
        rule = yard.feasibility.equipment_access
        contexts = []
        prepare = rule.prepare_context

        def capture(block, policy, **capabilities):
            context = prepare(block, policy, **capabilities)
            contexts.append(context)
            return context

        with patch.object(rule, 'prepare_context', side_effect=capture) as prepare_spy:
            first = yard.findCoordsCandidates(container)
            self.assertEqual(prepare_spy.call_count, 2)
            # A real storage mutation and policy change between searches.
            fill(yard.getBlockByID('A'), 0, 0)
            yard.border_access_policies['B'] = BlockBorderAccessPolicy(False, False, False, False)
            second = yard.findCoordsCandidates(container)
            self.assertEqual(prepare_spy.call_count, 4)
        self.assertNotEqual(first, second)
        self.assertIsNot(contexts[0], contexts[2])
        self.assertIn((0, 0), contexts[0].ground)
        self.assertNotIn((0, 0), contexts[2].ground)
        optimized = yard.feasibility
        yard.feasibility = ReferencePlacementFeasibility(optimized.settings)
        self.assertEqual(second, yard.findCoordsCandidates(container))

    def test_preparation_skipped_for_disabled_access_and_rtg_blocks(self):
        for enabled in (False, True):
            yard = self.make_yard(FeasibilitySettings(equipment_access=enabled))
            for block in yard.blocks_by_id.values():
                block.setRTG(RTG('R-' + block.getId(), (block.getId(), 0, 0)))
            if not enabled:
                yard.getBlockByID('A').rtg = None
            rule = yard.feasibility.equipment_access
            with patch.object(rule, 'prepare_context', wraps=rule.prepare_context) as prepare:
                yard.findCoordsCandidates(SimpleNamespace(getContSize=lambda: '20'))
            prepare.assert_not_called()

    def test_candidate_order_and_rejections_match_reference(self):
        yard = self.make_yard()
        fill(yard.getBlockByID('A'), 1, 0, '40')
        fill(yard.getBlockByID('A'), 1, 1, '40')
        yard.getStack('B', 1, 2).makeVoid()
        yard.border_access_policies['B'] = BlockBorderAccessPolicy(above=False)
        optimized = yard.feasibility
        reference = ReferencePlacementFeasibility(optimized.settings)
        for container_size in ('20', '40'):
            container = SimpleNamespace(getContSize=lambda: container_size)
            yard.feasibility = optimized
            actual = yard.findCoordsCandidates(container)
            yard.feasibility = reference
            self.assertEqual(actual, yard.findCoordsCandidates(container))
            for block in yard.blocks_by_id.values():
                policy = yard.border_access_policies.get(block.getId())
                context = optimized.prepare_access_context(block, policy)
                for row_index, stacks in enumerate(block.getSlots()):
                    for slot_index in range(len(stacks)):
                        expected = reference.evaluate(container, block, row_index, slot_index, border_policy=policy)
                        actual = optimized.evaluate(container, block, row_index, slot_index,
                                                    border_policy=policy, access_context=context)
                        self.assertEqual(actual.coordinates, expected.coordinates)
                        self.assertEqual(actual.rejection_reason, expected.rejection_reason)
                        self.assertEqual(
                            result_signature(actual.equipment_access) if actual.equipment_access else None,
                            result_signature(expected.equipment_access) if expected.equipment_access else None,
                        )


if __name__ == '__main__':
    unittest.main()
