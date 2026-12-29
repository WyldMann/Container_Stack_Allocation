from collections.abc import Callable, Iterator
from itertools import zip_longest
from typing import TYPE_CHECKING

from .stack import Stack
from .container import DummyContainer, InboundDummyContainer
from .equipment import *
from .parameter import Parameter

if TYPE_CHECKING:
    from .feasibility.equipment_access import BlockBorderAccessPolicy

class Block:
    block_id: str
    branch_id: str
    block_code: str
    slots: list[list[Stack]]
    rtg: RTG|None
    loaders: list[Loader]
    pos_x: int
    pos_y: int
    max_tier: int

    def __init__(self,
                 branch_id: str,
                 block_id: str,
                 block_code: str,
                 slot_count: str,
                 row_count: str,
                 max_tier: str,
                 pos_x:str,
                 pos_y:str,

                 **_kwargs
                 ):
        self.block_id = block_id
        self.branch_id = branch_id
        self.block_code = block_code
        self.slots = []
        self.rtg = None
        self.loaders = []
        self.pos_x = int(pos_x)
        self.pos_y = int(pos_y)
        self.max_tier = int(max_tier)

        # assign slots
        for row_index in range(int(row_count)):
            stacks = []
            for slot_index in range(int(slot_count)):
                stacks.append(Stack(self.max_tier, (self.block_id,row_index,slot_index)))
            self.slots.append(stacks)

    def getId(self) -> str: return self.block_id
    def getBranch(self) -> str: return self.branch_id
    def getCode(self) -> str: return self.block_code
    def getSlots(self) -> list[list[Stack]]:return self.slots
    def getStack(self, row_index:int, slot_index:int) -> Stack: return self.slots[row_index][slot_index]

    def slotAdjacencyGap(
        self, row_index: int, slot_index: int, *, border_policy: "BlockBorderAccessPolicy | None" = None,
    ) -> int:
        """Count rows to the nearest occupied stack or closed row border, excluding both ends."""
        row_count = len(self.slots)
        for distance in range(1, max(row_index + 1, row_count - row_index) + 1):
            above, below = row_index - distance, row_index + distance
            if border_policy is not None and (
                (above == -1 and not border_policy.above)
                or (below == row_count and not border_policy.below)
            ):
                return distance - 1
            for row in (above, below):
                if (0 <= row < row_count and slot_index < len(self.slots[row])
                        and self.slots[row][slot_index].occupancy()):
                    return distance - 1
        return 0

    def getPlacementParameters(
        self, row_index: int, slot_index: int, container_size: str,
    ) -> tuple[list[Parameter], bool]:
        """Return shared parameters and whether any stack in the footprint is planned."""
        parameters = self.getStack(row_index, slot_index).getParameters()
        if container_size != "40":
            return parameters, bool(parameters)

        # A 40-foot footprint ends at its odd-indexed anchor.
        partner_parameters = self.getStack(row_index, slot_index - 1).getParameters()
        if not parameters or not partner_parameters:
            return [], bool(parameters or partner_parameters)
        partner_ids = {parameter.getId() for parameter in partner_parameters}
        return [parameter for parameter in parameters if parameter.getId() in partner_ids], True

    def placementParameterScore(
        self, row_index: int, slot_index: int, container_size: str,
        score_parameter: Callable[[Parameter], float],
    ) -> float | None:
        """Return the best eligible score, or None if a planned footprint has no match."""
        parameters, planned = self.getPlacementParameters(row_index, slot_index, container_size)
        score = max((score_parameter(parameter) for parameter in parameters), default=0)
        return score if score > 0 or not planned else None

    def iterStacks(self, *, slot_wise: bool) -> Iterator[tuple[int, int, Stack]]:
        if slot_wise:
            for slot_index, stacks in enumerate(zip_longest(*self.slots)):
                for row_index, stack in enumerate(stacks):
                    if stack is not None:
                        yield row_index, slot_index, stack
        else:
            for row_index, stacks in enumerate(self.slots):
                for slot_index, stack in enumerate(stacks):
                    yield row_index, slot_index, stack

    def getPosX(self) -> int: return self.pos_x
    def getPosY(self) -> int: return self.pos_y
    def getLoaders(self) -> list[Loader]: return self.loaders
    def addLoader(self,loader: Loader): self.loaders.append(loader)
    def removeLoader(self,loader:Loader): self.loaders.remove(loader)

    def anomalies(self) -> list[Stack]:
        anomalies = []
        for row_stacks in self.slots:
            for stack in row_stacks:
                if stack.anomaly(): anomalies.append(stack)
        return anomalies

    def parameterCompliance(self) -> float | None:
        """Average each real container's best normalized footprint parameter score.

        Containers without parameters contribute zero. Blocks with no real containers return None.
        Parameter criteria and nonnegative scores must remain as initialized.
        """
        total_compliance = 0.0
        container_count = 0

        for row_index, row_stacks in enumerate(self.slots):
            for slot_index, stack in enumerate(row_stacks):
                for container in stack.getContainers():
                    if container is None or isinstance(container, (DummyContainer, InboundDummyContainer)):
                        continue
                    # Count 40-foot containers only at their odd-indexed anchor.
                    container_size = container.getContSize()
                    if container_size == "40" and slot_index % 2 == 0:
                        continue

                    parameters, _ = self.getPlacementParameters(row_index, slot_index, container_size)
                    total_compliance += max(
                        (parameter.compliance(container) for parameter in parameters),
                        default=0.0,
                    )
                    container_count += 1

        return total_compliance / container_count if container_count else None

    def getRTG(self) -> RTG | None: return self.rtg
    def setRTG(self, rtg: RTG | None): self.rtg = rtg

    def safeMaxima(
            self, row_index: int, slot_index: int, max_maxima: int = 2,
            *, neighbors: tuple[str, ...] = ("up", "down"),
    ) -> bool:
        """Allow placement within max_maxima tiers above an enabled neighbor.

        An isolated stack may reach max_maxima tiers without neighbor support.
        Up/down mean the previous/next row, matching the yard grid. Both cells
        along a 40-foot footprint are considered on each enabled row side.
        """
        stack = self.slots[row_index][slot_index]
        tier_index = stack.occupiedHeight()

        if tier_index < max_maxima: return True
        return self.pyramidHeightDifference(row_index, slot_index, neighbors=neighbors) <= max_maxima

    def pyramidNeighborPositions(
            self, row_index: int, slot_index: int, container_size: str, *,
            neighbors: tuple[str, ...] = ("up", "down"),
    ) -> tuple[tuple[int, int], ...]:
        """Return the in-block support cells around the full footprint."""
        if self.slots[row_index][slot_index].getEven() and container_size == "40":
            raise IndexError
        first_slot = slot_index - 1 if container_size == "40" else slot_index
        sides = {
            "up": tuple((row_index - 1, slot) for slot in range(first_slot, slot_index + 1)),
            "down": tuple((row_index + 1, slot) for slot in range(first_slot, slot_index + 1)),
            "left": ((row_index, first_slot - 1),),
            "right": ((row_index, slot_index + 1),),
        }
        return tuple(
            (row, slot)
            for direction in neighbors for row, slot in sides[direction]
            if 0 <= row < len(self.slots) and 0 <= slot < len(self.slots[row])
        )

    def pyramidHeightDifference(
            self, row_index: int, slot_index: int, *,
            neighbors: tuple[str, ...] = ("up", "down"),
            container_size: str | None = None,
            resulting_height: int | None = None,
    ) -> int:
        """Post-placement height above the tallest considered neighbor.

        Ground (height zero) supplies the baseline at edges, with no enabled
        neighbors, or where all considered neighbors are empty.
        """
        stack = self.slots[row_index][slot_index]
        mode = container_size if container_size is not None else stack.getMode()
        positions = self.pyramidNeighborPositions(row_index, slot_index, mode, neighbors=neighbors)
        support_height = max((self.slots[row][slot].occupiedHeight() for row, slot in positions), default=0)
        if resulting_height is None:
            resulting_height = stack.occupiedHeight() + 1
        return max(0, resulting_height - support_height)

    #row1,slot1 must exist, row2,slot2 doesn't need to
    def compareTier(self,first_row_index:int,first_slot_index:int,second_row_index:int,second_slot_index:int) -> int:
        first_tier_index = self.slots[first_row_index][first_slot_index].occupiedHeight()
        # Negative indices are outside the block, not opposite-edge neighbors.
        if not 0 <= second_row_index < len(self.slots): return first_tier_index + 1
        if not 0 <= second_slot_index < len(self.slots[second_row_index]): return first_tier_index + 1
        neighbor = self.slots[second_row_index][second_slot_index]
        return first_tier_index - neighbor.occupiedHeight()
