# MuJoCo 桌面操作闭环控制

具身智能课程项目。在 LIBERO-Spatial 仿真场景中，Franka Panda 从桌面中央抓取黑碗并放到盘中。场景中还有一只相同外观的黑碗。每次尝试抬起后，闭环组向视觉语言模型发送全局和腕部相机画面，根据模型判断决定放置、重新对准或补拍。在 15 个配对种子的实验中，闭环组成功 15 局，对照组成功 10 局。

[项目结构](#项目结构) · [环境与安装](#1-环境与安装) · [离线验证](#2-验证双相机和抓放) · [启动闭环演示](#4-启动闭环演示) · [运行配对实验](#5-运行配对实验) · [XFCE 图形桌面](docs/xfce-remote-desktop.md)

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

## 1. 环境与安装

| 项目 | 已验证的配置 |
| --- | --- |
| 操作系统 | Windows 11 上的 WSL2，Ubuntu 24.04 |
| Python | 3.10，使用 `uv` 创建项目里的 `.venv` |
| 仿真 | MuJoCo 2.3.7、robosuite 1.4.0、固定版本的 LIBERO |
| 渲染 | OSMesa CPU 离屏渲染，无需显卡、图形桌面或显示器 |
| 视觉接口 | 闭环演示和配对实验需要兼容 Chat Completions 的多模态 HTTPS API 和有效 API Key |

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

首次配置时，在项目根目录创建并编辑 `.env`。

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

可先用两对已知抓取状态的画面检查 API。运行前确认已按第 2 节设置 Python 和渲染环境。成功时，两条输出的 `status` 应分别为 `held` 和 `empty_grasp`。

```bash
python src/capture_vision_samples.py
bash src/run_vision.sh
```

## 4. 启动闭环演示

在 Ubuntu 终端进入项目根目录，运行下方命令。启动脚本会使用项目的 `.venv`，并自动设置离屏渲染环境。演示使用种子 0，主动让第一次抓取偏移 75 mm。

```bash
demo_dir="outputs/demo-$(date +%Y%m%d-%H%M%S)"
bash src/run_vision.sh --closed-loop --seed 0 --force-first-miss --output "$demo_dir"
cat "$demo_dir/trials.csv"
```

正常完成时，终端会依次记录第一次抓空、`REALIGN`、第二次抬起和 `PLACE`。检查 `trials.csv` 的 `success=True`，并在 `seed_00_closed_loop/` 查看 `events.jsonl` 和每个阶段的相机图像。若重跑，请使用新的输出目录。

## 5. 运行配对实验

先用种子 0 和 1 试跑有扰动、无扰动两种场景，共 4 局。确认输出后，可运行完整的 15 个种子 × 2 组，共 30 局。

```bash
bash src/run_vision.sh --closed-loop --paired --only-seeds 0 1 \
  --output "outputs/paired-small-$(date +%Y%m%d-%H%M%S)"

bash src/run_vision.sh --closed-loop --paired \
  --output "outputs/paired-$(date +%Y%m%d-%H%M%S)"
```

每次评测会输出 `trials.csv`、初始状态 `seed_*_initial.npy`、每局事件日志与相机截图。历史结果可在 [results/](results/) 查看。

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
