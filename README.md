# MuJoCo 桌面操作闭环控制

具身智能课程项目。在 LIBERO-Spatial 仿真场景中，Franka Panda 根据整句指令把桌面中央的黑碗放到盘中。场景中还有一只相同外观的黑碗。视觉语言模型先结合两路相机画面生成逐步计划。执行器每完成一个子任务或恢复动作，就把最新的全局与腕部画面发回模型，等待复核再继续。

[实验结果](#实验结果) · [项目结构](#项目结构) · [环境与安装](#1-环境与安装) · [离线验证](#2-验证双相机和抓放) · [启动闭环演示](#4-启动闭环演示) · [运行配对实验](#5-运行配对实验) · [XFCE 图形桌面](docs/xfce-remote-desktop.md)

| 视角 | 首次抓空 | 重试抓起 | 最终放置 |
| --- | --- | --- | --- |
| 全局 | ![全局视角，首次抓空](results/demo/lift-1-overview.png) | ![全局视角，重试抓起](results/demo/lift-2-overview.png) | ![全局视角，最终放置](results/demo/placement-overview.png) |
| 腕部 | ![腕部视角，首次抓空](results/demo/lift-1-wrist.png) | ![腕部视角，重试抓起](results/demo/lift-2-wrist.png) | ![腕部视角，最终放置](results/demo/placement-wrist.png) |

## 实现

- **运动控制。** 使用 MuJoCo 末端雅可比矩阵和阻尼最小二乘逆运动学计算 Panda 的关节增量，经 robosuite 的 `JOINT_POSITION` 控制器执行。抓取原语从仿真状态读取目标碗位置，检查双指接触和抬升高度。放置原语读取盘子位置，并在机械臂退开后检查 LIBERO 目标谓词是否连续保持 20 步。
- **整句规划。** 程序将原始指令、初始双相机画面和可调用技能交给模型。模型返回有序的 `action`、`target` 列表。当前场景支持 `IDENTIFY(center_black_bowl)`、`GRASP_LIFT(center_black_bowl)`、`PLACE(plate)` 三步。识别是一个视觉步骤，无需移动机械臂。歧义指令、超出场景能力的目标及无效计划会在执行前终止。
- **逐步复核。** 每步保存 480 × 480 的全局图和腕部图。抓取时额外拍摄同角度的低视角对比图，第一张在碗落稳后、夹爪下探前拍摄，第二张在抓取结束后拍摄。模型用对比图判断碗底是否离桌，再用腕部图检查夹持。抓取结论不明确或与接触检查冲突时，换一个虚拟机位复核一次，无需移动机械臂。其他步骤使用最新全局图、腕部图和初始全局图。
- **失败恢复。** 抓取复拍仍不确定或与仿真接触检查冲突时，由目标碗的接触状态决定继续搬运或重新对准。确认夹爪空闲并通过对准复核后才重抓。检测到放偏且允许安全重抓时，回到抓取步骤。每局最多恢复两次，并受 18 个逻辑步骤和 3000 个仿真步限制。放置原语完成释放和退让，且 LIBERO 目标谓词连续 20 步成立时，即可确认放置成功。日志会记录仿真检查对视觉决策的修正。网络传输使用 JPEG，现场原图保存为 PNG。遇到连接中断、超时或 HTTP 502/503/504 时最多补发一次，期间保持当前仿真状态。
- **配对评测。** 每个种子保存一份初始仿真状态，两组从同一状态出发并执行同一份模型计划。对照组按计划依次执行，跳过逐步视觉复核与恢复。种子 0、3、6、9、12 的两组都在首次抓取时沿世界坐标 Y 轴偏移 75 mm，制造可重复的抓空。

## 实验结果

### 本地 Qwen3-VL 与仿真反馈闭环

使用 `qwen3-vl:2b-instruct` 完成 30 局配对实验。闭环组在无扰动时成功 10/10 局，在首抓偏移 75 mm 时成功 4/5 局，总成功率为 93.3%（14/15）。同轮对照组为 66.7%（10/15）。部署命令、重抓判据及结果口径见[本地部署与闭环方法](docs/local-vlm.md)。

### 整句规划与逐步视觉复核

在 Ubuntu 24.04（WSL2）使用 `gemini-3.8-flash` 完成种子 0–14 的 30 局配对实验。每个种子保存独立的初始仿真状态，两组共用同一份初始状态和模型计划。种子 0、3、6、9、12 注入 75 mm 首抓偏移，其余 10 个种子保持正常抓取条件。

15 份模型计划均通过动作、目标和顺序校验，拆解结果都是 `IDENTIFY(center_black_bowl) → GRASP_LIFT(center_black_bowl) → PLACE(plate)`。闭环组的 55 次逐步复核给出了 15 次目标识别、5 次抓空、5 次对准、15 次夹持和 15 次放置确认。5 局扰动试验在模型识别到抓空后各重抓一次，最终全部放置成功。15 局闭环放置均通过视觉复核和 LIBERO 目标谓词检查。

| 组别 | 无扰动成功 | 有扰动成功 | 总成功率 | 抓取恢复次数 | 逐步复核次数 | 复核请求补发次数 | 平均每局用时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 闭环组 | 10/10 | 5/5 | 15/15（100%） | 5 | 55 | 3 | 41.30 秒 |
| 对照组 | 10/10 | 0/5 | 10/15（66.7%） | 0 | 0 | 0 | 9.48 秒 |

每局用时包含控制、渲染、复核和复核请求补发。共享规划单独计时，平均每个种子 7.37 秒。规划请求补发 1 次，逐步复核请求补发 3 次，均在补发后返回。对照组的 5 局扰动试验均因未能夹住目标碗而在尝试放置时停止。验证范围为当前 LIBERO 黑碗抓放任务及上述 15 个初始场景。

逐种子计划、事件日志、相机图像和初始状态保存在本次实验目录 `outputs/stepwise-full-20261210-202805/`。[30 局逐步复核实验 CSV](results/stepwise-trials.csv)

### 早期抬升复核实验

下表记录加入整句规划和逐步复核前的流程。当时闭环组只在抓取抬升后请求视觉模型。

成功定义为任务结束时 LIBERO 的 `On(akita_black_bowl_1, plate_1)` 谓词成立。用时为每局记录的平均墙钟时间，包含控制、渲染与请求等开销。

| 组别 | 无扰动成功 | 有扰动成功 | 总成功率 | 总重试数 | 总视觉请求数 | 平均用时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 闭环组 | 10/10 | 5/5 | 15/15（100%） | 5 | 20 | 23.72 秒 |
| 对照组 | 10/10 | 0/5 | 10/15（66.7%） | 0 | 0 | 8.80 秒 |

5 局对照组扰动试验都在尝试抬到搬运高度时因未夹住碗而终止。以种子 0 为例，视觉模型识别到夹爪为空，触发重新对准。第二次抬起后，模型判定已夹持并允许放置，最终通过任务谓词检查。[种子 0 事件日志](results/demo/events.jsonl)

本次实验覆盖单一仿真任务和一种预设首抓扰动。物体定位、抓取与放置路径依赖仿真状态，视觉模型负责抬起后的动作选择。按当前实验设计，结果反映整套视觉反馈与重试策略的收益，单独评估视觉模型的贡献还需要加入具备其他反馈与重试机制的对照组。

- [30 局汇总 CSV](results/trials.csv)
- [30 局原始记录 ZIP](results/raw-trials.zip) 包含每局事件、相机截图、15 份初始状态和汇总表。

## 1. 环境与安装

| 项目 | 已验证的配置 |
| --- | --- |
| 操作系统 | Windows 11 上的 WSL2，Ubuntu 24.04 |
| Python | 3.10，使用 `uv` 创建项目里的 `.venv` |
| 仿真 | MuJoCo 2.3.7、robosuite 1.4.0、固定版本的 LIBERO |
| 渲染 | OSMesa CPU 离屏渲染，无需显卡、图形桌面或显示器 |
| 视觉接口 | 兼容 Chat Completions 的多模态 API，支持本地 Ollama 和需要 API Key 的 HTTPS 服务 |

尚未安装 WSL 时，先在管理员 PowerShell 执行 `wsl --install -d Ubuntu-24.04`，按提示重启并完成 Ubuntu 用户初始化。

**可选：安装 XFCE 图形桌面。** 想从 Windows 远程桌面进入 Ubuntu、用文件管理器查看项目和截图，可以在 Ubuntu 初始化完成后配置 XFCE 和 xrdp。[XFCE 安装与远程连接教程](docs/xfce-remote-desktop.md)

以下 Bash 命令都在 **Ubuntu 终端** 执行。进入包含 `README.md`、`requirements.txt` 和 `src/` 的项目根目录后安装依赖。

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
```

如果已经克隆过 LIBERO，可跳过它的 `git clone` 命令，继续切换到上述提交。仿真使用 LIBERO 自带的场景和资产，无需下载训练数据或模型权重。首次导入 LIBERO 时，如果询问是否指定自定义数据集路径，输入 `n`。

## 2. 验证双相机和抓放

完成安装后，先运行这两项离线检查。重新打开终端后，直接运行仿真 Python 脚本前，也要先进入项目根目录并执行下面的 `source` 和 `export`。

```bash
source .venv/bin/activate
export MUJOCO_GL=osmesa
export PYOPENGL_PLATFORM=osmesa

python src/smoke_env.py
python src/pick_place_smoke.py
```

双相机测试会打印 `action_dim = 8 goal_reached = False`，表示仿真已执行控制步，抓放任务尚未开始。检查 `outputs/smoke/` 中的全局和腕部截图。抓放测试会重复执行 3 次，每次成功会打印 `goal_reached=True`，对应截图保存在 `outputs/pick_place/`。

## 3. 配置视觉 API

### 本地 Ollama

在项目所在的 WSL 中启动 Ollama 并运行 `ollama pull qwen3-vl:2b-instruct`。可用 `curl http://127.0.0.1:11434/v1/models` 检查服务和模型。首次安装见[本地部署与闭环方法](docs/local-vlm.md)。将下面两行写入项目根目录的 `.env`。

```dotenv
VLM_CHAT_URL=http://127.0.0.1:11434/v1/chat/completions
VLM_MODEL=qwen3-vl:2b-instruct
```

本机回环 HTTP 接口免 API Key，图片直接发给本机服务。

### 云端 HTTPS

切换到云端时，将 `.env` 中的地址、模型和 API Key 换成供应商提供的值。首次创建 `.env` 可以使用模板。

```bash
cp -n .env.example .env
nano .env
```

| 配置项 | 填写方式 |
| --- | --- |
| `VLM_CHAT_URL` | 供应商完整的 HTTPS 请求地址，通常以 `/v1/chat/completions` 结尾，须支持 `image_url` 图片输入 |
| `VLM_MODEL` | 供应商提供的多模态模型 ID。归档实验使用 `gemini-3.8-flash` |
| `VLM_API_KEY` | 对应供应商的 API Key。项目通过 `.gitignore` 排除 `.env` |
| `VLM_HTTPS_PROXY` | 可选。仅在 WSL 访问该接口需要代理时填写 |

### 视觉样例验证

可先用两对已知抓取状态的画面检查 API。运行前确认已按第 2 节设置 Python 和渲染环境。成功时，两条输出的 `status` 应分别为 `held` 和 `empty_grasp`。

```bash
python src/capture_vision_samples.py
bash src/run_vision.sh
```

## 4. 启动闭环演示

在 Ubuntu 终端进入项目根目录，运行下方命令。启动脚本会使用项目的 `.venv`，并自动设置离屏渲染环境。演示使用种子 0，主动让第一次抓取偏移 75 mm。

```bash
demo_dir="outputs/demo-$(date +%Y%m%d-%H%M%S)"
bash src/run_vision.sh --closed-loop --seed 0 --force-first-miss \
  --instruction "请从桌面中央拿起黑碗，然后放到盘子上。" --output "$demo_dir"
cat "$demo_dir/trials.csv"
```

成功的恢复演示依次记录目标识别、第一次抓空、重新对准、再次抬起及放置。可用以下文件核对模型和机械臂的交互。

| 输出 | 核对内容 |
| --- | --- |
| `seed_00_plan/events.jsonl` | 原始整句指令、初始画面路径和模型返回的三个子任务 |
| `seed_00_closed_loop/events.jsonl` | 每步的动作、画面路径、模型判定、画面依据、后续动作、仿真修正和网络补发原因 |
| `seed_00_closed_loop/step_*/` | 全局图、腕部图，以及抓取步骤中的 `grasp_before.png` 和 `grasp_side.png` |
| `trials.csv` | 最终成功、阶段得分和步骤数。机械臂恢复记在 `retries`，复核调用记在 `api_calls`，额外网络补发记在 `api_retries`。共享规划请求单独记在规划日志里 |

可省略 `--instruction` 使用默认整句指令。若重跑，请使用新的输出目录。

### 抓错恢复演示

`--force-first-wrong-object` 将干扰碗移到可抓取的位置，并让机械臂首抓确实抬起干扰碗。视觉复核报告 `wrong_object` 时进入 `RETURN_DISTRACTOR`。若视觉决定与仿真接触状态冲突，系统补拍一次，再依据两只碗的接触状态选择恢复动作。确认夹爪只持有干扰碗后，机械臂将它移到桌面暂放区、松爪并退开。干扰碗放稳并完成视觉复核后，系统重新对准目标碗并重抓。对准步骤记录腕部相机光轴的落点误差，空夹爪且误差不超过 20 mm 时可用几何判据纠正视觉误判。

```bash
wrong_dir="outputs/wrong-object-$(date +%Y%m%d-%H%M%S)"
bash src/run_vision.sh --closed-loop --seed 0 --force-first-wrong-object --output "$wrong_dir"
cat "$wrong_dir/trials.csv"
```

查看 `first_lift_distractor_held` 和 `success`，并在 `seed_00_closed_loop/events.jsonl` 核对 `distractor_returned` 事件。一次错抓恢复计入一次重试，包含暂放干扰碗和重新对准两个逻辑动作。

种子 0 实测首抓夹住干扰碗，一次恢复后将目标碗放到盘中。[抓错恢复试验 CSV](results/wrong-object-trial.csv)

## 5. 运行配对实验

先用种子 0 和 1 试跑有扰动、无扰动两种场景，共 4 局。确认输出后，可运行完整的 15 个种子 × 2 组，共 30 局。

```bash
bash src/run_vision.sh --closed-loop --paired --only-seeds 0 1 \
  --output "outputs/paired-small-$(date +%Y%m%d-%H%M%S)"

bash src/run_vision.sh --closed-loop --paired \
  --output "outputs/paired-$(date +%Y%m%d-%H%M%S)"
```

每次评测会输出 `trials.csv`、初始状态 `seed_*_initial.npy`、共享规划目录及两组各自的事件日志与相机截图。历史结果可在 [results/](results/) 查看。

### 摩擦与质量压力测试

每次只改变一个变量。各档位和两组共用同一份初始状态和模型计划，自动关闭原配对实验中的首抓位置偏移。传入 `--only-seeds 0` 可先用一个场景试跑，去掉这项参数后会使用种子 0–14。

```bash
stress_id="$(date +%Y%m%d-%H%M%S)"
bash src/run_vision.sh --closed-loop --paired --only-seeds 0 \
  --stress-friction 0.10 0.95 1.40 --output "outputs/stress-friction-$stress_id"
bash src/run_vision.sh --closed-loop --paired --only-seeds 0 \
  --stress-mass 0.5 1 2 --output "outputs/stress-mass-$stress_id"
```

- **摩擦。** 修改目标碗表面的滑动摩擦系数。这个设置可能影响碗与桌面、夹爪和盘子的接触。桌面的滑动摩擦系数为 0.60，此场景等优先级的桌面与碗接触取两者的较大值。报告应同时列出设置值 `stress_value` 和抓取前实测的桌面接触值 `effective_table_sliding_friction`。
- **质量。** 按档位同时缩放目标碗质量和转动惯量，保持其几何与质量分布比例。用 `target_mass_kg` 核对实际质量。

各局的成功、阶段得分、逻辑步数、恢复次数和耗时保存在 `trials.csv`。抓取前的接触测量另存为 `stress_measurement` 事件。如果测量时没有桌面接触，CSV 中的接触值留空，事件中记录空列表。

种子 0 的试跑中，摩擦三档的两组均成功。质量两倍时两组均因抓取或恢复过程中的接触检查失败。[摩擦试跑 CSV](results/friction-stress-trials.csv) · [质量试跑 CSV](results/mass-stress-trials.csv)

## 启动故障排查

| 现象 | 检查方式 |
| --- | --- |
| 找不到 `.venv/bin/python` | 确认在 Ubuntu 中完成第 1 节安装，且当前项目根目录下有 `.venv` |
| `ModuleNotFoundError: No module named 'libero'` | 激活项目虚拟环境后，按第 1 节用 `editable_mode=compat` 安装 LIBERO |
| OpenGL 或 OSMesa 初始化失败 | 检查系统是否安装 `libosmesa6`，直接运行 Python 时确认两个渲染变量已经导出 |
| 视觉接口返回 HTTP 401 | 检查 `VLM_API_KEY` 是否仍有效且属于该地址对应的供应商 |
| 提示输出目录已存在 | 更换 `--output` 的路径后重新运行 |

## 项目结构

```text
.
├── src/
│   ├── run_vision.sh              # 视觉测试与闭环实验的启动入口
│   ├── run_gemini_vision.sh       # 兼容原启动脚本名
│   ├── closed_loop.py             # 闭环控制与配对评测
│   ├── task_protocol.py          # 任务拆解、逐步复核与响应校验
│   ├── stress_test.py            # 目标碗摩擦与质量压力测试
│   ├── vision_check.py            # 视觉 API 与模型响应校验
│   ├── capture_vision_samples.py  # 双相机采集与可控抓空
│   ├── control_smoke.py           # 机械臂逆运动学与关节控制
│   ├── grasp_smoke.py             # 抓取及抬升验证
│   ├── pick_place_smoke.py        # 放置及目标谓词验证
│   └── smoke_env.py               # 仿真环境与双相机测试
├── docs/                         # 课程任务书、实施方案与 XFCE 远程桌面教程
├── results/                      # 归档的评测记录和演示截图
├── requirements.txt              # Python 依赖版本
├── .env.example                  # 视觉 API 配置模板
└── README.md
```

本地虚拟环境 `.venv/`、视觉配置 `.env` 和运行生成的 `outputs/` 都位于项目根目录，由 Git 忽略。

原实施方案保留了开发前的设计和环境记录。复现命令与实验口径以本页为准。[课程任务书](docs/assignment.pdf) · [原实施方案](docs/implementation-plan.md) · [WSL 图形桌面配置](docs/wsl-desktop.md) · [XFCE 远程使用教程](docs/xfce-remote-desktop.md)
