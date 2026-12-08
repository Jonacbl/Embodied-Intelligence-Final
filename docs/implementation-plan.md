# MuJoCo 桌面操作闭环控制全流程实施方案

## 0. 实施路线与验收目标

在 Windows 11 上用 **WSL2 + Ubuntu 24.04** 运行仿真，把 Ubuntu 虚拟磁盘放在 **E 盘**。作业采用 **LIBERO 桌面场景 + MuJoCo 逆运动学抓放 + 云端视觉模型 API**。用全局与腕部相机观察每一步执行结果，用同一批初始状态做有无视觉纠错的对照。

首版沿用 LIBERO-Spatial 的「从桌面中央抓起黑碗并放到盘中」任务。该场景有两只黑碗、曲奇盒、烤盅、目标盘，以及柜子和炉子。指定**桌面中央区域的黑碗**为目标，把另一只黑碗保留为相似干扰物。三个任务阶段为**识别目标 → 抓取并抬起 → 放到盘中并复核**。正式版本复制并调整 BDDL 初始区域，保留原场景目标谓词。

| 里程碑 | 通过条件 |
|---|---|
| 环境装好 | Ubuntu 运行在 WSL2，`ext4.vhdx` 位于 E 盘 |
| 仿真跑通 | 输出全局与腕部相机各一张有效截图，并可执行一个控制步 |
| 抓放跑通 | 固定初始场景下连续完成正常抓放，达到 LIBERO 目标谓词 |
| 闭环跑通 | 首抓可控偏移导致抓空，模型根据实拍画面触发重试，第二次抓取后放置成功 |
| 实验成功 | 闭环组和对照组各完成同一批 15 个随机初始场景，日志支持复算指标，保留至少两个失败案例 |
| 可提交 | 代码、README、15 局原始日志、报告、演示录像及课堂汇报齐全 |

这是一份实施方案。仿真和 API 的冒烟脚本可按文档执行。闭环、控制与评测脚本需按下面的接口实现。版本组合、参数和实验结果以本机实际验证为准。本机检查时 C 盘约剩 5 GB，E 盘约剩 250 GB，WSL 尚未安装。

## 1. 在 E 盘安装 WSL2 和 Ubuntu

### 1.1 安装 WSL 组件

在 Windows 开始菜单找到 PowerShell，选择**以管理员身份运行**，执行：

~~~powershell
wsl --install --no-distribution
~~~

如果系统提示重启，先重启。然后在 PowerShell 执行：

~~~powershell
wsl --update
wsl --list --online
wsl --install -d Ubuntu-24.04 --location "E:\WSL\Ubuntu-24.04"
~~~

`E:\WSL\Ubuntu-24.04` 用作 Ubuntu 的独立安装目录。安装结束后启动 Ubuntu，按提示创建 Linux 用户名和密码。输入密码时终端不会显示字符。回到 PowerShell 验证：

~~~powershell
wsl -l -v
Get-ChildItem -LiteralPath 'E:\WSL\Ubuntu-24.04' -Filter '*.vhdx'
~~~

预期看到 `Ubuntu-24.04` 的 `VERSION` 是 `2`，并在 E 盘找到 `ext4.vhdx`。若仍提示不支持 `--location`，先确认 `wsl --version` 和 `wsl --help`。新版 WSL 若更新失败，保留错误信息并排查组件更新，避免误走默认路径，把 Ubuntu 装到 C 盘。WSL 组件与安装临时文件仍需要 C 盘余量。

### 1.2 将交换文件也放到 E 盘

如果要减少 WSL 在 C 盘的运行时占用，在 PowerShell 执行：

~~~powershell
New-Item -ItemType Directory -Force -Path 'E:\WSL' | Out-Null
notepad "$env:USERPROFILE\.wslconfig"
~~~

在文件中加入以下内容。已有 `[wsl2]` 段时，把 `swapFile` 合并到原段：

~~~ini
[wsl2]
swapFile=E:\\WSL\\swap.vhdx
~~~

保存后运行 `wsl --shutdown`，再打开 Ubuntu。Linux 下将工作目录、第三方库和虚拟环境放在 `~/embodied-final` 或 `~/src`。这些目录存在 Ubuntu 的 E 盘虚拟磁盘里。现有作业 PDF 可从 `/mnt/e/1st Courses/Embodied Intelligence/final` 读取。交付时再把代码和实验产物复制回 Windows 作业目录。

### 1.3 安装 WSL 组件时报 403

先在管理员 PowerShell 重试 `wsl --install --no-distribution`，命令末尾不要加反斜杠。如果仍返回 `403`，微软 WSL 仓库有同样命令报错的记录，改用微软的 MSI 离线安装方式。

1. 从 [WSL 最新稳定版](https://github.com/microsoft/WSL/releases/latest) 的 **Assets** 下载以 `.x64.msi` 结尾的文件。本机为 x64。可将安装包保存到 E 盘以减少 C 盘占用，然后双击安装。
2. 在管理员 PowerShell 启用虚拟机平台。如果系统提示需要重启，先重启。

~~~powershell
dism.exe /online /enable-feature /featurename:VirtualMachinePlatform /all /norestart
~~~

3. 回到 PowerShell，用 `wsl --version` 确认 WSL 组件可用，再执行 `wsl --install -d Ubuntu-24.04 --location "E:\WSL\Ubuntu-24.04"`。首次启动 Ubuntu 后按 1.1 节验证 E 盘上的 `ext4.vhdx`。

[微软 WSL 离线安装](https://learn.microsoft.com/windows/wsl/install#offline-install) · [同一安装命令的 403 记录](https://github.com/microsoft/WSL/issues/41412)。

## 2. 安装仿真环境并验证双相机

下列安装命令在 **Ubuntu 终端** 执行。首版使用 OSMesa 离屏 CPU 渲染，适合先验证 WSL2 能连续产出相机画面。视觉 API 在云端推理，本机无需为模型推理安装 CUDA。

~~~bash
sudo apt update
sudo apt install -y git curl ca-certificates build-essential \
  libosmesa6 libgl1 libglx-mesa0 libglib2.0-0t64 ffmpeg

curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
uv --version

mkdir -p ~/src ~/embodied-final
git clone https://github.com/Lifelong-Robot-Learning/LIBERO.git ~/src/LIBERO
git -C ~/src/LIBERO checkout 8f1084e3132a39270c3a13ebe37270a43ece2a01

cd ~/embodied-final
uv venv --python 3.10 --seed
source .venv/bin/activate

uv pip install 'numpy==1.23.5' 'scipy==1.11.4' 'numba==0.59.1' \
  'mujoco==2.3.7' 'robosuite==1.4.0' 'bddl==1.0.1' \
  'opencv-python==4.8.1.78' 'gym==0.25.2' 'cloudpickle==2.1.0' \
  'matplotlib==3.7.5' pillow pyyaml easydict termcolor requests
uv pip install -e ~/src/LIBERO
uv pip check

export MUJOCO_GL=osmesa
export PYOPENGL_PLATFORM=osmesa
~~~

这组依赖面向环境与控制模块。直接从 BDDL 加载场景，可跳过示范数据、训练脚本和预训练模型。每次新开 Ubuntu 终端时，重新激活 `.venv` 并设置两项渲染环境变量。安装通过后记录 `git -C ~/src/LIBERO rev-parse HEAD`、`uv pip freeze` 和 Ubuntu 版本。复现时将 LIBERO 的本机 editable 路径替换成上述 Git 提交及安装命令。

### 2.1 双相机冒烟测试

在 `~/embodied-final` 新建 `smoke_env.py`。LIBERO 首次加载时若询问是否自定义数据集路径，输入 `n`。

~~~python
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
~~~

运行：

~~~bash
python smoke_env.py
~~~

**通过条件**是 `outputs/smoke/` 产生两张可辨认的图片，分别来自外部相机和腕部相机，`goal_reached` 应为假。用 Windows 资源管理器打开 Ubuntu 工作目录检查，或在 Ubuntu 终端运行 `explorer.exe .`。原始渲染数组通常需要上下翻转，若实际装好的版本已经输出正向图像，以肉眼检查为准，将翻转归到统一取图函数里并确认只处理一次。

| 现象 | 排查方法 |
|---|---|
| `libOSMesa` 或 `OpenGL` 初始化失败 | 确认 Ubuntu 装了 `libosmesa6`，且两个渲染变量在启动 Python 前都已设置 |
| `libGL.so.1` 或 `cv2` 导入失败 | 检查 `libgl1`、`libglx-mesa0`、`libglib2.0-0t64` |
| MuJoCo 函数签名或 NumPy ABI 报错 | 运行 `uv pip check` 并核对版本，先恢复固定组合，再重跑冒烟测试 |
| 无头渲染太慢 | 评测保持 256×256，只在逻辑步骤结束时向 API 发送画面。录屏阶段另测更高分辨率和实际帧率 |
| 截图被夹爪遮挡 | 保留腕部图像，用全局视角补充，并在抓取后先抬到固定验证高度再取图 |

## 3. 将正常抓放做成可调用的控制原语

### 3.1 复制任务并限定可重复采样范围

1. 把冒烟测试里的 BDDL 复制到 `environment/tasks/tabletop_sorting.bddl`，继续使用 `LIBERO_Tabletop_Manipulation`。
2. 保持 `akita_black_bowl_1` 为目标、`akita_black_bowl_2` 为干扰物、`plate_1` 为目标盘。任务指令写成「将桌面中央区域的黑碗放到盘里」。保留 `(On akita_black_bowl_1 plate_1)`。
3. 从原始区域出发，逐步扩大两个黑碗及曲奇盒等干扰物的初始位置采样范围。起步可试着将各边界外扩 1～2 cm。目标区域与另一个黑碗的区域保持分离，避免语义歧义。盘子可小幅随机，柜子与炉子保持原位。每次扩大范围先检查碰撞、相机可见性和可达性。
4. 为每个种子生成一份初始状态并保存。用环境自己的采样器，必要时同时固定 `numpy.random` 和 `env.seed`。记录至少目标、干扰物和盘子的初始姿态。每个对照条件先重置，再用 `set_init_state` 载入同一份状态。首次落地后检查两组初始状态一致。正式采样若发生非法初始布局，明确记录并按预先固定的规则处理。正式开始前冻结种子、初始状态与场景配置。

### 3.2 末端逆运动学与夹爪

主线采用 MuJoCo 的末端位姿雅可比做**阻尼最小二乘逆运动学（DLS IK）**，用 robosuite 的 `JOINT_POSITION` 执行每步关节目标。

1. **读取机械臂状态。** 从环境的机器人模型解析末端 site、七个机械臂关节的 `qpos` / `qvel` 地址和关节限位。读取 site 的位置和旋转矩阵。通过 `mujoco.mj_jacSite` 取 3×nv 的平移雅可比和旋转雅可比，按七个机械臂 DoF 的列索引取子矩阵。robosuite 1.4 的 MuJoCo Python 对象可从 `env.sim.model._model` 和 `env.sim.data._data` 取得。封装此处并在冒烟阶段检查名称和维度。
2. **解小步关节增量。** 拼接世界坐标系下的位置误差及旋转向量误差。旋转误差可用 `Rotation.from_matrix(R_goal @ R_now.T).as_rotvec()`。用 `dq = J.T @ solve(J @ J.T + λ² I, error)`，限制关节步长和目标关节限位。阻尼和步长先在空载上下移动中调好。
3. **换算动作再推进仿真。** robosuite 1.4 的固定阻抗关节位置配置将归一化输入 `[-1, 1]` 映射为默认 `±0.05 rad` 的关节增量。先核对控制器实际配置，按实际范围归一化，再拼夹爪指令。不要直接送绝对关节角。每步调用 `env.step` 并检查收敛、碰撞风险和超时。先实际验证夹爪的开合符号，再冻结配置。
4. **按动作阶段执行。** `move_to_pose`、`open_gripper`、`close_gripper` 是基本接口。组合成 `grasp_and_lift(target_id)`、`place(destination_id)` 和 `realign(target_id)`。抓取用固定的夹具朝向接近碗沿，先到预抓姿态、垂直下降、闭合、轻提后抬高。在无干扰的场景调好相对碗沿的抓取位姿，再加入随机位置。移动到盘子上方时走台面上方的安全高度，下降释放、抬起退开，等场景稳定后检验结果。
5. **选择控制坐标来源。** 主实验可由仿真体位姿提供精确目标坐标，模型只看 RGB 确定目标、判断执行状态和决定恢复动作。两组使用相同坐标来源，并用可控的首抓偏移测试纠错。在报告中明确写出这项设置。若有余力，可用固定相机标定与桌面投影来替换定位模块。

**控制验收顺序**为夹爪开合 → 无负载到达安全点 → 固定位置夹起碗 → 放入盘中 → 小范围随机后重复。固定场景建议连续做通 3 次。首次出现抓不住时检查真实接触点、预抓姿态和碗沿尺寸，先把底层动作调通，再接大模型。

## 4. 接入视觉 API 和有限状态机

### 4.1 先独立验证 API 能看双相机图片

选可接收图片的模型，优先确认所在网络可访问、账号有额度，且接口支持多图。下面示例采用接受图像 Data URL 的 **Chat Completions 兼容接口**。如果选用其他协议，按该供应商官方文档调整请求适配器。设置 `VLM_CHAT_URL` 为完整 HTTPS 请求端点，设置 `VLM_MODEL` 为供应商实际模型标识，密钥在当前终端暗输，避免出现在历史、代码或日志里。

~~~bash
export VLM_CHAT_URL='替换成完整 HTTPS 请求端点'
export VLM_MODEL='替换成可接收图片的模型 ID'
read -rsp 'API Key: ' VLM_API_KEY
echo
export VLM_API_KEY
~~~

在仿真验证通过后用以下命令做一次独立请求：

~~~bash
python - <<'PY'
import base64
import os
from pathlib import Path

import requests


def image_part(path):
    encoded = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return {
        "type": "image_url",
        "image_url": {"url": "data:image/png;base64," + encoded},
    }


response = requests.post(
    os.environ["VLM_CHAT_URL"],
    headers={"Authorization": "Bearer " + os.environ["VLM_API_KEY"]},
    json={
        "model": os.environ["VLM_MODEL"],
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": "第一张是全局图，第二张是腕部图。"
                 "请分别描述两张图片中的夹爪和物体。看不清就明确说明。"},
                image_part("outputs/smoke/agentview_image.png"),
                image_part("outputs/smoke/robot0_eye_in_hand_image.png"),
            ],
        }],
    },
    timeout=(5, 30),
)
response.raise_for_status()
print(response.json()["choices"][0]["message"]["content"])
PY
~~~

通过条件是模型给出的描述能与两张图对照。`401/403` 先检查认证、账户权限和端点，`400` 检查模型 ID、图像字段及格式，`429` 查看配额和限速。响应超时或格式异常时，保持机械臂处于当前安全状态。正式程序应限时并捕获 API 异常。

### 4.2 规划和执行协议

第一轮给模型整句指令、全局与腕部图像及允许的技能，请它输出按顺序执行的子任务，例如：

~~~json
{
  "steps": [
    {"action": "IDENTIFY", "target": "center_black_bowl"},
    {"action": "GRASP_LIFT", "target": "center_black_bowl"},
    {"action": "PLACE", "target": "plate"}
  ]
}
~~~

模型只填状态、目标别名和枚举动作。程序将 `center_black_bowl`、`other_black_bowl`、`plate` 映射到已知场景对象。每执行完一个子任务或者恢复动作，拿到新观测后再请求模型判断。抓起后请求可带上抓前的一张参考图，明确图像时序。返回示例：

~~~json
{
  "status": "empty_grasp",
  "next_action": "REALIGN",
  "target": "center_black_bowl",
  "evidence": "夹爪抬起后未夹住物体，目标黑碗仍在桌面中央。"
}
~~~

| 模型观察 | 允许后续动作 |
|---|---|
| 已识别目标且目标在可达区 | `GRASP_LIFT` |
| 正确黑碗随夹爪抬起 | `PLACE` |
| 抓空且目标可见 | `REALIGN`，再取图确认，随后允许 `GRASP_LIFT` |
| 抓到了另一只黑碗 | 移到预选安全释放区，放回并抬起，再取图重新确认目标 |
| 夹持或放置位置偏移 | 夹持稳定时重新对齐盘子；已掉落时重新定位并受限重试 |
| 目标被挡住或图像结论不确定 | 调整到验证视角，再取图确认一次，仍不确定则终止该局 |
| 画面确认目标在盘中且夹爪已退开 | `FINISH`，用仿真谓词评分 |

控制程序校验 JSON、目标别名和状态迁移。设置总上限，例如每局最多 **12 个逻辑动作、2 次恢复重试、900 步仿真控制、180 秒墙钟时间**。设置 `horizon` 时与仿真控制上限对齐，所有动作中都检查终止条件。API 请求最多补发一次，补发仍计入墙钟预算。记录模型判定和真实评测结果。仿真成功谓词供评测记录使用，不能代替模型触发纠错。

### 4.3 让抓空演示可复现

只在第一次下降抓取时加入横向位置偏移。先在固定场景做小范围扫描，找一个**能实际抓空、不会撞到干扰物**的偏移，再冻结偏移值和方向。偏移由执行器施加，模型只根据画面作出判断。若模型返回 `REALIGN`，则打开夹爪、回安全高度、对齐目标、拍摄新图，再按模型指令重抓。后续抓取使用重新对齐后的目标坐标。

日志要保留这条链路：

~~~text
首抓闭合 → 抬起 → 双相机画面 → 模型判断抓空
→ 重新对齐 → 再次拍摄并确认 → 重抓并抬起
→ 模型判断已抓到目标 → 放到盘中 → 最终评分
~~~

可先用固定 JSON 响应调通状态机的转换和超时。正式实验与录屏要换成真实 API，并在日志中标明运行模式。

## 5. 正式实验、指标和失败分析

### 5.1 分组与执行顺序

| 条件 | 局数 | 做法 |
|---|---:|---|
| A 组，视觉闭环 | 15 | 使用视觉模型进行初始拆解和逐步检查，允许在预算内恢复 |
| B 组，无视觉纠错对照 | 15 | 使用同一份初始计划、同样的底层动作与首次扰动，按一次性计划顺序执行，跳过执行后视觉纠错 |

1. 用固定场景跑通恢复。另选少量开发种子调试偏移和重试上限。冻结配置后，再跑正式种子。
2. 生成 15 个正式场景，例如种子 `0–14`。可预先指定其中 5 局施加固定首抓偏移，另 10 局按正常情况运行。两组共享每局的初始状态和扰动配置。标明该结果适用于这套正常与扰动混合条件。
3. 对每个种子执行 A、B 两组，并保存这对运行记录。两组共享同一次初始视觉规划结果，避免模型初始计划差异干扰对照。重试预算和动作速度使用同一份配置。若 API 故障，保留该局原始记录、标记为基础设施故障并披露处理方式。补跑时保留 attempt 编号和原因。
4. 用同一份汇总脚本分别输出全部局、无扰动局、扰动局的结果。报告写出分子和分母，15 局样本用描述性结果即可。没有观测到改进时，如实分析失败链路。

### 5.2 指标口径与记录

| 指标 | 计算方法 |
|---|---|
| 最终成功率 | 用 `env.check_success()` 检查静稳后的目标状态。成功局数除以该组总局数，给出 `成功局数/15` |
| 阶段得分 | 未确认抓到目标为 0。抓起正确目标且在验证高度稳定持有为 50。最终达到放置目标为 100。每局取达到的最高等级 |
| 平均步数 | 以每次高层原语调用为 1 个逻辑动作，包含失败与恢复动作，全组求平均。另存每局实际 `env.step` 数 |
| 恢复成功率 | 在注入扰动且实际发生首抓失败的局中，最终完成放置的比例，注明分母 |
| 耗时与 API 请求数 | 每局记录墙钟时间、API 调用次数和错误，便于分析闭环成本 |

阶段评分由仿真真值独立核对。例如碗的高度相对抓前上升，并在连续若干控制步保持在夹爪附近，再结合接触或相对位姿确认。开发阶段冻结高度和连续步数阈值，两个条件共用。`check_success()` 只负责目标谓词，不能直接用来判断中途是否夹起来过。

每次动作保存一行 JSONL，包括 `run_id`、`condition`、`seed`、`step`、`phase`、`action`、`retry_count`、`disturbance`、`image_paths`、`model_status`、`error_type` 和时间戳。每局摘要另存 CSV 或 JSON，至少包含 `success`、`score`、`logical_steps`、`sim_steps`、`recovery_success`、`wall_seconds`。用相对路径引用两路截图。保留模型 ID、提示词版本、场景文件版本和原始日志，API 密钥不进入产物。

### 5.3 两个典型失败案例

从运行记录里选两条能用截图和日志证实的案例。一条优先选「首次抓空后恢复」，另一条优先选「遮挡误判」「夹持滑落」「抓错干扰碗」或「放置偏移」等实际观察到的行为。若正式 15 局没有出现第二类失败，可另做标明条件的压力测试，例如调整摩擦或增加相机遮挡，并单独记录。

每条案例写清 **初始条件 → 关键截图 → 模型判断 → 实际动作 → 真值与结果 → 原因 → 可验证的改进**。记录时间点，便于定位录像与日志。

## 6. 代码结构、运行入口与提交

建议目录如下。除冒烟脚本外，下面的文件及其命令是团队要实现的交付接口。

~~~text
embodied-final/
  README.md
  smoke_env.py
  requirements-lock.txt
  environment/
    libero_env.py
    tasks/tabletop_sorting.bddl
  control/
    primitives.py
    vlm_client.py
    closed_loop.py
  evaluation/
    run.py
    summarize.py
    configs/paired.yaml
  outputs/
    smoke/
    demo/
    formal/
  report/
    report.pdf
    demo.mp4
~~~

README 验收时应支持类似的入口：

~~~bash
# 确认仿真与相机
python smoke_env.py

# 生成一局可复现的抓空恢复，保存双相机截图、日志和视频帧
python -m evaluation.run --config evaluation/configs/paired.yaml \
  --condition closed_loop --seed 2026 --force-first-miss --out outputs/demo

# 正式批量实验。paired 模式应在同一批 15 个场景上跑两组
python -m evaluation.run --config evaluation/configs/paired.yaml \
  --condition paired --out outputs/formal

# 从原始日志生成逐局表、对照结果和报告用统计
python -m evaluation.summarize --input outputs/formal
~~~

| 提交项 | 评分占比 | 必交内容 |
|---|---:|---|
| 代码与日志 | 35% | 环境、控制、评测分目录，README，闭环组 15 局原始运行日志。随附对照组原始数据和汇总表便于复算 |
| 课程报告 | 45% | 4～6 页 PDF，系统框图、闭环恢复机制、对照结果、至少 2 个失败案例、组员分工 |
| 课堂演示 | 20% | 2～3 分钟仿真录屏，必须包含一次完整的抓空后自动重新抓取成功。课堂汇报 5 分钟并答疑 |

录像用全局为主画面、腕部为辅助画面，同步字幕显示步骤和模型判定。保存连续的首抓失败、模型判定、重新对齐、第二次抓取和放置画面。报告可以用一张框图串起「任务指令 → 视觉模型 → 动作执行 → 双相机回传」，用一张表对比两组，再用两组截图呈现失败案例。提交前从 README 在干净终端重跑冒烟和演示，核对日志与报告数据一致、录像时长符合要求。

推荐按 5～8 个工作日安排课余推进。第 1～2 天处理 WSL、环境和双相机，第 3～4 天调通固定及随机抓放，第 5 天打通视觉请求与恢复，第 6～8 天跑对照、补失败证据、写报告和录制演示。多人组可以并行负责环境和底层、视觉闭环、评测与报告，统一约定动作接口和日志字段。

## 参考资料

- 课程要求见同目录 [MuJoCo桌面操作闭环控制_课程大作业.pdf](MuJoCo桌面操作闭环控制_课程大作业.pdf)。
- [Microsoft WSL 安装与命令](https://learn.microsoft.com/windows/wsl/basic-commands) · [虚拟磁盘说明](https://learn.microsoft.com/windows/wsl/disk-space) · [交换文件配置](https://learn.microsoft.com/windows/wsl/wsl-config)。
- [uv 安装](https://docs.astral.sh/uv/getting-started/installation/)。
- [LIBERO 官方仓库](https://github.com/Lifelong-Robot-Learning/LIBERO/tree/8f1084e3132a39270c3a13ebe37270a43ece2a01) · [桌面任务 BDDL](https://github.com/Lifelong-Robot-Learning/LIBERO/blob/8f1084e3132a39270c3a13ebe37270a43ece2a01/libero/libero/bddl_files/libero_spatial/pick_up_the_black_bowl_from_table_center_and_place_it_on_the_plate.bddl) · [双相机环境封装](https://github.com/Lifelong-Robot-Learning/LIBERO/blob/8f1084e3132a39270c3a13ebe37270a43ece2a01/libero/libero/envs/env_wrapper.py)。
- [robosuite 1.4 关节位置控制配置](https://github.com/ARISE-Initiative/robosuite/blob/v1.4.0/robosuite/controllers/config/joint_position.json) · [MuJoCo 2.3.7 API](https://mujoco.readthedocs.io/en/2.3.7/APIreference/APIfunctions.html)。
