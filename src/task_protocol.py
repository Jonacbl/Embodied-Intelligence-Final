import json

from vision_check import camera_parts, image_part, request_json


DEFAULT_INSTRUCTION = "从桌面中央抓起黑碗，把它放到盘子里。"
TARGET = "center_black_bowl"
DESTINATION = "plate"
PLAN_STEPS = (("IDENTIFY", TARGET), ("GRASP_LIFT", TARGET), ("PLACE", DESTINATION))

PLAN_PROMPT = """
你是 LIBERO 桌面机械臂的任务规划模型。第一张图是初始全局视角，第二张是初始腕部视角。
把下面 JSON 中的 instruction 整句任务指令拆成按顺序执行的单步动作。
可用对象为 center_black_bowl（最初位于桌面中央的黑碗）和 plate（目标盘）。
同场景的另一只黑碗是干扰物。底层提供以下技能：
IDENTIFY 视觉确认目标黑碗；GRASP_LIFT 抓取同一只黑碗并抬起；PLACE 将该碗放到指定盘。
仅当指令明确要求完成此场景的整套抓放任务时，用这三个技能生成计划，按依赖顺序各用一次。
允许同义表达和其他语言。若对象有歧义、目标不受支持、或还要求其他动作，返回 rejected 并说明原因。
只返回一个 JSON 对象，字段为 status、steps、reason。status 为 planned 或 rejected。
每个 step 包含 action 和 target，target 使用动作的目标别名。拒绝时 steps 为空列表，reason 非空。
"""

REVIEW_RULES = {
    "IDENTIFY": (
        "确认桌面中央的目标黑碗可定位，并能与另一只黑碗区分。",
        {"identified": "ADVANCE", "not_identified": "STOP"},
    ),
    "GRASP_LIFT": (
        "检查碗底相对桌面的高度、指尖是否夹着目标碗沿。抬起后碗仍可能在原来的水平位置。"
        "最初位于桌面中央的目标碗被夹持为 held；两只碗都没有被夹爪夹持才是 empty_grasp。"
        "若目标还在桌面、另一只碗随夹爪抬起，用 wrong_object。",
        {"held": "ADVANCE", "empty_grasp": "REALIGN", "wrong_object": "RETURN_DISTRACTOR"},
    ),
    "RETURN_DISTRACTOR": (
        "对照初始全局图，确认干扰碗已放到盘子外的桌面暂放区，夹爪已松开并退开，目标碗仍在桌面。",
        {"returned": "REALIGN", "not_returned": "STOP"},
    ),
    "REALIGN": (
        "机械臂已尝试张开夹爪并移动到目标上方的预抓位置。用全局图确认目标仍在桌上，"
        "主要用朝下的最新腕部图检查对准：目标碗应完整出现在腕部画面中央附近，"
        "允许偏向一侧碗沿，张开的手指可见于画面边缘。不要用全局图中夹爪和碗在像素上的远近判断对准。",
        {"aligned": "RETRY_GRASP", "not_aligned": "STOP"},
    ),
    "PLACE": (
        "确认最初位于桌面中央的黑碗已留在盘上，夹爪已经松开并退开。"
        "若确认目标碗已掉落或留在盘外，用 misplaced。结合初始全局图区分两只黑碗。",
        {"placed": "FINISH", "misplaced": "REGRASP"},
    ),
}


def plan_task(connection, instruction, folder, *, on_retry=None):
    result = request_json(
        *connection,
        PLAN_PROMPT + "\n" + json.dumps(
            {"instruction": instruction}, ensure_ascii=False
        ),
        camera_parts(folder),
        on_retry=on_retry,
    )
    steps = result.get("steps")
    if result.get("status") == "rejected" and steps == []:
        reason = result.get("reason")
        if isinstance(reason, str) and reason.strip():
            raise ValueError(f"模型拒绝规划：{reason.strip()}")
    if result.get("status") != "planned" or not isinstance(steps, list):
        raise ValueError("模型未返回有效的任务计划")
    if any(not isinstance(step, dict) for step in steps):
        raise ValueError("每个子任务必须是包含 action 和 target 的 JSON 对象")
    if tuple((step.get("action"), step.get("target")) for step in steps) != PLAN_STEPS:
        raise ValueError("模型计划的动作、目标或执行顺序超出当前场景的能力")
    return [{"action": step["action"], "target": step["target"]} for step in steps]


def review_step(connection, action, folder, initial_folder, *, grasp_views=None, on_retry=None):
    criteria, transitions = REVIEW_RULES[action]
    transitions = {**transitions, "uncertain": "REOBSERVE"}
    options = "，".join(f"{status} → {next_action}" for status, next_action in transitions.items())
    if grasp_views is None:
        reference = initial_folder / "agentview.png"
        current = folder / "agentview.png"
        views_prompt = (
            "第一张是整个任务开始前的全局图，第二张是当前全局图，第三张是当前腕部图。"
        )
        paths = [reference, current, folder / "robot0_eye_in_hand.png"]
    else:
        reference, current = grasp_views
        views_prompt = (
            "第一、二张分别是本次抓取前后同角度的目标碗侧视图，第三张是当前腕部图。"
            "第一张侧视图中央的碗是目标。"
            "任务开始时位于桌面中央的碗才是目标，腕部图中夹住的碗可能是干扰碗。"
        )
        paths = [reference, current, folder / "robot0_eye_in_hand.png"]
    prompt = (
        f"你在复核 LIBERO 桌面机械臂的执行结果。{views_prompt}"
        f"待复核动作是 {action}。{criteria}"
        "只按图中看得见的证据判断。遮挡、歧义或证据不足时选 uncertain。"
        "只返回 JSON 对象，字段为 status、next_action、evidence。"
        f"只允许以下 status 和 next_action 组合：{options}。"
        "evidence 写一句具体的画面依据。"
    )
    result = request_json(
        *connection, prompt,
        [image_part(path) for path in paths],
        on_retry=on_retry,
    )
    status = result.get("status")
    if not isinstance(status, str) or status not in transitions:
        raise ValueError(f"模型为 {action} 返回了无效的复核状态")
    if result.get("next_action") != transitions[status]:
        raise ValueError(f"模型为 {action} 返回了无效的状态和动作组合")
    evidence = result.get("evidence")
    if not isinstance(evidence, str) or not evidence.strip():
        raise ValueError("视觉模型没有提供画面依据")
    return {"status": status, "next_action": transitions[status], "evidence": evidence.strip()}
