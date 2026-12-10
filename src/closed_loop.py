import argparse
import csv
import json
from math import isfinite
from pathlib import Path
from time import monotonic

import numpy as np
from requests.exceptions import RequestException

from capture_vision_samples import MISS_OFFSET, capture_grasp_view, capture_pair, miss_and_lift
from control_smoke import ArmControl, GRIPPER_OPEN
from grasp_smoke import DISTRACTOR_BOWL, TARGET_BOWL, GraspMiss, align_for_grasp, grasp_and_lift
from libero.libero import get_libero_path
from libero.libero.envs.env_wrapper import ControlEnv
from pick_place_smoke import PlacementNeedsRegrasp, place_in_plate, return_distractor
from stress_test import stress_condition, table_sliding_friction
from task_protocol import DEFAULT_INSTRUCTION, plan_task, review_step
from vision_check import load_vision_config


DISTURBED_SEEDS = {0, 3, 6, 9, 12}
MAX_RETRIES = 2
MAX_LOGICAL_STEPS = 18
CLOSED_LOOP_HORIZON = 3000
DISTRACTOR_TEST_OFFSET = np.array([0.0, 0.145])
DISTRACTOR_RETURN_OFFSET = np.array([-0.12, 0.04, 0.0])


def make_env():
    task = (
        Path(get_libero_path("bddl_files")) / "libero_spatial"
        / "pick_up_the_black_bowl_from_table_center_and_place_it_on_the_plate.bddl"
    )
    return ControlEnv(
        bddl_file_name=str(task),
        controller="JOINT_POSITION",
        hard_reset=False,
        use_camera_obs=False,
        has_offscreen_renderer=True,
        horizon=1500,
    )


def log_event(path, event, **fields):
    entry = {"event": event, **fields}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(f"{path.parent.name}: {json.dumps(entry, ensure_ascii=False)}")


def reset_to_state(env, state, seed):
    env.seed(seed)
    env.reset()
    env.set_init_state(state)
    np.testing.assert_array_equal(env.get_sim_state(), state)


def prepare_wrong_object_scene(env):
    """Put the distractor in the arm's reachable workspace for fault injection."""
    distractor_joint = env.env.get_object(DISTRACTOR_BOWL).joints[0]
    target_joint = env.env.get_object(TARGET_BOWL).joints[0]
    pose = env.sim.data.get_joint_qpos(distractor_joint).copy()
    target_pose = env.sim.data.get_joint_qpos(target_joint)
    pose[:2] = target_pose[:2] + DISTRACTOR_TEST_OFFSET
    pose[3:] = target_pose[3:]
    env.sim.data.set_joint_qpos(distractor_joint, pose)
    env.sim.forward()


def make_plan(env, state, seed, instruction, folder, connection):
    folder.mkdir()
    events = folder / "events.jsonl"
    log_event(events, "instruction", seed=seed, model=connection[1], instruction=instruction)
    try:
        reset_to_state(env, state, seed)
        capture_pair(env.sim, folder)
        log_event(events, "planning_images", images=["agentview.png", "robot0_eye_in_hand.png"])
        started = monotonic()
        steps = plan_task(
            connection, instruction, folder,
            on_retry=lambda reason: log_event(events, "planning_retry", reason=reason),
        )
        log_event(events, "plan", steps=steps, api_seconds=round(monotonic() - started, 3))
        return steps, ""
    except RequestException as exc:
        error = f"Planning API request failed ({type(exc).__name__})"
    except (OSError, ValueError) as exc:
        error = str(exc)
    log_event(events, "planning_failed", error=error)
    return [], error


def run_trial(env, state, seed, condition, disturb, output, connection, plan_folder, steps,
              plan_error, *, wrong_object=False, stress_variable=None, stress_value=None):
    output.mkdir()
    events = output / "events.jsonl"
    summary = {
        "seed": seed,
        "condition": condition,
        "disturbance": disturb or wrong_object,
        "fault": "wrong_object" if wrong_object else "grasp_offset" if disturb else "",
        "first_lift_held": None,
        "first_lift_distractor_held": None,
        "success": False,
        "score": 0,
        "logical_steps": 0,
        "sim_steps": 0,
        "retries": 0,
        "api_calls": 0,
        "api_retries": 0,
        "error": "",
    }
    if stress_variable:
        summary.update(stress_variable=stress_variable, stress_value=stress_value,
                       target_mass_kg=None, effective_table_sliding_friction=None)
    started = monotonic()
    log_event(events, "start", seed=seed, condition=condition, model=connection[1],
              plan=f"../{plan_folder.name}/events.jsonl",
              fault=summary["fault"],
              stress_variable=stress_variable, stress_value=stress_value,
              offset_mm=(MISS_OFFSET * 1000).tolist() if disturb else [0, 0, 0])
    if plan_error:
        summary.update(error=plan_error, wall_seconds=0.0)
        log_event(events, "finish", **summary)
        return summary

    reset_to_state(env, state, seed)
    arm = ArmControl(env)
    bowl_id = env.env.obj_body_id[TARGET_BOWL]
    distractor_id = env.env.obj_body_id[DISTRACTOR_BOWL]
    bowl = env.env.get_object(TARGET_BOWL)
    distractor = env.env.get_object(DISTRACTOR_BOWL)
    if stress_variable:
        summary["target_mass_kg"] = float(arm.model.body_mass[bowl_id])
    gripper = env.env.robots[0].gripper
    rotation, allowed_contacts = None, ()
    grasp_attempts = 0
    grasp_reference = None
    distractor_return_position = None
    closed_loop = condition == "closed_loop"

    def begin_step(action, target, **fields):
        if summary["logical_steps"] >= MAX_LOGICAL_STEPS:
            raise RuntimeError("Logical step limit reached")
        summary["logical_steps"] += 1
        number = summary["logical_steps"]
        folder = output / f"step_{number:02d}_{action.lower()}"
        folder.mkdir()
        log_event(events, "step_start", step=number, action=action, target=target, **fields)
        return folder

    def capture_and_review(folder, action, motion_error="", *, alternate=False, global_grasp=False):
        capture_pair(env.sim, folder)
        images = [folder / name for name in ("agentview.png", "robot0_eye_in_hand.png")]
        grasp_views = None
        if action == "GRASP_LIFT" and grasp_reference is not None and not global_grasp:
            origin, before_folder = grasp_reference
            before = before_folder / ("grasp_before_alt.png" if alternate else "grasp_before.png")
            current = folder / "grasp_side.png"
            capture_grasp_view(env.sim, origin, current, alternate=alternate)
            grasp_views = before, current
            images.append(current)
        log_event(events, "step_result", step=summary["logical_steps"], action=action,
                  images=[path.relative_to(output).as_posix() for path in images],
                  grasp_reference=(grasp_views[0].relative_to(output).as_posix() if grasp_views else None),
                  motion_error=motion_error)
        if not closed_loop:
            return "FINISH" if action == "PLACE" else "ADVANCE"

        def record_retry(reason):
            summary["api_retries"] += 1
            log_event(events, "api_retry", step=summary["logical_steps"], action=action, reason=reason)

        summary["api_calls"] += 1
        decision = review_step(
            connection, action, folder, plan_folder,
            grasp_views=grasp_views, on_retry=record_retry,
        )
        log_event(events, "vision_decision", step=summary["logical_steps"], action=action, **decision)
        return decision["next_action"]

    def review_result(folder, action, target, failure, *, verified_alignment=False):
        stable_placement = (
            closed_loop and action == "PLACE" and failure is None
            and env.check_success() and not env.env._check_grasp(gripper, bowl)
        )
        verified_action, reason = None, None
        if stable_placement:
            verified_action, reason = "FINISH", "stable_libero_placement"
        elif verified_alignment:
            verified_action, reason = "RETRY_GRASP", "verified_wrist_alignment"
        try:
            decision = capture_and_review(folder, action, str(failure) if failure else "")
        except (RequestException, ValueError) as exc:
            if verified_action is None:
                raise
            log_event(events, "decision_override", step=summary["logical_steps"], action=action,
                      reason=reason, review_error=type(exc).__name__, next_action=verified_action)
            return verified_action
        if verified_action is not None:
            if decision != verified_action:
                log_event(events, "decision_override", step=summary["logical_steps"], action=action,
                          reason=reason, vision_action=decision, next_action=verified_action)
            return verified_action

        grasp_review = closed_loop and action == "GRASP_LIFT"
        wrong_held = False

        if grasp_review:
            held = bool(env.env._check_grasp(gripper, bowl))
            wrong_held = bool(env.env._check_grasp(gripper, distractor))
            if held and wrong_held:
                raise RuntimeError("Recovery blocked because both bowls appear to be held")
            contact_action = "RETURN_DISTRACTOR" if wrong_held else "ADVANCE" if held else "REALIGN"

        conflict = grasp_review and decision not in ("REOBSERVE", contact_action)
        if decision != "REOBSERVE" and not conflict:
            return decision
        if failure and not isinstance(failure, (GraspMiss, PlacementNeedsRegrasp)):
            raise failure
        again = begin_step("REOBSERVE", target, review_of=action,
                           reason="contact_conflict" if conflict else "vision_uncertain")
        # Switch virtual cameras for grasp review so the held object's pose stays untouched.
        camera_error = None
        if failure is None and not grasp_review:
            position, orientation = arm.pose()
            try:
                arm.move_to_pose(
                    position + [0, 0, 0.015], orientation, GRIPPER_OPEN,
                    allow_goal_reached=action == "PLACE",
                )
            except RuntimeError as exc:
                camera_error = exc
        decision = capture_and_review(again, action, str(camera_error) if camera_error else "",
                                      alternate=grasp_review, global_grasp=wrong_held)
        if camera_error:
            raise camera_error
        if grasp_review and decision != contact_action:
            if held and failure:
                raise failure
            log_event(events, "decision_override", step=summary["logical_steps"], action=action,
                      reason="target_bowl_contact", held_truth=held,
                      distractor_held_truth=wrong_held, vision_action=decision,
                      next_action=contact_action)
            return contact_action
        if decision == "REOBSERVE":
            raise RuntimeError(f"Vision remained uncertain after observing {action} again")
        return decision

    def recover_wrong_grasp():
        folder = begin_step("RETURN_DISTRACTOR", DISTRACTOR_BOWL)
        try:
            returned = return_distractor(env, arm, distractor_return_position)
        except RuntimeError as exc:
            capture_and_review(folder, "RETURN_DISTRACTOR", str(exc))
            raise
        log_event(events, "distractor_returned", step=summary["logical_steps"],
                  intended_xyz_m=distractor_return_position.tolist(), actual_xyz_m=returned.tolist(),
                  stable_steps=20, gripper_empty=True)
        try:
            decision = capture_and_review(folder, "RETURN_DISTRACTOR")
        except (RequestException, ValueError) as exc:
            log_event(events, "decision_override", step=summary["logical_steps"],
                      action="RETURN_DISTRACTOR", reason="stable_distractor_return",
                      review_error=type(exc).__name__, next_action="REALIGN")
        else:
            if decision != "REALIGN":
                log_event(events, "decision_override", step=summary["logical_steps"],
                          action="RETURN_DISTRACTOR", reason="stable_distractor_return",
                          vision_action=decision, next_action="REALIGN")

    def realign(target, *, after_wrong_grasp=False):
        if any(env.env._check_grasp(gripper, obj) for obj in (bowl, distractor)):
            raise RuntimeError("Recovery opening blocked because the gripper still holds a bowl")
        folder = begin_step("REALIGN", target)
        failure = None
        verified_alignment = False
        try:
            arm.set_gripper(GRIPPER_OPEN)
            bowl_position = arm.data.xpos[bowl_id].copy()
            _, grasp, orientation = align_for_grasp(arm, bowl_position)
            # The wrist camera is offset from the grip site. Aim its optical axis at the bowl.
            camera = env.sim.model.camera_name2id("robot0_eye_in_hand")

            def wrist_aim(height):
                camera_position = arm.data.cam_xpos[camera]
                axis = arm.data.cam_xmat[camera].reshape(3, 3)[:, 2]
                if axis[2] < 0.5 or camera_position[2] <= height:
                    raise RuntimeError("Wrist camera does not point down toward the bowl")
                return camera_position[:2] + axis[:2] * (height - camera_position[2]) / axis[2]

            inspection = grasp + [0, 0, 0.16]
            inspection[:2] += bowl_position[:2] - wrist_aim(bowl_position[2])
            arm.move_to_pose(inspection, orientation, GRIPPER_OPEN)
            if after_wrong_grasp:
                current_bowl = arm.data.xpos[bowl_id]
                aim_error = np.linalg.norm(wrist_aim(current_bowl[2]) - current_bowl[:2])
                verified_alignment = (
                    aim_error <= 0.020
                    and not any(env.env._check_grasp(gripper, obj) for obj in (bowl, distractor))
                )
                log_event(events, "realignment_geometry", step=summary["logical_steps"],
                          wrist_aim_error_mm=round(float(aim_error) * 1000, 2),
                          verified=verified_alignment)
        except RuntimeError as exc:
            failure = exc
        decision = review_result(folder, "REALIGN", target, failure,
                                 verified_alignment=verified_alignment)
        if failure:
            raise failure
        if decision != "RETRY_GRASP":
            raise RuntimeError(f"Vision did not confirm realignment ({decision})")

    original_horizon = env.env.horizon
    if closed_loop:
        env.env.horizon = CLOSED_LOOP_HORIZON
    try:
        index = 0
        while index < len(steps):
            action, target = steps[index]["action"], steps[index]["target"]
            folder = begin_step(action, target)
            failure = None
            metrics = {}

            def observe_before_grasp(_):
                nonlocal grasp_reference, distractor_return_position
                if stress_variable and grasp_attempts == 1:
                    coefficients = table_sliding_friction(arm, bowl_id)
                    if len(coefficients) == 1:
                        summary["effective_table_sliding_friction"] = coefficients[0]
                    log_event(events, "stress_measurement", step=summary["logical_steps"],
                              variable=stress_variable, value=stress_value,
                              target_mass_kg=summary["target_mass_kg"],
                              effective_table_sliding_friction=coefficients)
                if not closed_loop:
                    return
                position = arm.data.xpos[bowl_id].copy()
                if grasp_attempts == 1:
                    distractor_return_position = position + DISTRACTOR_RETURN_OFFSET
                    distractor_return_position[2] = arm.data.xpos[distractor_id, 2]
                grasp_reference = position, folder
                capture_grasp_view(env.sim, position, folder / "grasp_before.png")
                capture_grasp_view(env.sim, position, folder / "grasp_before_alt.png", alternate=True)
                log_event(events, "grasp_reference", step=summary["logical_steps"],
                          bowl_z_mm=round(float(position[2]) * 1000, 2),
                          images=[f"{folder.name}/grasp_before.png", f"{folder.name}/grasp_before_alt.png"])

            try:
                if action == "GRASP_LIFT":
                    grasp_attempts += 1
                    grasp_reference = None
                    before_grasp = observe_before_grasp if closed_loop or stress_variable else None
                    if disturb and grasp_attempts == 1:
                        rotation, metrics = miss_and_lift(arm, bowl_id, before_grasp=before_grasp)
                        allowed_contacts = ()
                    else:
                        grasp_name = DISTRACTOR_BOWL if wrong_object and grasp_attempts == 1 else TARGET_BOWL
                        rotation, allowed_contacts = grasp_and_lift(
                            env, arm, folder, before_grasp=before_grasp, bowl_name=grasp_name,
                            recover_wrong_bowl=closed_loop,
                        )
                elif action == "PLACE":
                    place_in_plate(env, arm, rotation, allowed_contacts, release_clearance=0.045)
            except RuntimeError as exc:
                failure = exc

            if action == "GRASP_LIFT":
                held = bool(env.env._check_grasp(gripper, bowl))
                wrong_held = bool(env.env._check_grasp(gripper, distractor))
                if grasp_attempts == 1:
                    summary["first_lift_held"] = held
                    summary["first_lift_distractor_held"] = wrong_held
                if held and failure is None:
                    summary["score"] = 50
                if grasp_reference is not None:
                    metrics["bowl_rise_mm"] = round(
                        float(arm.data.xpos[bowl_id, 2] - grasp_reference[0][2]) * 1000, 2
                    )
                log_event(events, "lift", attempt=grasp_attempts, held_truth=held,
                          distractor_held_truth=wrong_held, **metrics)
            if action == "PLACE":
                log_event(events, "placement", goal_truth=bool(env.check_success()))

            decision = review_result(folder, action, target, failure)
            if failure and not (
                isinstance(failure, GraspMiss) and decision in {"REALIGN", "RETURN_DISTRACTOR"}
                or isinstance(failure, PlacementNeedsRegrasp) and decision == "REGRASP"
            ):
                raise failure

            if decision in {"REALIGN", "REGRASP", "RETURN_DISTRACTOR"}:
                if summary["retries"] >= MAX_RETRIES:
                    raise RuntimeError(f"Recovery limit reached after {decision}")
                if decision == "REGRASP" and env.check_success():
                    raise RuntimeError("Regrasp blocked because the placement predicate is already true")
                summary["retries"] += 1
                if decision == "RETURN_DISTRACTOR":
                    recover_wrong_grasp()
                grasp_index = index - 1 if decision == "REGRASP" else index
                realign(steps[grasp_index]["target"], after_wrong_grasp=decision == "RETURN_DISTRACTOR")
                index = grasp_index
                continue
            if decision == "STOP":
                raise RuntimeError(f"Vision did not confirm {action}")
            if closed_loop and action == "GRASP_LIFT" and not env.env._check_grasp(gripper, bowl):
                raise RuntimeError("Transfer blocked because the target bowl is not held")
            if decision == "FINISH":
                summary["success"] = bool(env.check_success())
                if not summary["success"]:
                    raise RuntimeError("Placement failed the LIBERO goal check")
                summary["score"] = 100
            index += 1
    except RequestException as exc:
        summary["error"] = f"API request failed ({type(exc).__name__})"
    except (OSError, ValueError, RuntimeError) as exc:
        summary["error"] = str(exc)
    finally:
        env.env.horizon = original_horizon
        summary["sim_steps"] = int(env.env.timestep)
        summary["wall_seconds"] = round(monotonic() - started, 3)
        log_event(events, "finish", **summary)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--paired", action="store_true")
    parser.add_argument("--seed", type=int, default=2026)
    fault = parser.add_mutually_exclusive_group()
    fault.add_argument("--force-first-miss", action="store_true")
    fault.add_argument("--force-first-wrong-object", action="store_true",
                       help="Actually pick up the distractor bowl on the first attempt")
    fault.add_argument("--stress-friction", nargs="+", type=float, metavar="COEFFICIENT",
                       help="Sweep the target bowl's sliding friction coefficient")
    fault.add_argument("--stress-mass", nargs="+", type=float, metavar="SCALE",
                       help="Sweep the target bowl's mass and inertia scale")
    parser.add_argument("--instruction", default=DEFAULT_INSTRUCTION, help="整句自然语言抓放指令")
    parser.add_argument("--only-seeds", type=int, nargs="+", choices=range(15))
    args = parser.parse_args()
    stress_variable, stress_levels = None, [None]
    if args.stress_friction is not None:
        stress_variable, stress_levels = "bowl_friction", args.stress_friction
    elif args.stress_mass is not None:
        stress_variable, stress_levels = "bowl_mass_scale", args.stress_mass
    if stress_variable:
        if any(not isfinite(level) or level <= 0 for level in stress_levels):
            parser.error("Stress levels must be finite and positive")
        if len(stress_levels) < 2 or len(set(stress_levels)) != len(stress_levels):
            parser.error("Supply at least two distinct stress levels")
    if args.only_seeds and not args.paired:
        parser.error("--only-seeds requires --paired")
    if not args.instruction.strip():
        parser.error("--instruction must not be blank")
    seeds = (args.only_seeds or range(15)) if args.paired else [args.seed]
    conditions = ("closed_loop", "control") if args.paired else ("closed_loop",)
    connection = load_vision_config()

    args.output.mkdir(parents=True)
    env = make_env()
    last_summary = None
    try:
        with (args.output / "trials.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = None
            for seed in seeds:
                env.seed(seed)
                env.reset()
                if args.force_first_wrong_object:
                    prepare_wrong_object_scene(env)
                state = env.get_sim_state().copy()
                np.save(args.output / f"seed_{seed:02d}_initial.npy", state)
                disturb = not (args.force_first_wrong_object or stress_variable) and (
                    seed in DISTURBED_SEEDS if args.paired else args.force_first_miss
                )
                plan_folder = args.output / f"seed_{seed:02d}_plan"
                steps, plan_error = make_plan(
                    env, state, seed, args.instruction, plan_folder, connection
                )
                for level in stress_levels:
                    for condition in conditions:
                        name = f"seed_{seed:02d}_{condition}"
                        if stress_variable:
                            name += f"_{stress_variable}_{level!r}"
                        with stress_condition(env, stress_variable, level):
                            last_summary = run_trial(
                                env, state, seed, condition, disturb, args.output / name,
                                connection, plan_folder, steps, plan_error,
                                wrong_object=args.force_first_wrong_object,
                                stress_variable=stress_variable, stress_value=level,
                            )
                        if writer is None:
                            writer = csv.DictWriter(handle, fieldnames=list(last_summary))
                            writer.writeheader()
                        writer.writerow(last_summary)
                        handle.flush()
    finally:
        env.close()
    if not args.paired and not stress_variable and not last_summary["success"]:
        raise SystemExit("Fixed-scene demonstration failed")


if __name__ == "__main__":
    main()
