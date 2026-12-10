from pathlib import Path

import numpy as np
from PIL import Image

from control_smoke import ArmControl, GRIPPER_CLOSED, GRIPPER_OPEN
from libero.libero import get_libero_path
from libero.libero.envs.env_wrapper import ControlEnv


TARGET_BOWL = "akita_black_bowl_1"
DISTRACTOR_BOWL = "akita_black_bowl_2"


class GraspMiss(RuntimeError):
    pass


def save_view(sim, output, name):
    rgb = sim.render(width=480, height=480, camera_name="agentview")
    Image.fromarray(rgb[::-1]).save(output / name)


def align_for_grasp(arm, target_position):
    # The Panda fingers move on the grip site's local X axis.
    # Point the site down with the fingers straddling the rim along world Y.
    rotation = np.array([[0.0, 1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, -1.0]])
    grasp = target_position + np.array([0.0, 0.047, 0.033])
    approach = grasp + np.array([0.0, 0.0, 0.31])
    start, _ = arm.pose()
    arm.move_to_pose(np.array([start[0], start[1], approach[2]]), rotation, GRIPPER_OPEN)
    arm.move_to_pose(approach, rotation, GRIPPER_OPEN)
    return approach, grasp, rotation


def run_grasp_attempt(arm, target_position, allowed_contacts, *, descent_steps=1):
    approach, grasp, rotation = align_for_grasp(arm, target_position)
    for waypoint in np.linspace(approach, grasp, descent_steps + 1)[1:]:
        arm.move_to_pose(waypoint, rotation, GRIPPER_OPEN)
    for _ in range(25):
        arm.step_toward(grasp, rotation, GRIPPER_CLOSED, allowed_contacts=allowed_contacts)
    return grasp, rotation


def bowl_contact_geoms(env, arm, bowl_name):
    bowl_id = env.env.obj_body_id[bowl_name]
    bowl_geoms = set(np.flatnonzero(arm.model.geom_bodyid == bowl_id))
    gripper = env.env.robots[0].gripper
    finger_geoms = {
        env.sim.model.geom_name2id(name)
        for side in ("left_finger", "right_finger")
        for name in gripper.important_geoms[side]
    }
    allowed_contacts = {
        tuple(sorted((finger, geom))) for finger in finger_geoms for geom in bowl_geoms
    }
    return bowl_geoms, finger_geoms, allowed_contacts


def grasp_and_lift(env, arm, output, *, before_grasp=None, bowl_name=TARGET_BOWL,
                   recover_wrong_bowl=False):
    bowl = env.env.obj_body_id[bowl_name]
    bowl_geoms, finger_geoms, allowed_contacts = bowl_contact_geoms(env, arm, bowl_name)
    gripper = env.env.robots[0].gripper
    pad_ids = {
        env.sim.model.geom_name2id(name)
        for side in ("left_fingerpad", "right_fingerpad")
        for name in gripper.important_geoms[side]
    }
    arm.set_gripper(GRIPPER_OPEN)
    initial_bowl_position = arm.data.xpos[bowl].copy()
    alternate = None
    closing_contacts = allowed_contacts
    if recover_wrong_bowl and bowl_name == TARGET_BOWL:
        alternate = env.env.obj_body_id[DISTRACTOR_BOWL]
        alternate_position = arm.data.xpos[alternate].copy()
        alternate_geoms, _, alternate_contacts = bowl_contact_geoms(env, arm, DISTRACTOR_BOWL)
        closing_contacts = allowed_contacts | alternate_contacts
    if before_grasp is not None:
        before_grasp(initial_bowl_position)
    save_view(env.sim, output, "01_before.png")
    grasp, rotation = run_grasp_attempt(arm, initial_bowl_position, closing_contacts)

    def pads_touching_bowl(geoms):
        contacts = arm.external_contacts()
        return {
            pad for pad in pad_ids
            if any(tuple(sorted((pad, geom))) in contacts for geom in geoms)
        }

    grasp_pads = pads_touching_bowl(bowl_geoms)
    if alternate is not None and pads_touching_bowl(alternate_geoms) == pad_ids:
        if grasp_pads == pad_ids:
            raise RuntimeError("Both bowls are in contact with both finger pads")
        bowl, bowl_geoms = alternate, alternate_geoms
        initial_bowl_position, allowed_contacts = alternate_position, alternate_contacts
        grasp_pads = pad_ids
    print(f"pads_on_close={len(grasp_pads)} finger_travel_mm={arm.gripper_travel() * 1000:.1f}")
    if grasp_pads != pad_ids:
        raise GraspMiss("Both finger pads must contact the target bowl before lifting")

    lift = grasp + np.array([0.0, 0.0, 0.065])
    arm.move_to_pose(lift, rotation, GRIPPER_CLOSED, allowed_contacts=allowed_contacts)
    min_rise = np.inf
    for _ in range(20):
        arm.step_toward(lift, rotation, GRIPPER_CLOSED, allowed_contacts=allowed_contacts)
        if pads_touching_bowl(bowl_geoms) != pad_ids:
            raise RuntimeError("Lost two-pad contact during the one-second hold")
        for contact in arm.data.contact:
            geoms = {contact.geom1, contact.geom2}
            if geoms & bowl_geoms and geoms - bowl_geoms - finger_geoms:
                raise RuntimeError("The lifted bowl touched another object during the hold")
        min_rise = min(min_rise, arm.data.xpos[bowl, 2] - initial_bowl_position[2])
    if min_rise < 0.045:
        raise RuntimeError(f"Bowl only rose {min_rise * 1000:.1f} mm")
    save_view(env.sim, output, "02_lifted.png")
    print(f"held_min_rise_mm={min_rise * 1000:.1f} hold_steps=20 pads_during_hold=2")
    return rotation, allowed_contacts


def main():
    task = (
        Path(get_libero_path("bddl_files"))
        / "libero_spatial"
        / "pick_up_the_black_bowl_from_table_center_and_place_it_on_the_plate.bddl"
    )
    output = Path("outputs/grasp")
    output.mkdir(parents=True, exist_ok=True)
    env = ControlEnv(
        bddl_file_name=str(task),
        controller="JOINT_POSITION",
        hard_reset=False,
        use_camera_obs=False,
        has_offscreen_renderer=True,
    )
    try:
        np.random.seed(2026)
        env.seed(2026)
        env.reset()
        grasp_and_lift(env, ArmControl(env), output)
    finally:
        env.close()


if __name__ == "__main__":
    main()
