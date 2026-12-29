from dataclasses import replace
import unittest
from unittest.mock import patch

from config import FeasibilitySettings, HeuristicSettings
from config.application.heuristic_settings import StackingStartPreference
from entities import ContainerShiftMove, ShiftSearchLimitExceeded, Yard
from entities.feasibility import BlockBorderAccessPolicy
from entities.shift_planner import plan_container_clearance
from tests.test_parameter_evaluation import make_container, make_parameter


NEUTRAL_HEURISTICS = HeuristicSettings(enable_delta_container_mass=False, enable_equipment_distance=False,
                                       enable_size_cluster=False, scan_order="row_wise")


def make_block(block_id, *, branch="Y", rows=1, slots=6, tiers=3):
    return dict(branch_id=branch, block_id=block_id, block_code=block_id,
                row_count=str(rows), slot_count=str(slots), max_tier=str(tiers), pos_x="0", pos_y="0")


def register(yard, code, equipment_type, block_id="A"):
    block = yard.getBlockByID(block_id)
    yard.inputEquipment(
        [dict(equipment_code=code, equipment_type=equipment_type)],
        {code: (block.getBranch(), block.getCode(), 0, 0)},
    )


def stock(yard, name, row, slot, tier, *, size="20", block_id="A"):
    container = make_container(container_id=name, container_size=size)
    container.setCoordsInt(yard.getBlockBranchCodebyID(block_id) + (row, slot, tier))
    yard.addContainerInput(container)
    return container


def snapshot(yard):
    return (
        {container: tuple(container.getCoordsStr()) for container in yard.containers.values()},
        {stack: (tuple(stack.getContainers()), stack.getMode()) for block in yard.blocks_by_id.values()
         for _, _, stack in block.iterStacks(slot_wise=False)},
        {block: tuple(block.getLoaders()) for block in yard.blocks_by_id.values()},
        {equipment: equipment.getCoords() for equipment in yard.master_loaders},
    )


class ContainerShiftPlannerTests(unittest.TestCase):
    def replay(self, yard, plan):
        for move in plan.moves:
            equipment = yard._resolve_forced_equipment(move.equipment_code or plan.equipment_code)
            block_id, row, slot, tier = move.source
            container, _ = yard.removeTopContainer(yard.getBlockByID(block_id), row, slot, tier, move.container_id)
            yard.placeContainer(container, move.destination, equipment, equipment_only=move.equipment_only)
        self.assertEqual(yard.planContainerShift(plan.target_container_id, plan.equipment_code, max_moves=0).moves, ())

    def test_clearance_orders_the_full_top_entry_corridor_without_searching_staging(self):
        yard = Yard([make_block("A", rows=11, slots=3, tiers=7)],
                    border_access_policies={"A": BlockBorderAccessPolicy(below=False, left=False, right=False)})
        register(yard, "SL", "SL")
        register(yard, "RS", "RS")
        for row in range(11):
            for tier in range(5 if row == 10 else 7):
                stock(yard, f"C-{row}-{tier}", row, 2, tier)
        stock(yard, "UNRELATED", 0, 1, 0)
        before = snapshot(yard)
        with patch.object(Yard, "_rankedAssignments", side_effect=AssertionError("Clearance searched for a destination.")):
            clearances, failed = plan_container_clearance(yard, [("C-10-0", None)])
        self.assertIsNone(failed)
        clearance, = clearances
        self.assertEqual(clearance.source, ("A", 10, 2, 0))
        self.assertEqual([lift.container_id for lift in clearance.lifts], [
            f"C-{row}-{tier}" for row in range(11)
            for tier in (range(4, 0, -1) if row == 10 else range(6, -1, -1))
        ])
        self.assertEqual(snapshot(yard), before)

    def test_a_floating_blocker_stops_the_mandatory_corridor_at_its_open_base(self):
        yard = Yard([make_block("A", rows=3, slots=2), make_block("B")],
                    border_access_policies={"A": BlockBorderAccessPolicy(below=False, left=False, right=False)})
        register(yard, "RS", "RS")
        stock(yard, "FRONT", 0, 0, 0)
        stock(yard, "FLOAT", 1, 0, 1)
        stock(yard, "TARGET", 2, 0, 0)
        plan = yard.planContainerShift("TARGET", max_moves=1)
        self.assertIsNotNone(plan)
        self.assertEqual([move.container_id for move in plan.moves], ["FLOAT"])
        self.replay(yard, plan)

    def test_move_equipment_replans_its_destination_and_keeps_other_moves_automatic(self):
        yard = Yard([make_block("A"), make_block("B")], heuristic_settings=NEUTRAL_HEURISTICS,
                    block_priority_multipliers={"B": 5})
        register(yard, "R", "RTG")
        register(yard, "L", "SL")
        stock(yard, "TARGET", 0, 0, 0)
        stock(yard, "LOWER", 0, 0, 1)
        stock(yard, "UPPER", 0, 0, 2)
        first = yard.planContainerShift("TARGET")
        self.assertEqual(first.moves[0].destination, ("A", 0, 1, 0))
        before = snapshot(yard)
        plan = yard.planContainerShift("TARGET", move_equipment={("UPPER", 1): "L"})
        self.assertEqual(plan.equipment_code, "R")
        self.assertEqual(plan.moves, (
            ContainerShiftMove("UPPER", ("A", 0, 0, 2), ("B", 0, 0, 0), "L", equipment_only=True),
            ContainerShiftMove("LOWER", ("A", 0, 0, 1), ("A", 0, 1, 0)),
        ))
        self.assertEqual(snapshot(yard), before)
        self.replay(yard, plan)

    def test_target_pickup_choice_can_require_shifts_by_a_different_machine(self):
        yard = Yard([make_block("A", rows=2, slots=3)], heuristic_settings=NEUTRAL_HEURISTICS,
                    border_access_policies={"A": BlockBorderAccessPolicy(below=False, left=False, right=False)})
        register(yard, "R", "RTG")
        register(yard, "L", "SL")
        stock(yard, "TARGET", 1, 0, 0)
        stock(yard, "APPROACH", 0, 0, 0)
        self.assertEqual(yard.planContainerShift("TARGET").moves, ())
        self.assertIsNone(yard.planContainerShift("TARGET", pickup_equipment_code="L", max_moves=0))

        plan = yard.planContainerShift("TARGET", pickup_equipment_code="L")
        self.assertEqual((plan.equipment_code, plan.default_move_equipment_code), ("L", "R"))
        self.assertEqual(plan.moves, (ContainerShiftMove("APPROACH", ("A", 0, 0, 0), ("A", 1, 1, 0), "R"),))
        self.replay(yard, plan)

    def test_automatic_search_mixes_equipment_to_clear_the_target_in_fewer_moves(self):
        yard = Yard(
            [make_block("A", rows=2, slots=1), make_block("B", slots=4)],
            heuristic_settings=NEUTRAL_HEURISTICS,
            border_access_policies={"A": BlockBorderAccessPolicy(below=False, left=False, right=False)},
            feasibility_settings=FeasibilitySettings(
                stacking_safety=False, equipment_access=False, preserve_future_access=False,
                max_support_weight_percent=110,
            ),
        )
        register(yard, "R", "RTG")
        register(yard, "RS", "RS")
        stock(yard, "TARGET", 1, 0, 0)
        stock(yard, "LOWER", 1, 0, 1)
        stock(yard, "UPPER", 1, 0, 2)
        stock(yard, "APPROACH-1", 0, 0, 0)
        stock(yard, "APPROACH-2", 0, 0, 1)
        before = snapshot(yard)

        self.assertIsNone(yard.planContainerShift("TARGET", "R", max_moves=2))
        self.assertIsNone(yard.planContainerShift("TARGET", "RS", max_moves=2))
        self.assertIsNone(yard.planContainerShift("TARGET", max_moves=1))
        plan = yard.planContainerShift("TARGET", max_moves=2)
        self.assertEqual(plan.equipment_code, "R")
        self.assertEqual(plan.moves, (
            ContainerShiftMove("UPPER", ("A", 1, 0, 2), ("B", 0, 0, 0), "RS"),
            ContainerShiftMove("LOWER", ("A", 1, 0, 1), ("A", 0, 0, 2)),
        ))
        self.assertEqual(yard.planContainerShift("TARGET", pickup_equipment_code="R", max_moves=2), plan)
        self.assertEqual(snapshot(yard), before)
        self.replay(yard, plan)

    def test_placement_budget_bounds_one_expanded_state_and_leaves_yard_intact(self):
        yard = Yard([make_block("A", slots=4)], heuristic_settings=NEUTRAL_HEURISTICS)
        register(yard, "R", "RTG")
        stock(yard, "TARGET", 0, 0, 0)
        stock(yard, "BLOCKER", 0, 0, 1)
        before = snapshot(yard)
        with self.assertRaises(ShiftSearchLimitExceeded) as raised:
            yard.planContainerShift("TARGET", max_states=1, max_placement_checks=2)
        self.assertEqual(raised.exception.kind, "placements")
        self.assertEqual(snapshot(yard), before)
        plan = yard.planContainerShift("TARGET", max_states=1, max_placement_checks=3)
        self.assertEqual(len(plan.moves), 1)
        self.replay(yard, plan)

    def test_rtg_shifts_forty_foot_blockers_once_each_in_top_down_order(self):
        yard = Yard([make_block("A"), make_block("B")],
                   feasibility_settings=FeasibilitySettings(max_support_weight_percent=110))
        register(yard, "R", "RTG")
        target = stock(yard, "TARGET", 0, 1, 0, size="40")
        stock(yard, "LOWER", 0, 1, 1, size="40")
        stock(yard, "UPPER", 0, 1, 2, size="40")
        before = snapshot(yard)
        trace = {}
        self.assertIsNone(yard.planContainerShift("TARGET", max_moves=1, trace=trace))
        self.assertTrue(trace["move_limit_hit"])
        plan = yard.planContainerShift("TARGET")
        self.assertEqual(plan.equipment_code, "R")
        self.assertEqual(plan.moves, (
            ContainerShiftMove("UPPER", ("A", 0, 1, 2), ("A", 0, 3, 0)),
            ContainerShiftMove("LOWER", ("A", 0, 1, 1), ("A", 0, 3, 1)),
        ))
        self.assertEqual(snapshot(yard), before)
        self.replay(yard, plan)
        self.assertIs(yard.getStack("A", 0, 0).getContainer(0), target)
        for move in plan.moves:
            block, row, slot, tier = move.destination
            self.assertIs(yard.getStack(block, row, slot - 1).getContainer(tier), yard.containers[move.container_id])

    def test_loader_clears_an_approach_using_staging_in_its_own_branch(self):
        yard = Yard(
            [make_block("A", rows=2, slots=2, tiers=2), make_block("B", branch="OTHER"), make_block("C")],
            removed_slots_input=[("A", 0, 1), ("A", 1, 1)],
            border_access_policies={"A": BlockBorderAccessPolicy(below=False, left=False, right=False)},
            feasibility_settings=FeasibilitySettings(equipment_access=False, max_support_weight_percent=110),
        )
        register(yard, "L", "SL")
        register(yard, "L-OTHER", "SL", "B")
        stock(yard, "TARGET", 1, 0, 0)
        stock(yard, "LOWER", 0, 0, 0)
        stock(yard, "UPPER", 0, 0, 1)
        before = snapshot(yard)
        self.assertIsNone(yard.planContainerShift("TARGET", "L-OTHER"))
        self.assertIsNone(yard.planContainerShift("TARGET", "L", max_moves=1))
        with self.assertRaises(ShiftSearchLimitExceeded):
            yard.planContainerShift("TARGET", "L", max_states=1)
        self.assertEqual(snapshot(yard), before)
        plan = yard.planContainerShift("TARGET", "l", max_states=2)
        self.assertEqual(plan.moves, (
            ContainerShiftMove("UPPER", ("A", 0, 0, 1), ("C", 0, 0, 0), equipment_only=True),
            ContainerShiftMove("LOWER", ("A", 0, 0, 0), ("C", 0, 0, 1), equipment_only=True),
        ))
        self.assertEqual(snapshot(yard), before)
        self.replay(yard, plan)

    def test_staging_cannot_block_the_other_half_of_a_forty_foot_approach(self):
        yard = Yard(
            [make_block("A", rows=2, slots=3)],
            border_access_policies={"A": BlockBorderAccessPolicy(below=False, left=False, right=False)},
            feasibility_settings=FeasibilitySettings(equipment_access=False),
        )
        register(yard, "L", "SL")
        stock(yard, "TARGET", 1, 1, 0, size="40")
        stock(yard, "APPROACH", 0, 0, 0)
        preferred = make_parameter(principal="LINE", principal_score="10")
        yard.parameters[preferred.getId()] = preferred
        yard.getStack("A", 0, 1).addParameter(preferred)
        plan = yard.planContainerShift("TARGET", max_moves=1)
        self.assertEqual(plan.moves, (ContainerShiftMove("APPROACH", ("A", 0, 0, 0), ("A", 1, 2, 0)),))
        self.replay(yard, plan)

    def test_staging_matches_assignment_with_the_configured_stacking_start(self):
        yard = Yard([make_block("A", slots=4)], heuristic_settings=NEUTRAL_HEURISTICS,
                   stacking_start_by_block={"A": StackingStartPreference("slot", 4, 1, enabled=True)})
        register(yard, "R", "RTG")
        stock(yard, "TARGET", 0, 0, 0)
        stock(yard, "BLOCKER", 0, 0, 1)
        before = snapshot(yard)
        move, = yard.planContainerShift("TARGET").moves
        self.assertEqual(move.destination, ("A", 0, 3, 0))
        self.assertEqual(snapshot(yard), before)
        blocker, _ = yard.removeTopContainer(yard.getBlockByID("A"), 0, 0, 1, "BLOCKER")
        assignment = yard.assignContainer(blocker, forced_equipment_code="R")
        self.assertEqual(move.destination, assignment.getBestCoordinate())

    def test_block_priority_ranks_destinations_within_the_same_parameter_group(self):
        yard = Yard([make_block("A", slots=2), make_block("B")], heuristic_settings=NEUTRAL_HEURISTICS,
                    block_priority_multipliers={"B": 5})
        register(yard, "L", "SL")
        stock(yard, "TARGET", 0, 0, 0)
        stock(yard, "BLOCKER", 0, 0, 1)
        self.assertEqual(yard.planContainerShift("TARGET").moves[0].destination, ("B", 0, 0, 0))

        preferred = make_parameter(principal="LINE", principal_score="10")
        yard.parameters[preferred.getId()] = preferred
        yard.getStack("A", 0, 1).addParameter(preferred)
        self.assertEqual(yard.planContainerShift("TARGET").moves[0].destination, ("A", 0, 1, 0))

    def test_staging_uses_the_configured_occupied_access_heuristic(self):
        yard = Yard([make_block("A", rows=2, slots=3)], heuristic_settings=NEUTRAL_HEURISTICS,
                    border_access_policies={"A": BlockBorderAccessPolicy(below=False, left=False, right=False)},
                    feasibility_settings=FeasibilitySettings(equipment_access=False, preserve_future_access=False,
                                                            slot_adjacency_mode="off"))
        register(yard, "L", "SL")
        stock(yard, "TARGET", 0, 2, 0)
        stock(yard, "BLOCKER", 0, 2, 1)
        stock(yard, "BACK", 1, 0, 0)
        self.assertEqual(yard.planContainerShift("TARGET").moves[0].destination, ("A", 0, 0, 0))

        yard.feasibility.settings = replace(yard.feasibility.settings, preserve_occupied_access_mode="heuristic")
        plan = yard.planContainerShift("TARGET")
        self.assertEqual(plan.moves[0].destination, ("A", 0, 1, 0))
        self.replay(yard, plan)

    def test_backtracks_to_free_a_compatible_staging_pair(self):
        yard = Yard([make_block("A", tiers=2)], removed_slots_input=[("A", 0, 5)],
                   feasibility_settings=FeasibilitySettings(max_support_weight_percent=110))
        register(yard, "R", "RTG")
        stock(yard, "TARGET", 0, 1, 0, size="40")
        stock(yard, "LID", 0, 1, 1, size="40")
        stock(yard, "LEFT", 0, 2, 0)
        stock(yard, "RIGHT", 0, 3, 0)
        self.assertIsNone(yard.planContainerShift("TARGET", max_moves=2))
        plan = yard.planContainerShift("TARGET", max_moves=3)
        self.assertEqual({move.container_id for move in plan.moves[:2]}, {"LEFT", "RIGHT"})
        self.assertEqual(plan.moves[2], ContainerShiftMove("LID", ("A", 0, 1, 1), ("A", 0, 3, 0)))
        self.replay(yard, plan)

    def test_auto_selection_uses_reach_stacker_when_it_can_pick_up_without_shifts(self):
        yard = Yard(
            [make_block("A", rows=2)],
            border_access_policies={"A": BlockBorderAccessPolicy(below=False, left=False, right=False)},
        )
        register(yard, "L", "SL")
        register(yard, "RS", "RS")
        stock(yard, "APPROACH", 0, 0, 0)
        stock(yard, "SUPPORT", 1, 0, 0)
        stock(yard, "TARGET", 1, 0, 1)
        self.assertIsNone(yard.planContainerShift("TARGET", "L", max_moves=0))
        plan = yard.planContainerShift("TARGET", max_moves=0)
        self.assertEqual((plan.equipment_code, plan.moves), ("RS", ()))

    def test_invalid_input_and_unmovable_placeholder(self):
        yard = Yard([make_block("A")])
        stock(yard, "TARGET", 0, 0, 0)
        self.assertIsNone(yard.planContainerShift("TARGET"))
        register(yard, "R", "RTG")
        with self.assertRaisesRegex(ValueError, "Container .* is not registered"):
            yard.planContainerShift("UNKNOWN")
        with self.assertRaisesRegex(ValueError, "Equipment .* is not registered"):
            yard.planContainerShift("TARGET", "UNKNOWN")
        stock(yard, "UPPER", 0, 0, 2)
        yard.anomalyCheck()
        yard.fillDummyContainer()
        trace = {}
        self.assertIsNone(yard.planContainerShift("TARGET", trace=trace))
        self.assertFalse(trace["move_limit_hit"])


if __name__ == "__main__":
    unittest.main()
