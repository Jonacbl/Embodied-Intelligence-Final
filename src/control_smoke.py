from pathlib import Path

import mujoco
import numpy as np
from scipy.spatial.transform import Rotation

from libero.libero import get_libero_path
from libero.libero.envs.env_wrapper import ControlEnv


GRIPPER_OPEN = -1.0
GRIPPER_CLOSED = 1.0


class ArmControl:
    def __init__(self, env):
        self.env = env
        sim = env.env.sim
        robot = env.env.robots[0]
        self.model = sim.model._model
        self.data = sim.data._data
        self.site = robot.eef_site_id
        self.fingers = robot._ref_gripper_joint_pos_indexes
        self.low, self.high = env.env.action_spec

        controller = robot.controller
        if controller.impedance_mode != "fixed" or len(self.low) != 8:
            raise ValueError("Expected seven joint commands and one gripper command")
        self.input_min = controller.input_min
        self.input_max = controller.input_max
        self.output_min = controller.output_min
        self.output_max = controller.output_max

        joints = np.array([sim.model.joint_name2id(name) for name in robot.robot_joints])
        self.qpos = self.model.jnt_qposadr[joints]
        self.dofs = self.model.jnt_dofadr[joints]
        self.joint_ranges = self.model.jnt_range[joints]
        self.jac_pos = np.zeros((3, self.model.nv))
        self.jac_rot = np.zeros_like(self.jac_pos)

        geom_names = [*robot.robot_model.contact_geoms, *robot.gripper.contact_geoms]
        self.robot_geoms = {sim.model.geom_name2id(name) for name in geom_names}
        self.initial_contacts = self.external_contacts()

    def pose(self):
        position = self.data.site_xpos[self.site].copy()
        rotation = self.data.site_xmat[self.site].reshape(3, 3).copy()
        return position, rotation

    def gripper_travel(self):
        return float(np.ptp(self.data.qpos[self.fingers]))

    def external_contacts(self):
        return {
            tuple(sorted((contact.geom1, contact.geom2)))
            for contact in self.data.contact
            if (contact.geom1 in self.robot_geoms) != (contact.geom2 in self.robot_geoms)
        }

    def step_toward(self, position, rotation, gripper, *, allowed_contacts=(), allow_goal_reached=False):
        if self.env.env.timestep >= self.env.env.horizon:
            raise RuntimeError("Simulation step limit reached")
        current_pos, current_rot = self.pose()
        position_error = position - current_pos
        rotation_error = Rotation.from_matrix(rotation @ current_rot.T).as_rotvec()
        error = np.concatenate((position_error, rotation_error))
        mujoco.mj_jacSite(self.model, self.data, self.jac_pos, self.jac_rot, self.site)
        jacobian = np.vstack((self.jac_pos[:, self.dofs], self.jac_rot[:, self.dofs]))
        delta = jacobian.T @ np.linalg.solve(jacobian @ jacobian.T + 0.05**2 * np.eye(6), error)
        delta = np.clip(delta, -0.035, 0.035)
        qpos = self.data.qpos[self.qpos]
        target = np.clip(qpos + delta, self.joint_ranges[:, 0], self.joint_ranges[:, 1])
        arm_action = self.input_min + (target - qpos - self.output_min) * (
            (self.input_max - self.input_min) / (self.output_max - self.output_min)
        )
        action = np.clip(np.append(arm_action, gripper), self.low, self.high)
        _, _, done, _ = self.env.step(action)
        if done and not allow_goal_reached:
            raise RuntimeError("Simulation ended during the motion check")
        contacts = (self.external_contacts() - self.initial_contacts).difference(allowed_contacts)
        if contacts:
            names = [[self.model.geom(index).name for index in pair] for pair in sorted(contacts)]
            raise RuntimeError(f"Unexpected robot contact: {names}")

    def set_gripper(self, command, steps=25):
        position, rotation = self.pose()
        for _ in range(steps):
            self.step_toward(position, rotation, command)
        return self.gripper_travel()

    def move_to_pose(self, position, rotation, gripper, max_steps=120, *, allowed_contacts=(), allow_goal_reached=False):
        consecutive = 0
        for step in range(1, max_steps + 1):
            self.step_toward(
                position, rotation, gripper,
                allowed_contacts=allowed_contacts,
                allow_goal_reached=allow_goal_reached,
            )
            actual_pos, actual_rot = self.pose()
            position_error = np.linalg.norm(position - actual_pos)
            angle_error = Rotation.from_matrix(rotation @ actual_rot.T).magnitude()
            if position_error <= 0.005 and angle_error <= np.deg2rad(3):
                consecutive += 1
                if consecutive == 5:
                    return step, position_error, angle_error
            else:
                consecutive = 0
        raise RuntimeError(
            f"Motion timed out: position error {position_error:.4f} m, "
            f"orientation error {np.rad2deg(angle_error):.2f} degrees"
        )


def main():
    task = (
        Path(get_libero_path("bddl_files"))
        / "libero_spatial"
        / "pick_up_the_black_bowl_from_table_center_and_place_it_on_the_plate.bddl"
    )
    env = ControlEnv(
        bddl_file_name=str(task),
        controller="JOINT_POSITION",
        hard_reset=False,
        use_camera_obs=False,
        has_offscreen_renderer=False,
    )
    try:
        np.random.seed(2026)
        env.seed(2026)
        env.reset()
        arm = ArmControl(env)
        first_open = arm.set_gripper(GRIPPER_OPEN)
        closed = arm.set_gripper(GRIPPER_CLOSED)
        reopened = arm.set_gripper(GRIPPER_OPEN)
        print(
            f"finger_travel_mm: open={first_open * 1000:.1f} "
            f"closed={closed * 1000:.1f} reopened={reopened * 1000:.1f}"
        )
        if min(first_open, reopened) - closed < 0.020:
            raise RuntimeError("Expected the open-to-closed finger travel to exceed 20 mm")

        start, rotation = arm.pose()
        goal = start + np.array([0.03, 0.0, 0.06])
        steps, error, angle = arm.move_to_pose(goal, rotation, GRIPPER_OPEN)
        reached, _ = arm.pose()
        print(f"start_m={start.round(4)} goal_m={goal.round(4)} reached_m={reached.round(4)}")
        print(
            f"steps={steps} position_error_mm={error * 1000:.2f} "
            f"orientation_error_deg={np.rad2deg(angle):.2f} new_robot_contacts=0"
        )
    finally:
        env.close()


if __name__ == "__main__":
    main()
