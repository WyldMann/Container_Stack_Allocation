import unittest

from entities import Container, Yard
from entities.bad_yard_data import PlacementRejected
from entities.equipment import Equipment, Loader, RTG
from tests.test_parameter_evaluation import make_container, make_parameter


class EquipmentMovementTests(unittest.TestCase):
    def setUp(self):
        self.yard = Yard([
            dict(branch_id="BR", block_id=block_id, block_code=block_id,
                 slot_count="3", row_count="2", max_tier="3",
                 pos_x="0", pos_y="0")
            for block_id in ("A", "B")
        ])
        self.source = self.yard.getBlockByID("A")
        self.destination = self.yard.getBlockByID("B")
        self.loader = Loader("L", ("A", 0, 0))
        self.yard.master_loaders.append(self.loader)
        self.source.addLoader(self.loader)
        self.rtg = RTG("R", ("A", 0, 0))
        self.source.setRTG(self.rtg)

    def snapshot(self, equipment):
        return (equipment.getCoords(), tuple(self.source.getLoaders()),
                tuple(self.destination.getLoaders()), tuple(self.yard.master_loaders),
                self.source.getRTG(), self.destination.getRTG())

    def assert_rejected(self, equipment, coordinates, error=ValueError):
        before = self.snapshot(equipment)
        with self.assertRaises(error):
            self.yard.moveEquipment(equipment, coordinates)
        self.assertEqual(self.snapshot(equipment), before)

    def test_loader_moves_between_blocks_and_back(self):
        self.yard.moveEquipment(self.loader, ("B", 1, 2))
        self.assertEqual(self.loader.getCoords(), ("B", 1, 2))
        self.assertEqual(self.source.getLoaders(), [])
        self.assertEqual(self.destination.getLoaders(), [self.loader])
        self.assertEqual(self.yard.master_loaders, [self.loader])
        self.yard.moveEquipment(self.loader, ("A", 0, 1))
        self.assertEqual(self.loader.getCoords(), ("A", 0, 1))
        self.assertEqual(self.source.getLoaders(), [self.loader])
        self.assertEqual(self.destination.getLoaders(), [])

    def test_same_block_moves_preserve_membership(self):
        for equipment in (self.loader, self.rtg):
            with self.subTest(equipment=equipment.getCode()):
                before = self.snapshot(equipment)[1:]
                self.yard.moveEquipment(equipment, ("A", 1, 2))
                self.assertEqual(equipment.getCoords(), ("A", 1, 2))
                self.assertEqual(self.snapshot(equipment)[1:], before)

    def test_rtg_cannot_change_blocks(self):
        self.assert_rejected(self.rtg, ("B", 0, 0))

    def test_outside_grid_positions_preserve_same_block_membership(self):
        for equipment in (self.loader, self.rtg):
            before = self.snapshot(equipment)[1:]
            for row_index, slot_index in ((-1, 0), (2, 0), (0, -1), (0, 3), (-5, 20)):
                with self.subTest(equipment=equipment.getCode(), row_index=row_index, slot_index=slot_index):
                    self.yard.moveEquipment(equipment, ("A", row_index, slot_index))
                    self.assertEqual(equipment.getCoords(), ("A", row_index, slot_index))
                    self.assertEqual(self.snapshot(equipment)[1:], before)

    def test_loader_can_change_blocks_to_outside_grid_position(self):
        self.yard.moveEquipment(self.loader, ("B", -1, 5))
        self.assertEqual(self.loader.getCoords(), ("B", -1, 5))
        self.assertEqual(self.source.getLoaders(), [])
        self.assertEqual(self.destination.getLoaders(), [self.loader])
        self.assertEqual(self.yard.master_loaders, [self.loader])
        self.yard.moveEquipment(self.loader, ("A", 0, 0))
        self.assertEqual(self.loader.getCoords(), ("A", 0, 0))
        self.assertEqual(self.source.getLoaders(), [self.loader])
        self.assertEqual(self.destination.getLoaders(), [])

    def test_invalid_destinations_leave_state_unchanged(self):
        for equipment in (self.loader, self.rtg):
            for row_index, slot_index in ((True, 0), (0, False), (1.5, 0), (0, 1.5),
                              ("1", 0), (0, None)):
                with self.subTest(equipment=equipment.getCode(), row_index=row_index, slot_index=slot_index):
                    self.assert_rejected(equipment, ("A", row_index, slot_index))
        self.assert_rejected(self.loader, ("UNKNOWN", 0, 0), KeyError)

    def test_unsupported_and_unregistered_equipment_are_rejected(self):
        self.assert_rejected(Equipment("E", ("A", 0, 0)),
                             ("A", 1, 1), TypeError)
        self.assert_rejected(Loader("OTHER", ("A", 0, 0)), ("B", 0, 0))
        self.assert_rejected(RTG("OTHER", ("A", 0, 0)), ("A", 0, 0))

    def test_inconsistent_source_membership_is_rejected(self):
        self.source.removeLoader(self.loader)
        self.assert_rejected(self.loader, ("B", 0, 0))
        self.source.addLoader(self.loader)
        self.source.addLoader(self.loader)
        self.assert_rejected(self.loader, ("B", 0, 0))

    def test_duplicate_destination_membership_is_rejected(self):
        self.destination.addLoader(self.loader)
        self.assert_rejected(self.loader, ("B", 0, 0))

    def test_placement_updates_loader_location_and_membership(self):
        container = Container(
            container_id="C", principal="", container_condition="", container_fill="",
            container_size="20", container_grade="", pol="", pod="", vessel="",
            voyage="", weight="100", move_time="",
        )
        self.yard.placeContainer(container, ("B", 1, 2, 0), self.loader)
        self.assertIs(self.destination.getStack(1, 2).getContainer(0), container)
        self.assertEqual(self.loader.getCoords(), ("B", 1, 2))
        self.assertEqual(self.source.getLoaders(), [])
        self.assertEqual(self.destination.getLoaders(), [self.loader])

    def test_assignment_without_equipment_uses_null_equipment(self):
        self.source.rtg = None
        self.source.removeLoader(self.loader)
        self.yard.master_loaders.clear()
        result = self.yard.assign_and_place(make_container(container_size="20"))
        self.assertIsNone(result.getBestEquipment())
        self.assertIsNone(result.getDistances()[0])
        self.assertEqual(len(self.yard.containers), 1)
        self.assertFalse(self.yard.hasEquipment())

    def test_assignment_borrows_loader_from_nearest_block(self):
        yard = Yard(
            [dict(branch_id="BR", block_id=block_id, block_code=block_id,
                  slot_count="1", row_count="1", max_tier="3", pos_x=str(x), pos_y="0")
             for block_id, x in (("A", 0), ("B", 5), ("C", 10))],
            removed_slots_input=[("B", 0, 0), ("C", 0, 0)],
            equipment_input=[dict(equipment_code=code, equipment_type="SL") for code in ("FAR", "NEAR")],
            equipment_locations_input={"FAR": ("BR", "C", 0, 0), "NEAR": ("BR", "B", 0, 0)},
        )
        result = yard.assign_and_place(make_container(container_size="20"))
        self.assertEqual(result.getBestCoordinate(), ("A", 0, 0, 0))
        self.assertEqual(result.getBestEquipment().getCode(), "NEAR")
        self.assertEqual(result.getBestEquipment().getCoords(), ("A", 0, 0))

    def test_forced_rtg_limits_search_before_selecting_the_best_parameter_score(self):
        parameter = make_parameter(and_score="2")
        self.yard.parameters[parameter.getId()] = parameter
        self.destination.getStack(0, 0).addParameter(parameter)
        container = make_container(container_size="20")
        self.assertEqual(self.yard.assignContainer(container).getBestCoordinate(), ("B", 0, 0, 0))

        for trace in (None, {}):
            with self.subTest(traced=trace is not None):
                result = self.yard.assignContainer(container, forced_equipment_code=" r ", trace=trace)
                self.assertEqual(result.max_parameter_score, 0)
                self.assertEqual({coord[0] for coord in result.getCoords()}, {"A"})
                self.assertEqual(set(result.getEquipments()), {self.rtg})
                for (_, row, slot, _), distance in zip(result.getCoords(), result.getDistances()):
                    self.assertEqual(distance, self.rtg.inBlockDistance(row, slot))
                if trace is not None:
                    self.assertEqual(trace["rejections"]["no_available_equipment"], 6)

    def test_unknown_forced_equipment_rejects_assignment(self):
        with self.assertRaisesRegex(PlacementRejected, "not registered in this yard"):
            self.yard.assign_and_place(make_container(container_size="20"), forced_equipment_code="UNKNOWN")
        self.assertEqual(self.yard.containers, {})
        self.assertEqual(self.loader.getCoords(), ("A", 0, 0))

    def test_yard_equipment_gets_a_location_on_first_placement(self):
        block = dict(block_id="A", block_code="A", row_count="2", slot_count="3",
                     max_tier="3", pos_x="0", pos_y="0")
        yard = Yard(
            [block | dict(branch_id="BR"), block | dict(branch_id="OTHER", block_id="B")],
            equipment_input=[dict(equipment_code=kind, equipment_type=kind, branch_id="BR")
                             for kind in ("RS", "SL", "RTG")],
        )
        destination = yard.getBlockByID("A")
        self.assertEqual(destination.getLoaders(), [])
        self.assertIsNone(destination.getRTG())
        self.assertFalse(yard.canServeBlock(yard.getBlockByID("B")))

        container = make_container(container_size="20")
        recommended = yard.assignContainer(container)
        self.assertEqual(recommended.getBestCoordinate()[0], "A")
        self.assertEqual(recommended.getBestEquipment().getCode(), "RS")
        result = yard.assignContainer(container, forced_equipment_code="SL")
        loader = result.getBestEquipment()
        self.assertEqual(loader.getCoords(), ("", -1, -1))
        self.assertEqual(destination.getLoaders(), [])
        yard.placeContainerWithAssignResult(result)
        self.assertEqual(loader.getCoords(), result.getBestCoordinate()[:3])
        self.assertEqual(destination.getLoaders(), [loader])
        with self.assertRaisesRegex(ValueError, "assigned branch"):
            yard.moveEquipment(loader, ("B", 0, 0))


if __name__ == "__main__":
    unittest.main()
