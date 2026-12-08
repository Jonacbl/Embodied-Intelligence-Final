from pathlib import Path

import numpy as np
from PIL import Image

from libero.libero import get_libero_path
from libero.libero.envs import OffScreenRenderEnv


def main():
    task = (
        Path(get_libero_path("bddl_files"))
        / "libero_spatial"
        / "pick_up_the_black_bowl_from_table_center_and_place_it_on_the_plate.bddl"
    )
    output = Path("outputs/smoke")
    output.mkdir(parents=True, exist_ok=True)
    env = OffScreenRenderEnv(
        bddl_file_name=str(task),
        controller="JOINT_POSITION",
        camera_heights=256,
        camera_widths=256,
        hard_reset=False,
    )
    try:
        np.random.seed(2026)
        env.seed(2026)
        env.reset()
        low, high = env.env.action_spec
        obs, _, done, _ = env.step(np.clip(np.zeros_like(low), low, high))
        assert not done, "场景在冒烟步意外结束"
        for name in ("agentview_image", "robot0_eye_in_hand_image"):
            rgb = obs[name]
            assert rgb.shape == (256, 256, 3) and np.ptp(rgb) > 0, name
            Image.fromarray(rgb[::-1].copy()).save(output / f"{name}.png")
        print("action_dim =", len(low), "goal_reached =", env.check_success())
    finally:
        env.close()


if __name__ == "__main__":
    main()
