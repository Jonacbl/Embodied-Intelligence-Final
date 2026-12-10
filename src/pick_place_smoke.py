from pathlib import Path

import numpy as np

from control_smoke import ArmControl, GRIPPER_CLOSED, GRIPPER_OPEN
from grasp_smoke import TARGET_BOWL, grasp_and_lift, save_view
from libero.libero import get_libero_path
from libero.libero.envs.env_wrapper import ControlEnv


class PlacementNeedsRegrasp(RuntimeError):
    pass


def place_in_plate(env, arm, rotation, allowed_contacts, *, release_clearance=0.013):
    bowl_id = env.env.obj_body_id[TARGET_BOWL]
    plate_id = env.env.obj_body_id["plate_1"]
    gripper = env.env.robots[0].gripper
    bowl = env.env.get_object(TARGET_BOWL)

    start, _ = arm.pose()
    travel_height = start[2] + 0.055
    arm.move_to_pose(
        np.array([start[0], start[1], travel_height]),
        rotation,
        GRIPPER_CLOSED,
        allowed_contacts=allowed_contacts,
    )
    if not env.env._check_grasp(gripper, bowl):
        raise PlacementNeedsRegrasp("Lost the bowl while raising it to the travel height")

    raised, _ = arm.pose()
    tool_offset = raised - arm.data.xpos[bowl_id]
    plate = arm.data.xpos[plate_id].copy()
    release = plate + tool_offset + np.array([0.0, 0.0, release_clearance])
    above_plate = np.array([release[0], release[1], travel_height])
    for fraction in np.linspace(0.125, 1.0, 8):
        waypoint = raised + fraction * (above_plate - raised)
        arm.move_to_pose(waypoint, rotation, GRIPPER_CLOSED, allowed_contacts=allowed_contacts)
        if not env.env._check_grasp(gripper, bowl):
            raise PlacementNeedsRegrasp("Lost the bowl during horizontal transfer")
    # LIBERO can mark the bowl on the plate before the fingers release it.
    arm.move_to_pose(
        release, rotation, GRIPPER_CLOSED,
        allowed_contacts=allowed_contacts, allow_goal_reached=True,
    )
    if not env.env._check_grasp(gripper, bowl):
        raise PlacementNeedsRegrasp("Lost the bowl before opening the gripper")

    for _ in range(25):
        arm.step_toward(
            release, rotation, GRIPPER_OPEN,
            allowed_contacts=allowed_contacts,
            allow_goal_reached=True,
        )
    arm.move_to_pose(above_plate, rotation, GRIPPER_OPEN, allow_goal_reached=True)
    for _ in range(20):
        arm.step_toward(above_plate, rotation, GRIPPER_OPEN, allow_goal_reached=True)
        if not env.check_success():
            raise PlacementNeedsRegrasp("LIBERO placement predicate did not stay true after retreat")

    offset_mm = 1000 * np.linalg.norm(arm.data.xpos[bowl_id, :2] - arm.data.xpos[plate_id, :2])
    print(f"goal_reached=True bowl_plate_xy_offset_mm={offset_mm:.1f} stable_steps=20")


def main():
    task = (
        Path(get_libero_path("bddl_files"))
        / "libero_spatial"
        / "pick_up_the_black_bowl_from_table_center_and_place_it_on_the_plate.bddl"
    )
    output = Path("outputs/pick_place")
    env = ControlEnv(
        bddl_file_name=str(task),
        controller="JOINT_POSITION",
        hard_reset=False,
        use_camera_obs=False,
        has_offscreen_renderer=True,
    )
    try:
        for trial in range(1, 4):
            env.seed(2026)
            env.reset()
            if env.check_success():
                raise RuntimeError("Placement predicate is already true at reset")
            trial_output = output / f"trial_{trial}"
            trial_output.mkdir(parents=True, exist_ok=True)
            arm = ArmControl(env)
            print(f"trial={trial}")
            rotation, allowed_contacts = grasp_and_lift(env, arm, trial_output)
            place_in_plate(env, arm, rotation, allowed_contacts)
            save_view(env.sim, trial_output, "03_in_plate.png")
    finally:
        env.close()


if __name__ == "__main__":
    main()
