import math


class Equipment:
    equipment_code: str
    coordinates: tuple[str,int,int]
    def __init__(self,
                 equipment_code: str,
                 coordinates: tuple[str,int,int] = ('',-1,-1)):
        self.equipment_code = equipment_code
        self.coordinates = coordinates
    def __str__(self): return self.equipment_code
    def getCode(self) -> str: return self.equipment_code
    def getCoords(self) -> tuple[str,int,int]: return self.coordinates
    def getCoordsStr(self) -> tuple[str,str,str]: return self.coordinates[0],str(self.coordinates[1] + 1),str(self.coordinates[2] + 1)
    def inBlockMove (self, row_index:int, slot_index:int):
        self.coordinates = (self.coordinates[0],row_index,slot_index)
    def inBlockDistance (self, row_index:int, slot_index:int) -> float:
        return math.sqrt((row_index - self.coordinates[1]) ** 2 + (slot_index - self.coordinates[2]) ** 2)

class RTG(Equipment):
    def __init__(self,equipment_code:str,coordinates:tuple[str,int,int]) -> None:
        super().__init__(equipment_code,coordinates)

class Loader(Equipment):
    def __init__(
        self, equipment_code: str, coordinates: tuple[str, int, int] = ("", -1, -1), *,
        equipment_type: str = "", yard_branch: str = "",
    ) -> None:
        super().__init__(equipment_code,coordinates)
        self.equipment_type = equipment_type.strip().upper()
        self.yard_branch = yard_branch

    def canWorkInBranch(self, branch_id: str) -> bool:
        return not self.yard_branch or self.yard_branch == branch_id

    def canWorkInBlock(self, block_id: str, branch_id: str, equipment_scope: str) -> bool:
        return self.canWorkInBranch(branch_id) and (equipment_scope == "yard" or self.getCoords()[0] == block_id)

    @property
    def is_reach_stacker(self) -> bool:
        return self.equipment_type == "RS"

    @property
    def twenty_foot_side_access(self) -> bool:
        return self.is_reach_stacker

    def outBlockMove (self, block_id:str, row_index:int, slot_index:int):
        self.coordinates = (block_id,row_index,slot_index)
