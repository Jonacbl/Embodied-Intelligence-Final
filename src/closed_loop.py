import argparse
import csv
import json
from pathlib import Path
from time import monotonic

import numpy as np
from requests.exceptions import RequestException

from capture_vision_samples import MISS_OFFSET, capture_pair, miss_and_lift
from control_smoke import ArmControl, GRIPPER_CLOSED, GRIPPER_OPEN
from grasp_smoke import TARGET_BOWL, grasp_and_lift
from libero.libero import get_libero_path
from libero.libero.envs.env_wrapper import ControlEnv
from pick_place_smoke import place_in_plate
from vision_check import inspect_pair, load_vision_config


DISTURBED_SEEDS = {0, 3, 6, 9, 12}
MAX_RETRIES = 1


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


def run_trial(env, state, seed, condition, disturb, output, endpoint, model, key):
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
        "error": "",
    }
    started = monotonic()
    env.seed(seed)
    env.reset()
    env.set_init_state(state)
    np.testing.assert_array_equal(env.get_sim_state(), state)
    arm = ArmControl(env)
    bowl_id = env.env.obj_body_id[TARGET_BOWL]
    bowl = env.env.get_object(TARGET_BOWL)
    gripper = env.env.robots[0].gripper

    def observe(name):
        folder = output / name
        folder.mkdir()
        capture_pair(env.sim, folder)
        summary["api_calls"] += 1
        decision = inspect_pair(endpoint, model, key, folder)
        log_event(events, "vision_decision", view=name, **decision)
        return decision["next_action"]

    log_event(events, "start", seed=seed, condition=condition, model=model,
              offset_mm=(MISS_OFFSET * 1000).tolist() if disturb else [0, 0, 0])
    try:
        for attempt in range(MAX_RETRIES + 1):
            summary["logical_steps"] += 1
            if disturb and attempt == 0:
                rotation, metrics = miss_and_lift(arm, bowl_id)
                allowed_contacts = ()
            else:
                rotation, allowed_contacts = grasp_and_lift(env, arm, output)
                metrics = {}

            held = bool(env.env._check_grasp(gripper, bowl))
            if attempt == 0:
                summary["first_lift_held"] = held
            if held:
                summary["score"] = 50
            log_event(events, "lift", attempt=attempt + 1, held_truth=held, **metrics)

            if condition == "control":
                action = "PLACE"
            else:
                action = observe(f"lift_{attempt + 1}")
                if action == "REOBSERVE":
                    summary["logical_steps"] += 1
                    position, _ = arm.pose()
                    arm.move_to_pose(position + [0, 0, 0.015], rotation, GRIPPER_CLOSED,
                                     allowed_contacts=allowed_contacts)
                    action = observe(f"lift_{attempt + 1}_reobserve")

            if action == "PLACE":
                summary["logical_steps"] += 1
                log_event(events, "place")
                place_in_plate(env, arm, rotation, allowed_contacts, release_clearance=0.045)
                summary["success"] = bool(env.check_success())
                if summary["success"]:
                    summary["score"] = 100
                final = output / "placement"
                final.mkdir()
                capture_pair(env.sim, final)
                break
            if action != "REALIGN" or attempt >= MAX_RETRIES:
                raise RuntimeError(f"No further action after {action}")
            if held:
                raise RuntimeError("Recovery stopped because opening here would drop a held bowl")
            summary["logical_steps"] += 1
            summary["retries"] += 1
            log_event(events, "realign", attempt=attempt + 1)
            arm.set_gripper(GRIPPER_OPEN)
    except RequestException as exc:
        summary["error"] = f"API request failed ({type(exc).__name__})"
    except (KeyError, ValueError, RuntimeError) as exc:
        summary["error"] = str(exc)
    finally:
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
    parser.add_argument("--only-seeds", type=int, nargs="+", choices=range(15))
    args = parser.parse_args()
    if args.only_seeds and not args.paired:
        parser.error("--only-seeds requires --paired")
    seeds = (args.only_seeds or range(15)) if args.paired else [args.seed]
    conditions = ("closed_loop", "control") if args.paired else ("closed_loop",)
    endpoint, model, key = load_vision_config()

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
                for condition in conditions:
                    output = args.output / f"seed_{seed:02d}_{condition}"
                    last_summary = run_trial(env, state, seed, condition, disturb,
                                             output, endpoint, model, key)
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
