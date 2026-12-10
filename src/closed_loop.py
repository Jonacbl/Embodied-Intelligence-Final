import argparse
import csv
import json
from pathlib import Path
from time import monotonic

import numpy as np
from requests.exceptions import RequestException

from capture_vision_samples import MISS_OFFSET, capture_grasp_view, capture_pair, miss_and_lift
from control_smoke import ArmControl, GRIPPER_OPEN
from grasp_smoke import TARGET_BOWL, GraspMiss, align_for_grasp, grasp_and_lift
from libero.libero import get_libero_path
from libero.libero.envs.env_wrapper import ControlEnv
from pick_place_smoke import PlacementNeedsRegrasp, place_in_plate
from task_protocol import DEFAULT_INSTRUCTION, plan_task, review_step
from vision_check import load_vision_config


DISTURBED_SEEDS = {0, 3, 6, 9, 12}
MAX_RETRIES = 2
MAX_LOGICAL_STEPS = 18
CLOSED_LOOP_HORIZON = 3000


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


def run_trial(env, state, seed, condition, disturb, output, connection, plan_folder, steps, plan_error):
    output.mkdir()
    events = output / "events.jsonl"
    summary = {
        "seed": seed,
        "condition": condition,
        "disturbance": disturb,
        "first_lift_held": None,
        "success": False,
        "score": 0,
        "logical_steps": 0,
        "sim_steps": 0,
        "retries": 0,
        "api_calls": 0,
        "api_retries": 0,
        "error": "",
    }
    started = monotonic()
    log_event(events, "start", seed=seed, condition=condition, model=connection[1],
              plan=f"../{plan_folder.name}/events.jsonl",
              offset_mm=(MISS_OFFSET * 1000).tolist() if disturb else [0, 0, 0])
    if plan_error:
        summary.update(error=plan_error, wall_seconds=0.0)
        log_event(events, "finish", **summary)
        return summary

    reset_to_state(env, state, seed)
    arm = ArmControl(env)
    bowl_id = env.env.obj_body_id[TARGET_BOWL]
    bowl = env.env.get_object(TARGET_BOWL)
    distractor = env.env.get_object("akita_black_bowl_2")
    gripper = env.env.robots[0].gripper
    rotation, allowed_contacts = None, ()
    grasp_attempts = 0
    grasp_reference = None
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

    def capture_and_review(folder, action, motion_error="", *, alternate=False):
        capture_pair(env.sim, folder)
        images = [folder / name for name in ("agentview.png", "robot0_eye_in_hand.png")]
        grasp_views = None
        if action == "GRASP_LIFT" and grasp_reference is not None:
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

    def review_result(folder, action, target, failure):
        stable_placement = (
            closed_loop and action == "PLACE" and failure is None
            and env.check_success() and not env.env._check_grasp(gripper, bowl)
        )
        try:
            decision = capture_and_review(folder, action, str(failure) if failure else "")
        except (RequestException, ValueError) as exc:
            if not stable_placement:
                raise
            log_event(events, "decision_override", step=summary["logical_steps"], action=action,
                      reason="stable_libero_placement", review_error=type(exc).__name__,
                      next_action="FINISH")
            return "FINISH"
        if stable_placement:
            if decision != "FINISH":
                log_event(events, "decision_override", step=summary["logical_steps"], action=action,
                          reason="stable_libero_placement", vision_action=decision,
                          next_action="FINISH")
            return "FINISH"

        grasp_review = closed_loop and action == "GRASP_LIFT"

        def disagrees_with_contact(verdict):
            if not grasp_review:
                return False
            held = bool(env.env._check_grasp(gripper, bowl))
            return (verdict == "ADVANCE" and not held) or (verdict == "REALIGN" and held)

        conflict = disagrees_with_contact(decision)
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
                                      alternate=grasp_review)
        if camera_error:
            raise camera_error
        if grasp_review and (decision == "REOBSERVE" or disagrees_with_contact(decision)):
            held = bool(env.env._check_grasp(gripper, bowl))
            if held and failure:
                raise failure
            resolved = "ADVANCE" if held else "REALIGN"
            log_event(events, "decision_override", step=summary["logical_steps"], action=action,
                      reason="target_bowl_contact", held_truth=held,
                      vision_action=decision, next_action=resolved)
            return resolved
        if decision == "REOBSERVE":
            raise RuntimeError(f"Vision remained uncertain after observing {action} again")
        return decision

    def realign(target):
        if any(env.env._check_grasp(gripper, obj) for obj in (bowl, distractor)):
            raise RuntimeError("Recovery opening blocked because the gripper still holds a bowl")
        folder = begin_step("REALIGN", target)
        failure = None
        try:
            arm.set_gripper(GRIPPER_OPEN)
            bowl_position = arm.data.xpos[bowl_id].copy()
            _, grasp, orientation = align_for_grasp(arm, bowl_position)
            # The wrist camera is offset from the grip site. Aim its optical axis at the bowl.
            camera = env.sim.model.camera_name2id("robot0_eye_in_hand")
            camera_position = arm.data.cam_xpos[camera]
            axis = arm.data.cam_xmat[camera].reshape(3, 3)[:, 2]
            table_point = camera_position + axis * (bowl_position[2] - camera_position[2]) / axis[2]
            inspection = grasp + [0, 0, 0.16]
            inspection[:2] += bowl_position[:2] - table_point[:2]
            arm.move_to_pose(inspection, orientation, GRIPPER_OPEN)
        except RuntimeError as exc:
            failure = exc
        decision = review_result(folder, "REALIGN", target, failure)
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

            def save_grasp_reference(position):
                nonlocal grasp_reference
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
                    before_grasp = save_grasp_reference if closed_loop else None
                    if disturb and grasp_attempts == 1:
                        rotation, metrics = miss_and_lift(arm, bowl_id, before_grasp=before_grasp)
                        allowed_contacts = ()
                    else:
                        rotation, allowed_contacts = grasp_and_lift(
                            env, arm, folder, before_grasp=before_grasp
                        )
                elif action == "PLACE":
                    place_in_plate(env, arm, rotation, allowed_contacts, release_clearance=0.045)
            except RuntimeError as exc:
                failure = exc

            if action == "GRASP_LIFT":
                held = bool(env.env._check_grasp(gripper, bowl))
                if grasp_attempts == 1:
                    summary["first_lift_held"] = held
                if held and failure is None:
                    summary["score"] = 50
                if grasp_reference is not None:
                    metrics["bowl_rise_mm"] = round(
                        float(arm.data.xpos[bowl_id, 2] - grasp_reference[0][2]) * 1000, 2
                    )
                log_event(events, "lift", attempt=grasp_attempts, held_truth=held, **metrics)
            if action == "PLACE":
                log_event(events, "placement", goal_truth=bool(env.check_success()))

            decision = review_result(folder, action, target, failure)
            if failure and not (
                isinstance(failure, GraspMiss) and decision == "REALIGN"
                or isinstance(failure, PlacementNeedsRegrasp) and decision == "REGRASP"
            ):
                raise failure

            if decision in {"REALIGN", "REGRASP"}:
                if summary["retries"] >= MAX_RETRIES:
                    raise RuntimeError(f"Recovery limit reached after {decision}")
                if decision == "REGRASP" and env.check_success():
                    raise RuntimeError("Regrasp blocked because the placement predicate is already true")
                summary["retries"] += 1
                grasp_index = index if decision == "REALIGN" else index - 1
                realign(steps[grasp_index]["target"])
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
    parser.add_argument("--force-first-miss", action="store_true")
    parser.add_argument("--instruction", default=DEFAULT_INSTRUCTION, help="整句自然语言抓放指令")
    parser.add_argument("--only-seeds", type=int, nargs="+", choices=range(15))
    args = parser.parse_args()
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
                state = env.get_sim_state().copy()
                np.save(args.output / f"seed_{seed:02d}_initial.npy", state)
                disturb = seed in DISTURBED_SEEDS if args.paired else args.force_first_miss
                plan_folder = args.output / f"seed_{seed:02d}_plan"
                steps, plan_error = make_plan(
                    env, state, seed, args.instruction, plan_folder, connection
                )
                for condition in conditions:
                    output = args.output / f"seed_{seed:02d}_{condition}"
                    last_summary = run_trial(
                        env, state, seed, condition, disturb, output,
                        connection, plan_folder, steps, plan_error,
                    )
                    if writer is None:
                        writer = csv.DictWriter(handle, fieldnames=list(last_summary))
                        writer.writeheader()
                    writer.writerow(last_summary)
                    handle.flush()
    finally:
        env.close()
    if not args.paired and not last_summary["success"]:
        raise SystemExit("Fixed-scene demonstration failed")


if __name__ == "__main__":
    main()
