# MuJoCo 桌面操作闭环控制

具身智能课程项目。在 LIBERO-Spatial 仿真场景中，Franka Panda 从桌面中央抓取黑碗并放到盘中。场景中还有一只相同外观的黑碗。每次尝试抬起后，闭环组向视觉语言模型发送全局和腕部相机画面，根据模型判断决定放置、重新对准或补拍。在 15 个配对种子的实验中，闭环组成功 15 局，对照组成功 10 局。

| 视角 | 首次抓空 | 重试抓起 | 最终放置 |
| --- | --- | --- | --- |
| 全局 | ![全局视角，首次抓空](results/demo/lift-1-overview.png) | ![全局视角，重试抓起](results/demo/lift-2-overview.png) | ![全局视角，最终放置](results/demo/placement-overview.png) |
| 腕部 | ![腕部视角，首次抓空](results/demo/lift-1-wrist.png) | ![腕部视角，重试抓起](results/demo/lift-2-wrist.png) | ![腕部视角，最终放置](results/demo/placement-wrist.png) |

## 实现

- **运动控制。** 使用 MuJoCo 末端雅可比矩阵和阻尼最小二乘逆运动学计算 Panda 的关节增量，经 robosuite 的 `JOINT_POSITION` 控制器执行。抓取原语从仿真状态读取目标碗位置，检查双指接触和抬升高度。放置原语读取盘子位置，并在机械臂退开后检查 LIBERO 目标谓词是否连续保持 20 步。
- **双相机反馈。** 抬起后采集两张 480 × 480 图像。模型给出 `held → PLACE`、`empty_grasp → REALIGN` 或 `uncertain → REOBSERVE`，程序校验状态和动作的组合。重新对准时用正常抓取原语再试一次。如果接触检查发现碗仍在夹爪中，程序中止会松开夹爪的恢复动作。
- **配对评测。** 每个种子保存一份初始仿真状态，并在两组中恢复同一份状态。对照组直接尝试放置。种子 0、3、6、9、12 的两组都在首次抓取时沿世界坐标 Y 轴偏移 75 mm，制造可重复的抓空。

## 实验结果

成功定义为任务结束时 LIBERO 的 `On(akita_black_bowl_1, plate_1)` 谓词成立。用时为每局记录的平均墙钟时间，包含控制、渲染与请求等开销。

| 组别 | 无扰动成功 | 有扰动成功 | 总成功率 | 总重试数 | 总视觉请求数 | 平均用时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 闭环组 | 10/10 | 5/5 | 15/15（100%） | 5 | 20 | 23.72 秒 |
| 对照组 | 10/10 | 0/5 | 10/15（66.7%） | 0 | 0 | 8.80 秒 |

5 局对照组扰动试验都在尝试抬到搬运高度时因未夹住碗而终止。以种子 0 为例，视觉模型识别到夹爪为空，触发重新对准。第二次抬起后，模型判定已夹持并允许放置，最终通过任务谓词检查。[种子 0 事件日志](results/demo/events.jsonl)

本次实验覆盖单一仿真任务和一种预设首抓扰动。物体定位、抓取与放置路径依赖仿真状态，视觉模型负责抬起后的动作选择。按当前实验设计，结果反映整套视觉反馈与重试策略的收益，单独评估视觉模型的贡献还需要加入具备其他反馈与重试机制的对照组。

- [30 局汇总 CSV](results/trials.csv)
- [30 局原始记录 ZIP](results/raw-trials.zip) 包含每局事件、相机截图、15 份初始状态和汇总表。

## 环境安装

已运行的环境为 WSL2 / Ubuntu 24.04、Python 3.10、MuJoCo 2.3.7 和 OSMesa CPU 离屏渲染。在 Ubuntu 终端进入仓库根目录并执行以下命令。仿真使用 LIBERO 仓库自带的任务定义和资产。

```bash
sudo apt update
sudo apt install -y git curl ca-certificates build-essential libosmesa6 libgl1 libglx-mesa0 libglib2.0-0t64

# 已安装 uv 时可跳过安装命令
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

mkdir -p "$HOME/src"
git clone https://github.com/Lifelong-Robot-Learning/LIBERO.git "$HOME/src/LIBERO"
git -C "$HOME/src/LIBERO" checkout 8f1084e3132a39270c3a13ebe37270a43ece2a01

uv venv --python 3.10 --seed
source .venv/bin/activate
uv pip install -r requirements.txt
uv pip install --config-settings editable_mode=compat -e "$HOME/src/LIBERO"
uv pip check

export MUJOCO_GL=osmesa
export PYOPENGL_PLATFORM=osmesa
python smoke_env.py
python pick_place_smoke.py
```

第一次导入 LIBERO 时，如果询问是否自定义数据集路径，输入 `n`。双相机测试输出到 `outputs/smoke/`。抓放测试重复执行 3 次，截图保存到 `outputs/pick_place/`。这两项可离线运行。

## 运行视觉闭环

将 `.env.example` 复制为 `.env`。将 `VLM_CHAT_URL` 设为供应商完整的 HTTPS Chat Completions 地址，填写 `VLM_MODEL` 和 `VLM_API_KEY`。供应商接口需支持 `image_url` 图片输入。归档实验的模型标识为 `gemini-3.8-flash`，复现时使用供应商当前提供的模型 ID。新开的终端如需直接运行仿真 Python 脚本，须重新激活虚拟环境并设置上述两个渲染环境变量。

```bash
# 可选，先用两对已知抓取状态的画面检查视觉接口
python capture_vision_samples.py
bash run_vision.sh

# 固定种子，主动制造一次抓空
bash run_vision.sh --closed-loop --seed 0 --force-first-miss --output outputs/demo

# 15 个种子 × 2 组
bash run_vision.sh --closed-loop --paired --output outputs/paired

# 仅跑一个有扰动种子和一个无扰动种子
bash run_vision.sh --closed-loop --paired --only-seeds 0 1 --output outputs/paired-small
```

每次运行请使用新的输出目录。运行目录包含 `trials.csv`、初始状态 `seed_*_initial.npy` 和每局的 `events.jsonl` 与截图。

## 仓库导航

| 路径 | 内容 |
| --- | --- |
| `closed_loop.py` | 主入口，执行视觉闭环或配对对照 |
| `control_smoke.py`、`grasp_smoke.py`、`pick_place_smoke.py` | 逆运动学和抓放原语，可分别运行 |
| `capture_vision_samples.py`、`vision_check.py` | 双相机采集、视觉 API 请求与输出校验 |
| `results/` | 配对评测记录、固定场景事件和截图 |
| `docs/` | [课程任务书](docs/assignment.pdf)、[原实施方案](docs/implementation-plan.md)、[WSL 图形桌面指南](docs/wsl-desktop.md) |

原实施方案保留了开发前的设计和环境记录。复现命令与实验口径以本页为准。
