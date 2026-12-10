from pathlib import Path

import mujoco
import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation

from control_smoke import ArmControl, GRIPPER_CLOSED, GRIPPER_OPEN
from grasp_smoke import TARGET_BOWL, grasp_and_lift, run_grasp_attempt
from libero.libero import get_libero_path
from libero.libero.envs.env_wrapper import ControlEnv


def capture_pair(sim, output):
    for camera in ("agentview", "robot0_eye_in_hand"):
        rgb = sim.render(width=480, height=480, camera_name=camera)
        Image.fromarray(rgb[::-1]).save(output / f"{camera}.png")


def capture_grasp_view(sim, target, path, *, alternate=False):
    """Render a low view of the bowl using a world camera and the current simulation state."""
    model, data = sim.model._model, sim.data._data
    camera = sim.model.camera_name2id("galleryview")
    position = target + [0.43, 0.30 if alternate else -0.28, 0.16]
    aim = target + [0, 0, 0.065]
    backward = position - aim
    backward /= np.linalg.norm(backward)
    right = np.cross([0, 0, 1], backward)
    right /= np.linalg.norm(right)
    up = np.cross(backward, right)
    xyzw = Rotation.from_matrix(np.column_stack((right, up, backward))).as_quat()
    saved_position = model.cam_pos[camera].copy()
    saved_quat = model.cam_quat[camera].copy()
    saved_fovy = model.cam_fovy[camera]
    try:
        model.cam_pos[camera] = position
        model.cam_quat[camera] = xyzw[[3, 0, 1, 2]]
        model.cam_fovy[camera] = 38
        mujoco.mj_camlight(model, data)
        rgb = sim.render(width=480, height=480, camera_name="galleryview")
        Image.fromarray(rgb[::-1]).save(path)
    finally:
        model.cam_pos[camera] = saved_position
        model.cam_quat[camera] = saved_quat
        model.cam_fovy[camera] = saved_fovy
        mujoco.mj_camlight(model, data)


MISS_OFFSET = np.array([0.0, 0.075, 0.0])


def miss_and_lift(arm, bowl_id, *, before_grasp=None):
    arm.set_gripper(GRIPPER_OPEN)
    initial = arm.data.xpos[bowl_id].copy()
    if before_grasp is not None:
        before_grasp(initial)
    grasp, rotation = run_grasp_attempt(
        arm, initial + MISS_OFFSET, allowed_contacts=(), descent_steps=8
    )
    lift = grasp + np.array([0.0, 0.0, 0.065])
    arm.move_to_pose(lift, rotation, GRIPPER_CLOSED)
    # Return to the nominal inspection pose so the view does not reveal the offset.
    inspection = lift - MISS_OFFSET
    for waypoint in np.linspace(lift, inspection, 5)[1:]:
        arm.move_to_pose(waypoint, rotation, GRIPPER_CLOSED)
    shift = np.linalg.norm(arm.data.xpos[bowl_id] - initial)
    travel = arm.gripper_travel()
    return rotation, {"bowl_shift_mm": float(shift * 1000), "finger_travel_mm": travel * 1000}


def main():
    task = (
        Path(get_libero_path("bddl_files")) / "libero_spatial"
        / "pick_up_the_black_bowl_from_table_center_and_place_it_on_the_plate.bddl"
    )
    env = ControlEnv(
        bddl_file_name=str(task),
        controller="JOINT_POSITION",
        hard_reset=False,
        use_camera_obs=False,
        has_offscreen_renderer=True,
    )
    try:
        for case in ("held", "empty"):
            env.seed(2026)
            env.reset()
            arm = ArmControl(env)
            bowl_id = env.env.obj_body_id[TARGET_BOWL]
            output = Path("outputs/vision_samples") / case
            output.mkdir(parents=True, exist_ok=True)
            if case == "held":
                grasp_and_lift(env, arm, output)
            else:
                _, metrics = miss_and_lift(arm, bowl_id)
                print(metrics)
                if metrics["bowl_shift_mm"] > 2 or metrics["finger_travel_mm"] > 3:
                    raise RuntimeError("Expected an empty gripper and an undisturbed target bowl")
            capture_pair(env.sim, output)
    finally:
        env.close()


if __name__ == "__main__":
    main()
