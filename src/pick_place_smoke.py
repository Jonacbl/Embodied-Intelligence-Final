from pathlib import Path

import numpy as np

from control_smoke import ArmControl, GRIPPER_CLOSED, GRIPPER_OPEN
from grasp_smoke import DISTRACTOR_BOWL, TARGET_BOWL, bowl_contact_geoms, grasp_and_lift, save_view
from libero.libero import get_libero_path
from libero.libero.envs.env_wrapper import ControlEnv


class PlacementNeedsRegrasp(RuntimeError):
    pass


def return_distractor(env, arm, return_position):
    """Set the wrong bowl down in the designated tabletop return area."""
    bowl_id = env.env.obj_body_id[DISTRACTOR_BOWL]
    gripper = env.env.robots[0].gripper
    distractor = env.env.get_object(DISTRACTOR_BOWL)
    target = env.env.get_object(TARGET_BOWL)
    bowl_geoms, finger_geoms, allowed_contacts = bowl_contact_geoms(env, arm, DISTRACTOR_BOWL)

    def require_distractor_held():
        if not env.env._check_grasp(gripper, distractor) or env.env._check_grasp(gripper, target):
            raise RuntimeError("Return requires the gripper to hold only the distractor bowl")

    require_distractor_held()
    for name in (TARGET_BOWL, "plate_1", "cookies_1", "glazed_rim_porcelain_ramekin_1"):
        other_xy = arm.data.xpos[env.env.obj_body_id[name], :2]
        if np.linalg.norm(other_xy - return_position[:2]) < 0.12:
            raise RuntimeError(f"Distractor return area is too close to {name}")

    for contact in arm.data.contact:
        pair = {contact.geom1, contact.geom2}
        if pair & bowl_geoms and pair - bowl_geoms - finger_geoms:
            raise RuntimeError("Distractor must be clear of the table and other objects before return")

    start, rotation = arm.pose()
    raised = start + [0, 0, 0.055]
    arm.move_to_pose(raised, rotation, GRIPPER_CLOSED, allowed_contacts=allowed_contacts)
    require_distractor_held()
    raised, _ = arm.pose()
    tool_offset = raised - arm.data.xpos[bowl_id]
    release = return_position + tool_offset + [0, 0, 0.018]
    above = np.array([release[0], release[1], max(raised[2], release[2] + 0.08)])
    for waypoint in np.linspace(raised, above, 5)[1:]:
        arm.move_to_pose(waypoint, rotation, GRIPPER_CLOSED, allowed_contacts=allowed_contacts)
        require_distractor_held()
    arm.move_to_pose(release, rotation, GRIPPER_CLOSED, allowed_contacts=allowed_contacts)
    require_distractor_held()
    for _ in range(25):
        arm.step_toward(release, rotation, GRIPPER_OPEN, allowed_contacts=allowed_contacts)
    if any(env.env._check_grasp(gripper, obj) for obj in (distractor, target)):
        raise RuntimeError("Gripper did not release the distractor bowl")

    arm.move_to_pose(above, rotation, GRIPPER_OPEN)
    for _ in range(20):
        arm.step_toward(above, rotation, GRIPPER_OPEN)
        error = arm.data.xpos[bowl_id] - return_position
        if np.linalg.norm(error[:2]) > 0.035 or abs(error[2]) > 0.015:
            raise RuntimeError("Distractor did not remain in its tabletop return area")
    return arm.data.xpos[bowl_id].copy()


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
