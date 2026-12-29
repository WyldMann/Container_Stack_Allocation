from filewriter import ContainerFileWriter
from urllib.parse import quote

from config import (
    DEFAULT_CONFIG_FILE,
    DEFAULT_STACKING_INPUT_CONFIG_FILE,
    load_config,
    load_input_config,
)

from config.application.input_filters import branch_input_settings
from repository import load_yard_inputs
from repository.branch_repository import BranchDirectory
from repository.block_settings import block_settings, stacking_start_overrides
from entities import Yard, Container
from entities.bad_yard_data import PlacementRejected
from presenter import YardPresenter, BadDataPresenter


def run_yard(input_settings, settings, *, separate_output=False):
    inputs = load_yard_inputs(input_settings, include_shifting=False)
    inbound_container_records = inputs["inbound_containers"]
    branch_code = inputs["terminal_branches"][0]["branch_code"].strip().upper() if settings.stacking_start_by_block else None
    settings_by_block = block_settings(inputs.get("block_settings", []))

    yard = Yard(
        yard_blocks_input=inputs["yard_blocks"],
        removed_slots_input=inputs["removed_slots"],
        parameters_input=inputs["parameters"],
        yard_planning_input=inputs["yard_planning"],
        containers_input=inputs["existing_containers"],
        equipment_input=inputs["master_equipment"],
        equipment_locations_input=inputs["equipment_history"],
        border_access_policies={block_id: block.border_access for block_id, block in settings_by_block.items()},
        feasibility_settings=settings.feasibility,
        heuristic_settings=settings.heuristic,
        equipment_scope=settings.equipment_scope,
        stacking_start_by_block=stacking_start_overrides(settings_by_block, settings.stacking_start_by_block.get(branch_code)),
        block_priority_multipliers={block_id: block.block_priority_multiplier for block_id, block in settings_by_block.items()},
    )
    yard_presenter = YardPresenter()
    yard_presenter.outYard(yard)

    if yard.bad_data.anyBadData():
        BadDataPresenter().print(yard.bad_data)
        BadDataPresenter().printStats(yard.bad_data)
    else: print("All good.")

    skip = False
    for x in inbound_container_records:
        print("\n Press Enter to continue. Anything else to skip.")
        if not skip:
            inp = input()
            if inp != "":
                skip = True
        new_container = Container(**({"container_size": ""} | x))

        try:
            result = yard.assign_and_place(new_container)
        except PlacementRejected as error:
            print(f"Container {new_container.getId()} was not placed: {error}")
            continue

        yard_presenter.outAssignResult(result)
        yard_presenter.outYard(yard)

    BadDataPresenter().printInbound(yard.bad_data)

    output = input_settings["output_file"]
    if separate_output:
        code = BranchDirectory(inputs["terminal_branches"]).records[0]["branch_code"].strip().upper()
        output = output.with_name(f"{output.stem}_{quote(code, safe='')}{output.suffix}")
    container_writer = ContainerFileWriter(
        output,
        branch_codes=BranchDirectory(inputs["terminal_branches"]).codes_by_id
    )
    yard_presenter.outParameterCompliance(yard)
    container_writer.writeCSV(yard)

    return yard


def main():
    settings = load_config(DEFAULT_CONFIG_FILE)
    selections = list(branch_input_settings(load_input_config(DEFAULT_STACKING_INPUT_CONFIG_FILE)))
    for input_settings in selections:
        print("Branch:", input_settings.get("filters", {}).get("branch_code", "all"))
        run_yard(input_settings, settings, separate_output=len(selections) > 1)


if __name__ == "__main__":
    main()
