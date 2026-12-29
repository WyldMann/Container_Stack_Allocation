import math
import warnings
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from copy import copy
from itertools import chain

from config import FeasibilitySettings, HeuristicSettings
from config.application.heuristic_settings import STACKING_START_AXES, BlockStackingStart, StackingStartPreference

from .assign_result import AssignResult, CandidateEvaluation
from .heuristic_model import HeuristicModel
from .container import Container, DummyContainer
from .parameter import Parameter
from .equipment import RTG,Loader,Equipment
from .stack import Stack
from .block import Block
from .feasibility import PlacementFeasibility, PlacementProposal, BlockBorderAccessPolicy
from .feasibility.equipment_access import EquipmentAccessContext, EquipmentAccessResult, ReceivingLocation
from .feasibility.placement_proposal import PlacementCoordinates, StackCoordinates
from .shift_planner import (
    DEFAULT_SHIFT_MAX_MOVES, DEFAULT_SHIFT_MAX_PLACEMENT_CHECKS, DEFAULT_SHIFT_MAX_STATES,
    ContainerShiftPlan, plan_container_shift,
)

from .bad_yard_data import BadYardData, PlacementRejected

# in this scope, there's only one yard
class Yard:
    blocks_by_id: dict[str,Block]
    blocks_by_code: dict[tuple[str,str], Block] # {(branch_id, block_code): Block}
    parameters: dict[str,Parameter]
    bad_data: BadYardData
    containers: dict[str,Container]
    master_loaders: list[Loader]
    model: HeuristicModel

    #block and parameters input: {"args":"values",...}
    #removed_slots_input: [(block_id, row_index, slot_index),...]
    #yard planning: {parameter_id:[(block_id, row_index, slot_index),...],...}
    def __init__(self,
                 yard_blocks_input: list[dict[str,str]],
                 removed_slots_input: list[tuple[str,int,int]] | None = None,
                 parameters_input: list[dict[str,str]] | None = None,
                 yard_planning_input: dict[str,list[tuple[str,int,int]]] | None = None,
                 containers_input: list[dict[str,str]] | None = None,
                 equipment_input: list[dict[str,str]] | None = None,
                 equipment_locations_input:dict[str,tuple[str,str,int,int]] | None = None,
                 border_access_policies: dict[str, BlockBorderAccessPolicy] | None = None,
                 feasibility_settings: FeasibilitySettings | None = None,
                 heuristic_settings: HeuristicSettings | None = None,
                 stacking_start_by_block: dict[str, BlockStackingStart | StackingStartPreference] | None = None,
                 block_priority_multipliers: dict[str, float] | None = None,
                 equipment_scope: str = "yard") -> None:

        if removed_slots_input is None: removed_slots_input = []
        if parameters_input is None: parameters_input = []
        if yard_planning_input is None: yard_planning_input = {}
        if containers_input is None: containers_input = []
        if equipment_input is None: equipment_input = []
        if equipment_locations_input is None: equipment_locations_input = {}

        self.feasibility = PlacementFeasibility(settings=feasibility_settings)
        self.model = HeuristicModel(settings=heuristic_settings)
        self.equipment_scope = equipment_scope
        self.stacking_start_by_block = {
            block_id: BlockStackingStart.from_preference(start) if isinstance(start, StackingStartPreference) else start
            for block_id, start in (stacking_start_by_block or {}).items()
        }
        self.block_priority_multipliers = dict(block_priority_multipliers or {})
        self.border_access_policies = (
            dict(border_access_policies) if border_access_policies is not None else {}
        )

        self.bad_data = BadYardData(sum(len(yp) for yp in yard_planning_input.values()),len(containers_input))

        # initialize blocks and constructs 2 dict attributes to keep track
        self.blocks_by_id = {}
        self.blocks_by_code = {}

        for record in yard_blocks_input:
            block = self.bad_data.validateBlockAndRecord(
                record, self.blocks_by_id, self.blocks_by_code
            )
            if block is None:
                continue
            self.blocks_by_id[block.getId()] = block
            self.blocks_by_code[(block.getBranch(),block.getCode())] = block

        # remove the slots as per input
        for location in removed_slots_input:
            stack = self.bad_data.validateRemovedSlotAndRecord(
                location, self.blocks_by_id
            )
            if stack is not None:
                stack.makeVoid()

        # Yard membership can be known before equipment has a block location.
        self.equipment_roster: dict[tuple[str, str], str] = {}
        self.master_loaders = []
        self.inputEquipment(equipment_input, equipment_locations_input)

        # initializes and stores Parameters
        self.parameters = {}
        for record in parameters_input:
            parameter = self.bad_data.validateParameterAndRecord(
                record, self.parameters
            )
            if parameter is not None:
                self.parameters[parameter.getId()] = parameter

        # add parameters into stacks
        for parameter_id, locations in yard_planning_input.items():
            for location in locations:
                validated = self.bad_data.validateYardPlanningAndRecord(
                    parameter_id, location, self.parameters, self.blocks_by_id
                )
                if validated is None:
                    continue
                parameter, stack = validated
                stack.addParameter(parameter)

        # input containers already in the batabase
        self.containers = {}
        self._next_dummy_number = 1
        self.addContainerInputs(Container(**({"container_size": ""} | inp)) for inp in containers_input)

        self.anomalyCheck()
        # self.fillDummyContainer()

    def inputEquipment(self,
                       equipment_input: list[dict[str,str]],
                       equipment_locations_input: dict[str,tuple[str,str,int,int]]):
        yard_branches = {block.getBranch() for block in self.blocks_by_id.values()}
        registered_codes = {
            loader.getCode() for loader in self.master_loaders
        }
        registered_codes.update(
            block.rtg.getCode()
            for block in self.blocks_by_id.values()
            if block.rtg is not None
        )

        for equipment in equipment_input:

            equipment_code = equipment["equipment_code"]
            equipment_type = equipment["equipment_type"]
            assigned_branch = equipment.get("branch_id", "")
            if assigned_branch:
                self.equipment_roster.setdefault((assigned_branch, equipment_code), equipment_type)

            if equipment_code in registered_codes:
                warnings.warn(
                    f"Duplicate equipment ID {equipment_code!r}; "
                    "record skipped. Existing equipment retained.",
                    UserWarning,
                    stacklevel=2,
                )
                continue

            location = equipment_locations_input.get(equipment_code)
            if location is None:
                if assigned_branch and assigned_branch in yard_branches and equipment_type and equipment_type != "RTG":
                    self.master_loaders.append(Loader(
                        equipment_code, equipment_type=equipment_type, yard_branch=assigned_branch,
                    ))
                    registered_codes.add(equipment_code)
                continue
            branch_id, block_code, row_index, slot_index = location
            if assigned_branch and assigned_branch != branch_id:
                continue
            block = self.blocks_by_code.get((branch_id, block_code))
            if block is None:
                continue
            coordinates = (block.getId(), row_index, slot_index)

            # if equipment is RTG
            # assumes there's only one RTG
            if equipment_type == "RTG":
                block.rtg = RTG(equipment_code, coordinates)

            # if equipment is loader
            # can be more than one loader in one block
            else:
                loader = Loader(equipment_code, coordinates, equipment_type=equipment_type)
                block.addLoader(loader)
                self.master_loaders.append(loader)

            registered_codes.add(equipment_code)
            self.equipment_roster[(branch_id, equipment_code)] = equipment_type

    def loadersByBlockID(self,block_id: str) -> list[Loader]:
        return [loader for loader in self.master_loaders if loader.getCoords()[0] == block_id]

    def getBadData(self) -> BadYardData: return self.bad_data

    def getBlockByID(self, block_id:str) -> Block:
        return self.blocks_by_id[block_id]
    def getBlockByCode(self, branch_id:str,block_code:str) -> Block:
        return self.blocks_by_code[(branch_id,block_code)]

    def getBlockBranchCodebyID(self, block_id:str) -> tuple[str,str]:
        return self.blocks_by_id[block_id].getBranch(), self.blocks_by_id[block_id].getCode()
    def getBlockIDbyCode(self, branch_id:str,block_code:str) -> str:
        return self.blocks_by_code[(branch_id,block_code)].getId()

    def addContainerInputs(self, containers) -> None:
        """Import nominal tiers first, then restore overflow tiers from bottom to top."""
        overflow = []
        for container in containers:
            if not self.bad_data.incomplete_existing_container.validateExistingAndRecord(container):
                continue
            try:
                branch, code, row, slot, tier = container.getCoordsInt()
                block = self.getBlockByCode(branch, code)
                if row < 0 or slot < 0:
                    raise IndexError
                stack = block.getStack(row, slot)
            except (KeyError, IndexError, TypeError, ValueError):
                self.addContainerInput(container)
                continue
            if tier >= stack.getMaxTier() and stack.getMode() != "X":
                overflow.append((tier, container))
            else:
                self.addContainerInput(container)
        for _, container in sorted(overflow, key=lambda item: item[0]):
            self.addContainerInput(container)

    def addContainerInput(self, container: Container):
        def reject():
            self.bad_data.addContainerCoordsInvalid(container)

        # Validate coordinates and both slots before modifying yard state.
        try:
            if not self.bad_data.validateExistingContainerIDAndRecord(
                container, self.containers,
            ):
                return

            branch_id, block_code, row_index, slot_index, tier_index = container.getCoordsInt()
            block = self.getBlockByCode(branch_id, block_code)
            rows = block.getSlots()
            container_size = container.getContSize()

            if container_size not in ("20", "40"):
                reject()
                return

            if not 0 <= row_index < len(rows):
                reject()
                return

            if not 0 <= slot_index < len(rows[row_index]):
                reject()
                return

            # A 40-foot container uses an odd zero-based anchor and
            # the immediately preceding slot.
            if container_size == "40":
                if slot_index == 0 or slot_index % 2 == 0:
                    reject()
                    return
                slots = (slot_index, slot_index - 1)
            else:
                slots = (slot_index,)

            stacks = [block.getStack(row_index, index) for index in slots]

            for stack in stacks:
                if not 0 <= tier_index <= len(stack.getContainers()):
                    reject()
                    return

                if stack.getMode() not in ("0", container_size):
                    reject()
                    return

                # Floating containers may exist in a stack whose mode
                # is still "0", so inspect its contents as well.
                if any(
                    item is not None and not isinstance(item, DummyContainer)
                    and item.getContSize() != container_size
                    for item in stack.getContainers()
                ):
                    reject()
                    return

        except (KeyError, IndexError, TypeError, ValueError):
            reject()
            return

        occupants: list[Container] = []
        for stack in stacks:
            if tier_index == len(stack.getContainers()):
                continue
            occupant = stack.getContainer(tier_index)
            if occupant is not None:
                occupants.append(occupant)

        dummy = next((item for item in occupants if isinstance(item, DummyContainer)), None)
        if dummy is not None:
            # A correction must match the entire footprint of the placeholder.
            if len(occupants) != len(stacks) or any(item is not dummy for item in occupants):
                reject()
                return
            for stack in stacks:
                stack.replaceContainer(container, tier_index)
            if not dummy.is_placeholder:
                self.containers.pop(dummy.getId(), None)
            self.containers[container.getId()] = container
            self.anomalyCheck()
            return

        if occupants:
            if container_size == "40":
                # Preserve existing containers, including when only
                # the partner slot is occupied.
                for existing in set(occupants):
                    self.bad_data.addOverlappingContainer(container, existing)
                return

            existing = occupants[0]

            if container.getMoveTime() < existing.getMoveTime():
                self.bad_data.addOverlappingContainer(container, existing)
                return

            # Incoming 20-foot container wins on newer or equal time.
            stacks[0].replaceContainer(container, tier_index)
            del self.containers[existing.getId()]
            self.containers[container.getId()] = container
            self.bad_data.addOverlappingContainer(existing, container)
            return

        # Every destination has passed validation and is empty.
        for stack in stacks:
            if tier_index >= stack.getMaxTier():
                stack.addContainer(container, tier_index, allow_overcapacity=True)
            else:
                stack.addContainer(container, tier_index)

        self.containers[container.getId()] = container

    @contextmanager
    def _placementTransaction(
        self,
        container: Container,
        stacks: list[Stack],
        movement: tuple[Equipment, Block | None, Block] | None,
    ):
        stack_before = [
            (stack, list(stack.getContainers()), stack.getMode())
            for stack in stacks
        ]
        registry_before = dict(self.containers)
        coords_before = container.getCoordsStr()
        coords_values_before = list(coords_before)

        equipment_snapshot = None
        if movement is not None:
            equipment, source, destination = movement
            blocks = {
                block.getId(): block
                for block in (source, destination)
                if block is not None
            }
            equipment_snapshot = (
                equipment,
                equipment.getCoords(),
                list(self.master_loaders),
                [(block, list(block.getLoaders())) for block in blocks.values()],
            )

        try:
            yield
        except Exception:
            # Restore directly without calling update methods that may fail.
            for stack, contents, mode in stack_before:
                stack.containers[:] = contents
                stack.mode = mode
            self.containers.clear()
            self.containers.update(registry_before)
            coords_before[:] = coords_values_before
            container.coordinates_str = coords_before
            if equipment_snapshot is not None:
                equipment, equipment_before, master_before, membership_before = equipment_snapshot
                equipment.coordinates = equipment_before
                self.master_loaders[:] = master_before
                for block, loaders in membership_before:
                    block.loaders[:] = loaders
            raise

    def _commitPlacement(
        self,
        container: Container,
        proposal: PlacementProposal,
        movement: tuple[Equipment, Block | None, Block] | None = None,
    ) -> None:
        stacks = [self.getStack(*coordinate) for coordinate in proposal.footprint]
        with self._placementTransaction(container, stacks, movement):
            for stack in stacks:
                if proposal.tier_index >= stack.getMaxTier():
                    stack.addContainer(container, proposal.tier_index, allow_overcapacity=True)
                else:
                    stack.addContainer(container, proposal.tier_index)
            container.setCoordsInt(
                self.getBlockBranchCodebyID(proposal.block_id)
                + (proposal.row_index, proposal.slot_index, proposal.tier_index)
            )
            self.addContainer(container)
            if movement is not None:
                self.moveEquipment(
                    movement[0],
                    (proposal.block_id, proposal.row_index, proposal.slot_index),
                )

    def addContainerByCoords(self, container, coordinates):
        proposal = self.bad_data.validateInboundDestination(
            container,
            coordinates,
            blocks_by_id=self.blocks_by_id,
            registered_containers=self.containers,
            feasibility=self.feasibility,
            border_policies=self.border_access_policies,
            master_loaders=self.master_loaders,
            equipment_scope=self.equipment_scope,
        )
        self._commitPlacement(container, proposal)

    def addContainer(self,container):
        self.containers[container.getId()] = container

    def planContainerShift(
        self, container_id: str, equipment_code: str | None = None, *,
        max_moves: int = DEFAULT_SHIFT_MAX_MOVES, max_states: int = DEFAULT_SHIFT_MAX_STATES,
        move_equipment: dict[tuple[str, int], str] | None = None, pickup_equipment_code: str | None = None,
        trace: dict | None = None, max_placement_checks: int = DEFAULT_SHIFT_MAX_PLACEMENT_CHECKS,
        protected_pickups: dict[str, str] | None = None, rtg_same_slot: bool = False,
    ) -> ContainerShiftPlan | None:
        """Plan a minimum-length sequence of relocations to expose a container for pickup.

        Automatic selection considers equipment for each relocation and for pickup.
        An explicit equipment code serves as the default for both. Use pickup_equipment_code
        to fix the final pickup independently and move_equipment to fix individual moves
        by container ID and one-based move occurrence.
        RTGs stay in their block and loaders may relocate within the branch.
        Set rtg_same_slot to also restrict an RTG relocation to the source slot column.
        Each lift's feasible destinations use the inbound assignment ranking for
        the layout after that lift.
        Protected pickups keep their current position and pickup access.

        An empty sequence means the target is already accessible. Return None
        if no sequence fits max_moves, or raise ShiftSearchLimitExceeded if
        max_states or max_placement_checks is reached first. Invalid input raises ValueError.
        When supplied, trace records whether the move limit cut the search short.
        Coordinates are (block ID, zero-based row, slot, tier).
        """
        return plan_container_shift(self, container_id, equipment_code, max_moves, max_states,
                                    move_equipment=move_equipment, pickup_equipment_code=pickup_equipment_code,
                                    trace=trace, max_placement_checks=max_placement_checks,
                                    protected_pickups=protected_pickups, rtg_same_slot=rtg_same_slot)

    def anomalyCheck(self) -> None:
        anomalous_stacks = []
        stacks_with_dummy_containers = []
        for block in self.blocks_by_id.values():
            for row in block.getSlots():
                for stack in row:
                    if stack.anomaly():
                        anomalous_stacks.append(stack)
                    if stack.getDummyTiers():
                        stacks_with_dummy_containers.append(stack)
        self.bad_data.anomalous_stacks[:] = anomalous_stacks
        self.bad_data.stacks_with_dummy_containers[:] = stacks_with_dummy_containers

    # Disabled: unused repair leaves stack modes inconsistent with contents.
    # def fixAnomalies(self):
    #     while len(self.bad_data.getAnomalousStacks()) != 0:
    #         self.bad_data.popAnomalousStack().normalize()

    def fillDummyContainer(self) -> None:
        """Repair stacks recorded by the latest anomaly check.

        Run another anomaly check to refresh the report after repair.
        """
        for stack in self.bad_data.getAnomalousStacks():
            block_id, _, _ = stack.getCoords()
            self._fillStackGaps(self.getBlockByID(block_id), stack)

    def addDummyOnTop(self, block: Block, row: int, slot: int, *, pair: bool = False,
                      reserved_ids: Collection[str] = ()) -> tuple[int, list[Stack]]:
        """Place a 20 ft dummy on the selected stack or a 40 ft dummy across its pair."""
        slots = block.getSlots()[row]
        stack = slots[slot]
        tier = stack.occupiedHeight()
        footprint = [stack]
        if pair:
            partner = self._pairedStack(slots, slot)
            if partner is None:
                raise ValueError("Select a complete slot pair for a 40 ft dummy container.")
            footprint = [stack, partner] if stack.getEven() else [partner, stack]
        if any(member.getMode() == "X" for member in footprint):
            raise ValueError("A dummy container cannot be added to a removed stack.")
        if pair and any(member.occupiedHeight() != tier for member in footprint):
            raise ValueError("Both slots must have the same stack height for a 40 ft dummy container.")
        if any(tier >= member.getMaxTier() for member in footprint):
            raise ValueError("There is no tier available above the selected stack.")
        if not pair and tier and self._spansPair(stack.getContainerOrRaise(tier - 1)):
            raise ValueError("A 20 ft dummy cannot be added above a 40 ft container.")

        number = self._next_dummy_number
        while f"DUMMY-YARD-{number}" in self.containers or f"DUMMY-YARD-{number}" in reserved_ids:
            number += 1
        container_id = f"DUMMY-YARD-{number}"
        self._next_dummy_number = number + 1
        self._putDummyTier(block, row, footprint[-1].getCoords()[2], tier, footprint, container_id=container_id)
        for member in footprint:
            member.setMode(self._stackMode(member.getContainers()))
        self.anomalyCheck()
        return tier, footprint

    def removeTopContainer(self, block: Block, row: int, slot: int, tier: int,
                           container_id: str | None) -> tuple[Container, list[Stack]]:
        """Remove the confirmed top container from every slot it occupies."""
        slots = block.getSlots()[row]
        stack = slots[slot]
        if not stack.occupiedHeight():
            raise ValueError("The selected stack is empty.")
        if stack.occupiedHeight() != tier + 1:
            raise ValueError("The top container changed. Select the stack again.")
        top = stack.getContainerOrRaise(tier)
        placeholder = isinstance(top, DummyContainer) and top.is_placeholder
        if container_id != (None if placeholder else top.getId()):
            raise ValueError("The top container changed. Select the stack again.")

        footprint = self._topFootprint(slots, slot, tier)
        for member in footprint:
            member.removeContainer(tier)
        for member in footprint:
            if member.getMode() == "X":
                continue
            member.setMode(self._stackMode(member.getContainers()))
        if not placeholder:
            self.containers.pop(top.getId(), None)
        self.anomalyCheck()
        return top, footprint

    @staticmethod
    def _pairedStack(slots: list[Stack], slot: int) -> Stack | None:
        partner_slot = slot + 1 if slots[slot].getEven() else slot - 1
        return slots[partner_slot] if partner_slot < len(slots) else None

    def _topFootprint(self, slots: list[Stack], slot: int, tier: int) -> list[Stack]:
        stack = slots[slot]
        top = stack.getContainerOrRaise(tier)
        if self._spansPair(top):
            partner = self._pairedStack(slots, slot)
            if partner is None or partner.occupiedHeight() != tier + 1 or partner.getContainer(tier) is not top:
                raise ValueError("Both slots must share the same top container to edit a 40 ft stack.")
            return [stack, partner] if stack.getEven() else [partner, stack]
        return [stack]

    @staticmethod
    def _spansPair(container: Container) -> bool:
        return container.spans_pair if isinstance(container, DummyContainer) else container.getContSize() == "40"

    @staticmethod
    def _stackMode(contents: list[Container | None]) -> str:
        sizes = set()
        for item in contents:
            if isinstance(item, DummyContainer):
                sizes.add("40" if item.spans_pair else "20")
            elif item is not None:
                sizes.add(item.getContSize())
        return "mixed" if len(sizes) > 1 else next(iter(sizes), "0")

    def _putDummyTier(self, block: Block, row: int, anchor: int, tier: int, footprint: list[Stack], *,
                      container_id: str | None = None) -> None:
        dummy = DummyContainer(spans_pair=len(footprint) == 2, container_id=container_id)
        dummy.setCoordsInt((block.getBranch(), block.getCode(), row, anchor, tier))
        for member in footprint:
            member.replaceContainer(dummy, tier)
        if container_id is not None:
            self.addContainer(dummy)

    def _fillStackGaps(self, block: Block, stack: Stack) -> None:
        contents = stack.getContainers()
        real_tiers = [(tier, item) for tier, item in enumerate(contents)
                      if item is not None and not isinstance(item, DummyContainer)]
        if not real_tiers:
            return
        top_tier, top = real_tiers[-1]
        gaps = [tier for tier in range(top_tier) if stack.isTierEmpty(tier)]
        if not gaps:
            return
        size = top.getContSize()
        if size not in ("20", "40") or any(item.getContSize() != size for _, item in real_tiers):
            return

        _, row, slot = stack.getCoords()
        anchor = slot
        footprint = [stack]
        if size == "40":
            anchor = slot + 1 if stack.getEven() else slot
            partner_slot = anchor if stack.getEven() else anchor - 1
            slots = block.getSlots()[row]
            if partner_slot >= len(slots):
                return
            partner = slots[partner_slot]
            # Both slots must already share the same records at each occupied tier.
            if partner.getContainers() != contents:
                return
            footprint.append(partner)
        if any(member.getMode() not in ("0", size) for member in footprint):
            return

        for tier in gaps:
            self._putDummyTier(block, row, anchor, tier, footprint)
        for member in footprint:
            member.setMode(size)

    def distanceBetweenBlock(self, first_block_id: str, second_block_id: str) -> float:
        block1 = self.blocks_by_id[first_block_id]
        block2 = self.blocks_by_id[second_block_id]
        return math.sqrt((block1.getPosX() - block2.getPosX()) ** 2 + (block1.getPosY() - block2.getPosY()) ** 2)

    def getStack(self, block_id: str, row_index: int, slot_index:int) -> Stack:
        return self.getBlockByID(block_id).getStack(row_index, slot_index)

    def canServeBlock(self, block: Block) -> bool:
        return block.getRTG() is not None or bool(self.loadersForBlock(block))

    def loaderCanWorkInBlock(self, loader: Loader, block: Block) -> bool:
        return loader.canWorkInBlock(block.getId(), block.getBranch(), self.equipment_scope)

    def loadersForBlock(self, block: Block) -> list[Loader]:
        loaders = block.getLoaders() if self.equipment_scope == "block" else self.master_loaders
        return [loader for loader in loaders if self.loaderCanWorkInBlock(loader, block)]

    def hasEquipment(self) -> bool:
        return bool(self.master_loaders) or any(block.getRTG() is not None for block in self.blocks_by_id.values())

    def hasReachStacker(self, block: Block | None = None) -> bool:
        loaders = self.master_loaders if block is None else self.loadersForBlock(block)
        return any(loader.is_reach_stacker for loader in loaders)

    def _resolve_forced_equipment(self, code: str) -> Equipment:
        if not isinstance(code, str) or not code.strip():
            raise PlacementRejected("A forced equipment code must be a non-empty string.")
        normalized_code = code.strip().upper()
        registered = chain(self.master_loaders, (block.getRTG() for block in self.blocks_by_id.values()))
        matches = [
            equipment for equipment in registered
            if equipment is not None and equipment.getCode().strip().upper() == normalized_code
        ]
        if not matches:
            raise PlacementRejected(f"Equipment {code!r} is not registered in this yard.")
        if len(matches) > 1:
            raise PlacementRejected(f"Equipment code {code!r} matches multiple machines in this yard.")
        return matches[0]

    def findCoordsCandidates(
        self, container: Container, *, rejection_counts: dict[str, int] | None = None,
        equipment_access_results: dict[tuple[str, int, int, int], EquipmentAccessResult] | None = None,
        require_equipment: bool = False, forced_equipment: Equipment | None = None,
    ) -> tuple[float, dict[str, float], list[tuple[str, int, int, int]]]:
        """Find the highest eligible parameter group without ranking its coordinates."""
        parameter_scores = self._assignmentParameterScores(container)
        groups = self._assignmentCandidateGroups(
            container, parameter_scores, rejection_counts=rejection_counts,
            require_equipment=require_equipment, forced_equipment=forced_equipment,
            equipment_only=forced_equipment is not None,
        )
        score, coordinates, access_results = next(groups, (0, [], {}))
        if equipment_access_results is not None:
            if score > 0:
                equipment_access_results.clear()
            equipment_access_results.update(access_results)
        return score, parameter_scores, coordinates

    def _assignmentParameterScores(self, container: Container) -> dict[str, float]:
        scores = {str(parameter): parameter.evaluate(container) for parameter in self.parameters.values()}
        return dict(sorted(scores.items(), key=lambda item: item[1], reverse=True))

    def _assignmentCandidateGroups(
        self, container: Container, parameter_scores: dict[str, float], *,
        rejection_counts: dict[str, int] | None = None, require_equipment: bool = False,
        forced_equipment: Equipment | None = None, source: StackCoordinates | None = None,
        equipment_only: bool = False,
        before_placement_check: Callable[[], None] | None = None,
        candidate_locations: dict[str, list[tuple[int, int]] | None] | None = None,
        parameter_score: float | None = None,
        parameter_group_sizes: dict[float, int] | None = None,
    ) -> Iterator[tuple[float, list[PlacementCoordinates], dict[PlacementCoordinates, EquipmentAccessResult]]]:
        """Yield feasible coordinates by descending parameter score on the current layout."""
        def score_parameter(parameter: Parameter) -> float:
            return parameter_scores[str(parameter)]

        container_size = container.getContSize()
        score_groups: dict[float, list[tuple[Block, int, int, float | None]]] = {}
        slot_wise = self.model.settings.scan_order == "slot_wise"
        forced_rtg = forced_equipment if isinstance(forced_equipment, RTG) else None
        selected_loader = forced_equipment if isinstance(forced_equipment, Loader) else None
        forced_access = {"forced_loader": selected_loader} if equipment_only and selected_loader is not None else {}
        # The selected machine has to reach a relocation destination to set down its load.
        strict_access = {"require_destination_access": True} if source is not None else {}
        for block in self.blocks_by_id.values():
            if candidate_locations is not None and block.getId() not in candidate_locations:
                continue
            outside_rtg_block = forced_rtg is not None and block.getRTG() is not forced_rtg
            outside_loader_scope = selected_loader is not None and not self.loaderCanWorkInBlock(selected_loader, block)
            if outside_rtg_block or outside_loader_scope or (require_equipment and not self.canServeBlock(block)):
                if rejection_counts is not None and parameter_score is None:
                    reason = "no_available_equipment"
                    rejection_counts[reason] = rejection_counts.get(reason, 0) + sum(
                        len(row) for row in block.getSlots()
                    )
                continue
            locations = candidate_locations.get(block.getId()) if candidate_locations is not None else None
            candidates = block.iterStacks(slot_wise=slot_wise) if locations is None else (
                (row, slot, block.getStack(row, slot)) for row, slot in locations
            )
            for row_index, slot_index, stack in candidates:
                if (block.getId(), row_index, slot_index) == source:
                    continue
                current_score = None
                if container_size != "40" or not stack.getEven():
                    current_score = block.placementParameterScore(
                        row_index, slot_index, container_size, score_parameter,
                    )
                if parameter_score is not None and current_score != parameter_score:
                    continue
                if parameter_group_sizes is not None and current_score is not None:
                    parameter_group_sizes[current_score] = parameter_group_sizes.get(current_score, 0) + 1
                # A trace uses one group to count every rejection in scan order.
                if rejection_counts is not None:
                    group_score = 0
                elif current_score is None:
                    continue
                else:
                    group_score = current_score
                score_groups.setdefault(group_score, []).append(
                    (block, row_index, slot_index, current_score)
                )

        # Contexts belong to this read-only search and are prepared only as needed.
        access_contexts = {}
        reach_stacker_by_block = {block_id: self.hasReachStacker(block) for block_id, block in self.blocks_by_id.items()}
        for group_score in sorted(score_groups, reverse=True):
            max_score = 0
            candidate_coordinates = []
            access_results = {}
            for block, row_index, slot_index, current_score in score_groups[group_score]:
                if before_placement_check is not None:
                    before_placement_check()
                block_id = block.getId()
                reach_stacker_available = reach_stacker_by_block[block_id]
                border_policy = self.border_access_policies.get(block_id)
                if block_id not in access_contexts:
                    access_contexts[block_id] = self.feasibility.prepare_access_context(
                        block, border_policy, twenty_foot_side_access=reach_stacker_available,
                        loader_selected=selected_loader is not None, **forced_access, **strict_access,
                    )
                loader = selected_loader
                if forced_equipment is None and reach_stacker_available and block.getRTG() is None:
                    loader, _ = self.nearestEquipmentDistance(
                        block_id, row_index, slot_index, container_size=container_size,
                        access_context=access_contexts[block_id],
                    )
                result = self.feasibility.evaluate(
                    container, block, row_index, slot_index,
                    border_policy=border_policy,
                    access_context=access_contexts[block_id],
                    twenty_foot_side_access=reach_stacker_available,
                    loader=loader, **forced_access, **strict_access,
                )
                current_coords = result.coordinates
                if current_coords is None:
                    if rejection_counts is not None:
                        reason = result.rejection_reason.value
                        rejection_counts[reason] = rejection_counts.get(reason, 0) + 1
                    continue

                if current_score is None or current_score < max_score:
                    continue
                if current_score > max_score:
                    max_score = current_score
                    candidate_coordinates = []
                    access_results.clear()
                candidate_coordinates.append(current_coords)
                if result.equipment_access is not None:
                    access_results[current_coords] = result.equipment_access
            if candidate_coordinates:
                yield max_score, candidate_coordinates, access_results

    def assignContainer(
        self, container: Container, *, trace: dict | None = None, forced_equipment_code: str | None = None,
        parameter_score: float | None = None,
    ) -> AssignResult | None:
        """Find the best placement, optionally using only the specified equipment."""
        self.bad_data.validateInboundContainer(container, self.containers)
        forced_equipment = None
        if forced_equipment_code is not None:
            forced_equipment = self._resolve_forced_equipment(forced_equipment_code)
        return next(self._rankedAssignments(
            container, trace=trace, forced_equipment=forced_equipment, equipment_only=forced_equipment is not None,
            parameter_score=parameter_score,
        ), None)

    def _rankedAssignments(
        self, container: Container, *, trace: dict | None = None, forced_equipment: Equipment | None = None,
        source: StackCoordinates | None = None, equipment_only: bool = False,
        before_placement_check: Callable[[], None] | None = None,
        candidate_locations: dict[str, list[tuple[int, int]] | None] | None = None,
        parameter_score: float | None = None,
    ) -> Iterator[AssignResult]:
        """Rank placement choices for an inbound container or an already lifted container."""
        parameter_scores = self._assignmentParameterScores(container)
        rejections = {} if trace is not None else None
        groups = {} if trace is not None else None
        if trace is not None:
            trace.update(
                checked=(sum(len(row) for block in self.blocks_by_id.values() for row in block.getSlots())
                         if candidate_locations is None else sum(
                             len(locations) if locations is not None else
                             sum(len(row) for row in self.blocks_by_id[block_id].getSlots())
                             for block_id, locations in candidate_locations.items())),
                rejections=rejections,
                parameter_scores=parameter_scores,
                max_parameter_score=0,
                candidate_coordinates=[],
                parameter_group_sizes=groups,
            )

        scoring_equipment = forced_equipment
        if source is not None and forced_equipment is not None:
            scoring_equipment = copy(forced_equipment)
            scoring_equipment.coordinates = source

        for max_score, coordinates, access_results in self._assignmentCandidateGroups(
            container, parameter_scores, rejection_counts=rejections, require_equipment=self.hasEquipment(),
            forced_equipment=forced_equipment, source=source, before_placement_check=before_placement_check,
            equipment_only=equipment_only, candidate_locations=candidate_locations,
            parameter_score=parameter_score, parameter_group_sizes=groups,
        ):
            if trace is not None:
                trace.update(max_parameter_score=max_score, candidate_coordinates=coordinates)
                if parameter_score is not None:
                    trace["checked"] = groups.get(parameter_score, 0)
            ranked = self.bestCoordCandidate(
                container, coordinates, equipment_access_results=access_results, forced_equipment=scoring_equipment,
            )
            yield AssignResult(container, parameter_scores, max_score, ranked, equipment_only=equipment_only)
        if trace is not None and parameter_score is not None:
            trace["checked"] = groups.get(parameter_score, 0)

    def placeContainerWithAssignResult(self, result: AssignResult) -> None:
        self.placeContainer(
            result.container, result.getBestCoordinate(), result.getBestEquipment(), equipment_only=result.equipment_only,
        )

    def manualPlacementEquipment(self, proposal: PlacementProposal, *, preferred_first: bool = False) -> list[Equipment]:
        """List equipment that can reach a validated manual destination."""
        block = self.getBlockByID(proposal.block_id)
        rtg = block.getRTG()
        equipment = [rtg] if rtg is not None else []
        if not self.master_loaders:
            return equipment

        location = ReceivingLocation(proposal.row_index, proposal.slot_index, proposal.container_size)
        loaders = sorted(self._loadersServingPlacement(block, location), key=Equipment.getCode)
        if preferred_first and rtg is None and loaders:
            preferred, _ = self._nearestLoaderDistance(loaders, *proposal.coordinates[:3])
            loaders.remove(preferred)
            loaders.insert(0, preferred)
        equipment.extend(loaders)
        return equipment

    def placeContainerManually(self, container: Container, proposal: PlacementProposal,
                               equipment: Equipment | None = None):
        """Place within the block grid, displace occupants, and move the selected equipment."""
        self.bad_data.validateInboundContainer(container, self.containers)
        if proposal.container_size != container.getContSize():
            raise PlacementRejected("The selected footprint must match the container size.")
        block = self.blocks_by_id.get(proposal.block_id)
        if (block is None or not 0 <= proposal.row_index < len(block.getSlots())
                or not 0 <= proposal.tier_index < block.max_tier):
            raise PlacementRejected("Choose a coordinate inside the yard grid.")
        row = block.getSlots()[proposal.row_index]
        if any(not 0 <= slot < len(row) for _, _, slot in proposal.footprint):
            raise PlacementRejected("Choose a coordinate with the entire container inside the yard grid.")
        self.bad_data.validatePlacementParameters(container, block, proposal)
        movement = None
        equipment_location = (proposal.block_id, proposal.row_index, proposal.slot_index)
        if equipment is not None:
            try:
                source, destination = self.bad_data.validateEquipmentMove(
                    equipment, equipment_location,
                    blocks_by_id=self.blocks_by_id, master_loaders=self.master_loaders,
                    equipment_scope=self.equipment_scope,
                )
            except (TypeError, ValueError, KeyError) as error:
                raise PlacementRejected(str(error)) from error
            if isinstance(equipment, Loader) and equipment not in self.manualPlacementEquipment(proposal):
                raise PlacementRejected(f"{equipment.getCode()} cannot reach the selected stack.")
            movement = (equipment, source, destination)
        targets = {row[slot] for _, _, slot in proposal.footprint}
        tier = proposal.tier_index
        displaced = {
            stack.getContainer(tier) for stack in targets
            if tier < len(stack.getContainers()) and stack.getContainer(tier) is not None
        }
        updates = []
        for stack in row:
            contents = stack.getContainers()
            if stack not in targets and (tier >= len(contents) or contents[tier] not in displaced):
                continue
            changed = list(contents)
            if stack in targets:
                changed.extend([None] * max(0, tier + 1 - len(changed)))
                changed[tier] = container
            else:
                changed[tier] = None
            mode = "X" if stack.getMode() == "X" else self._stackMode(changed)
            updates.append((stack, changed, mode))

        displaced_ids = sorted(item.getId() for item in displaced if not isinstance(item, DummyContainer))
        changed_stacks = [stack for stack, _, _ in updates]
        with self._placementTransaction(container, changed_stacks, movement):
            container.setCoordsInt(self.getBlockBranchCodebyID(proposal.block_id) + proposal.coordinates[1:])
            for stack, changed, mode in updates:
                stack.containers[:] = changed
                stack.setMode(mode)
            for item in displaced:
                if self.containers.get(item.getId()) is item:
                    self.containers.pop(item.getId())
            self.addContainer(container)
            if equipment is not None:
                self.moveEquipment(equipment, equipment_location)
            self.anomalyCheck()
        return changed_stacks, displaced_ids

    def placeContainer(self, container, coordinates, equipment, *, equipment_only: bool = False):
        validated = self.bad_data.validateInboundPlacement(
            container,
            coordinates,
            equipment,
            blocks_by_id=self.blocks_by_id,
            registered_containers=self.containers,
            master_loaders=self.master_loaders,
            feasibility=self.feasibility,
            border_policies=self.border_access_policies,
            equipment_only=equipment_only,
            equipment_scope=self.equipment_scope,
        )
        movement = None if validated.equipment is None else (
            validated.equipment, validated.source_block, validated.destination_block,
        )
        self._commitPlacement(container, validated.proposal, movement)
        if isinstance(container, DummyContainer):
            self.anomalyCheck()

    def moveEquipment(
        self,
        equipment: Equipment,
        coordinates: tuple[str, int, int],
        *,
        allow_rtg_transfer: bool = False,
        explicit_relocation: bool = False,
    ) -> None:
        """Move registered equipment, including outside its block's storage grid.

        The block identifies membership; row and slot describe a simulated
        position and may be negative or beyond the block's storage dimensions.
        An explicit relocation can reassign equipment to an eligible block.
        """
        source, destination = self.bad_data.validateEquipmentMove(
            equipment,
            coordinates,
            blocks_by_id=self.blocks_by_id,
            master_loaders=self.master_loaders,
            allow_rtg_transfer=allow_rtg_transfer or explicit_relocation,
            equipment_scope="yard" if explicit_relocation else self.equipment_scope,
        )
        block_id, row_index, slot_index = coordinates
        if source is destination:
            equipment.inBlockMove(row_index, slot_index)
        elif isinstance(equipment, Loader):
            if source is not None:
                source.removeLoader(equipment)
            destination.addLoader(equipment)
            equipment.outBlockMove(block_id, row_index, slot_index)
        elif isinstance(equipment, RTG):
            assert source is not None
            source.setRTG(None)
            destination.setRTG(equipment)
            equipment.coordinates = coordinates

    def _nearestLoaderDistance(self, loaders: list[Loader], block_id: str, row_index: int,
                               slot_index: int) -> tuple[Loader, float]:
        local = [loader for loader in loaders if loader.getCoords()[0] == block_id]
        if local:
            return min(
                ((loader, loader.inBlockDistance(row_index, slot_index)) for loader in local),
                key=lambda item: item[1],
            )
        def block_distance(loader: Loader) -> float:
            source_id = loader.getCoords()[0]
            return self.distanceBetweenBlock(block_id, source_id) if source_id else math.inf

        return min(loaders, key=block_distance), math.inf

    def _loadersServingPlacement(
        self, block: Block, location: ReceivingLocation, context: EquipmentAccessContext | None = None,
    ) -> list[Loader]:
        policy = self.border_access_policies.get(block.getId(), BlockBorderAccessPolicy())
        rule = self.feasibility.equipment_access
        settings = self.feasibility.settings
        reachable = context.reachable_ground if context is not None else rule._reachable_ground(block, policy)
        loaders = self.loadersForBlock(block)
        access = {
            is_reach_stacker: rule._can_serve(
                block, location, reachable, policy,
                twenty_foot_side_access=is_reach_stacker and settings.reach_stacker_20ft_side_access,
                reach_stacker_jump_limits=settings.reach_stacker_jump_limits if is_reach_stacker else None,
                receiving=True,
            )
            for is_reach_stacker in {loader.is_reach_stacker for loader in loaders}
        }
        return [loader for loader in loaders if access[loader.is_reach_stacker]]

    # nearest equipment and its distance for a stack coord (without tier)
    def nearestEquipmentDistance(
        self, block_id: str, row_index: int, slot_index: int, *,
        container_size: str | None = None, access_context: EquipmentAccessContext | None = None,
    ) -> tuple[Equipment | None, float | None]:
        block = self.getBlockByID(block_id)
        # if no RTG is present use loaders
        if block.rtg is None:
            loaders = [loader for loader in block.getLoaders() if self.loaderCanWorkInBlock(loader, block)]
            if (container_size in ("20", "40")
                    and self.feasibility.settings.effective_destination_access_mode != "off"
                    and self.hasReachStacker(block)):
                # Prefer equipment that can reach the destination, including a reach stacker in another block.
                location = ReceivingLocation(row_index, slot_index, container_size)
                reachable_loaders = self._loadersServingPlacement(block, location, access_context)
                if reachable_loaders:
                    return self._nearestLoaderDistance(reachable_loaders, block_id, row_index, slot_index)
            # if loader is present in block
            if loaders:
                return  min(((loader,loader.inBlockDistance(row_index,slot_index)) for loader in loaders), key = lambda x : x[1])
            # else find loader in the nearest block
            else:
                yard_loaders = self.loadersForBlock(block)
                if not yard_loaders:
                    return None, None
                return self._nearestLoaderDistance(yard_loaders, block_id, row_index, slot_index)
        else:
            return block.rtg, block.rtg.inBlockDistance(row_index, slot_index)

    # returns delta_container_mass, equipment, distance, multiplier, modelScore
    # attribute of candidateEvaluation other than coord and param
    def modelEval(
        self, container: Container, coordinate: tuple[str, int, int, int], *,
        access_context: EquipmentAccessContext | None = None, forced_equipment: Equipment | None = None,
    ) -> tuple[float | None, Equipment | None, float | None, float, float]:
        block_id, row_index, slot_index, _ = coordinate
        stack = self.getStack(block_id, row_index, slot_index)
        delta_container_mass = self.model.compareTopContainerMass(container, stack)
        if forced_equipment is None:
            equipment, distance = self.nearestEquipmentDistance(
                block_id, row_index, slot_index, container_size=container.getContSize(),
                access_context=access_context,
            )
        else:
            equipment = forced_equipment
            distance = (equipment.inBlockDistance(row_index, slot_index)
                        if equipment.getCoords()[0] == block_id else float("inf"))
        multiplier = self.model.sizeCluster(container, self.getBlockByID(block_id), coordinate)
        return (delta_container_mass, equipment, distance, multiplier,
                self.model.evaluate(delta_container_mass, distance, multiplier))

    @staticmethod
    def stackingStartError(block: Block, start: StackingStartPreference | None) -> str | None:
        if start is None or start.axis == "off":
            return None
        grid = block.getSlots()
        limit = len(grid) if start.axis == "row" else len(grid[0])
        if start.position > limit:
            return f"Block {block.getCode()} has {limit} {start.axis}{'' if limit == 1 else 's'}. Choose a start from 1 to {limit}."
        return None

    def stackingStartForBlock(self, block: Block) -> BlockStackingStart:
        override = self.stacking_start_by_block.get(block.getId())
        return BlockStackingStart(**{
            axis: preference for axis in STACKING_START_AXES
            if (preference := getattr(override, axis, None)) is not None
            and preference.enabled and self.stackingStartError(block, preference) is None
        })

    def bestCoordCandidate(
        self, container, candidate_coordinates: list[tuple[str, int, int, int]], *,
        equipment_access_results: dict[tuple[str, int, int, int], EquipmentAccessResult] | None = None,
        forced_equipment: Equipment | None = None,
    ) -> list[CandidateEvaluation]:
        """Rank the coordinates that advanced from feasibility and parameter selection."""
        settings = self.feasibility.settings
        score_destination = settings.effective_destination_access_mode == "heuristic"
        score_current = settings.effective_occupied_access_mode == "heuristic"
        score_future = settings.effective_future_access_mode == "heuristic"
        score_stacking_safety = settings.effective_stacking_safety_mode in ("heuristic", "combined")
        score_capacity = settings.stack_capacity_mode == "heuristic"
        score_adjacency = settings.slot_adjacency_mode == "heuristic"
        score_heavy_container = (settings.heavy_container_start_mode == "heuristic"
                                 and self.feasibility.is_heavy_container(container))
        stacking_starts = {block_id: self.stackingStartForBlock(block)
                           for block_id, block in self.blocks_by_id.items()}
        prioritize_current_access = settings.prioritize_current_access
        candidates = []
        access_contexts = {}
        reach_stacker_by_block = {block_id: self.hasReachStacker(block) for block_id, block in self.blocks_by_id.items()}
        for coordinate in candidate_coordinates:
            block_id, row, slot, tier = coordinate
            block = self.getBlockByID(block_id)
            border_policy = self.border_access_policies.get(block_id)
            reach_stacker_available = reach_stacker_by_block[block_id]
            context = None
            if forced_equipment is None and reach_stacker_available and block.getRTG() is None:
                if block_id not in access_contexts:
                    access_contexts[block_id] = self.feasibility.prepare_access_context(
                        block, border_policy, twenty_foot_side_access=True,
                    )
                context = access_contexts[block_id]
            if forced_equipment is not None:
                mass, equipment, distance, cluster, score = self.modelEval(
                    container, coordinate, forced_equipment=forced_equipment,
                )
            elif context is None:
                mass, equipment, distance, cluster, score = self.modelEval(container, coordinate)
            else:
                mass, equipment, distance, cluster, score = self.modelEval(container, coordinate, access_context=context)
            if equipment_access_results is not None:
                access = equipment_access_results.get(coordinate)
            elif score_destination or score_current or score_future:
                # Direct callers can supply coordinates without a prior search.
                loader = equipment if isinstance(equipment, Loader) else None
                access = self.feasibility.evaluate(
                    container, block, row, slot,
                    border_policy=border_policy,
                    access_context=context, twenty_foot_side_access=reach_stacker_available,
                    loader=loader, forced_loader=loader if forced_equipment is not None else None,
                ).equipment_access
            else:
                access = None
            destination, current, future = self.model.occupied_access_multipliers(
                access, score_destination=score_destination, score_current=score_current, score_future=score_future,
            )
            stacking_safety = 1.0
            if score_stacking_safety:
                difference = block.pyramidHeightDifference(
                    row, slot, neighbors=settings.stacking_safety_neighbors, container_size=container.getContSize(),
                )
                stacking_safety = self.model.stackingSafetyMultiplier(
                    difference, settings.stacking_safety_penalty_start, settings.stacking_safety_maxima,
                )
            overcapacity_tiers = 0
            capacity_multiplier = 1.0
            adjacency_multiplier = 1.0
            row_start_multiplier = slot_start_multiplier = 1.0
            start = stacking_starts[block_id]
            if score_capacity or score_adjacency or start.row is not None or start.slot is not None:
                proposal = PlacementProposal(block_id, row, slot, tier, container.getContSize())
                if score_adjacency:
                    adjacency_multiplier = self.model.slotAdjacencyMultiplier(
                        block, proposal, border_policy=border_policy,
                    )
                if start.row is not None:
                    row_start_multiplier = self.model.stackingStartMultiplier(proposal, start.row)
                if start.slot is not None:
                    slot_start_multiplier = self.model.stackingStartMultiplier(proposal, start.slot)
                if score_capacity:
                    overcapacity_tiers = max(0, tier + 1 - min(
                        block.getStack(r, s).getMaxTier() for _, r, s in proposal.footprint
                    ))
                    capacity_multiplier = self.model.settings.overcapacity_tier_multiplier ** overcapacity_tiers
            stacking_start_multiplier = row_start_multiplier * slot_start_multiplier
            block_priority_multiplier = self.block_priority_multipliers.get(block_id, 1.0)
            heavy_container_multiplier = 1.0
            if score_heavy_container and tier > 0:
                heavy_container_multiplier = self.model.settings.heavy_container_penalty_multiplier
            score = (score * destination * current * future * stacking_safety * capacity_multiplier
                     * stacking_start_multiplier * block_priority_multiplier * heavy_container_multiplier
                     * adjacency_multiplier)
            parameters, _ = block.getPlacementParameters(row, slot, container.getContSize())
            candidates.append(CandidateEvaluation(
                coordinate, parameters,
                mass, equipment, distance, cluster,
                score,
                equipment_access=access, occupied_access_multiplier=current,
                destination_access_multiplier=destination,
                future_access_multiplier=future,
                stacking_safety_multiplier=stacking_safety,
                capacity_multiplier=capacity_multiplier, overcapacity_tiers=overcapacity_tiers,
                stacking_start_multiplier=stacking_start_multiplier,
                stacking_start_row_multiplier=row_start_multiplier, stacking_start_slot_multiplier=slot_start_multiplier,
                block_priority_multiplier=block_priority_multiplier,
                heavy_container_multiplier=heavy_container_multiplier,
                slot_adjacency_multiplier=adjacency_multiplier,
            ))
        return sorted(
            candidates,
            key=lambda candidate: candidate.ranking_key(
                prioritize_current_access, settings.prioritize_destination_access,
            ),
            reverse=True,
        )

    def assign_and_place(
        self, container: Container, *, forced_equipment_code: str | None = None,
    ) -> AssignResult | None:
        result = self.assignContainer(container, forced_equipment_code=forced_equipment_code)
        if result is not None:
            self.placeContainerWithAssignResult(result)
        return result
