# 本地视觉模型部署与抓放闭环

项目使用 **Qwen3-VL-2B-Instruct**，Ollama 标签为 `qwen3-vl:2b-instruct`。实测环境为 Windows 11 上的 WSL2 Ubuntu 24.04、Ollama 0.40.21 和 6 GB 显存的 RTX 3060 Laptop GPU。模型包约 1.9 GB，推理时 `ollama ps` 显示模型全部加载到 GPU。[Ollama 模型页](https://ollama.com/library/qwen3-vl:2b-instruct)

## 安装与配置

在项目所在的 Ubuntu 终端执行以下命令。安装后，Ollama 通过 systemd 运行，模型接口使用本机回环地址。[Ollama Linux 安装文档](https://docs.ollama.com/linux)

```bash
sudo apt update
sudo apt install -y curl zstd
curl -fsSL https://ollama.com/install.sh | sh
sudo systemctl enable --now ollama
ollama pull qwen3-vl:2b-instruct
curl -fsS http://127.0.0.1:11434/v1/models
```

看到列表中的 `qwen3-vl:2b-instruct` 后，将项目根目录 `.env` 中的视觉模型配置改为以下内容。本机接口无需 API Key。实测的 Ollama 服务将模型存放在 `/usr/share/ollama/.ollama/models/`，权重和视觉编码器位于 `blobs/`。云端 HTTPS 配置见[项目 README](../README.md#云端-https)。

```dotenv
VLM_CHAT_URL=http://127.0.0.1:11434/v1/chat/completions
VLM_MODEL=qwen3-vl:2b-instruct
```

## 视觉复核与仿真反馈

模型根据整句指令和初始双相机画面生成 `IDENTIFY → GRASP_LIFT → PLACE` 计划。程序校验动作、目标和顺序。抓取后，模型比较同角度的抓取前后侧视图，并结合腕部图判断夹持状态。

1. **抓空恢复。** 视觉结论不确定或与目标碗接触检查冲突时，换虚拟机位复核一次。复核后仍不确定或冲突，由目标碗的仿真接触状态选择下一步。确认未夹住目标碗时进入重新对准。重抓前检查夹爪是否仍夹着场景中的任一只黑碗，并执行对准复核。
2. **重抓上限。** 闭环每局最多恢复两次，即最多三次抓取，同时受 18 个逻辑步骤和 3000 个仿真步限制。故障注入中，连续抓空两次后第三次抓取成功，连续抓空三次时程序在两次恢复后停止。
3. **放置验收。** 放置原语完成松爪和退让后，检查 LIBERO 目标谓词连续 20 个仿真步成立。成功完成这项检查且夹爪已经释放目标碗时，程序可依据仿真结果结束该局。模型误判或接口异常触发的决策修正会写入 `events.jsonl` 的 `decision_override` 事件。

## 复现实验

先按 [README 的环境步骤](../README.md#1-环境与安装)配置项目依赖，再运行两种首抓条件各一个种子的配对试验。

```bash
out="outputs/local-qwen3-vl-$(date +%Y%m%d-%H%M%S)"
bash src/run_vision.sh --closed-loop --paired --only-seeds 0 1 --output "$out"
cat "$out/trials.csv"
```

完整评测覆盖种子 0–14，每个种子保存初始仿真状态。对照组与闭环组共享同一份初始状态和任务计划，对照组执行计划，闭环组额外启用逐步复核和恢复。种子 0、3、6、9、12 的首抓沿世界坐标 Y 轴偏移 75 mm。[完整评测命令](../README.md#5-运行配对实验)

在实测的 WSL 环境中出现过 Ollama 内存不足。可使用 `--only-seeds` 分批运行，每批开始前用 `ollama stop qwen3-vl:2b-instruct` 释放上一批加载的模型。每批使用新的输出目录。

| 场景 | 修复前本地闭环复跑 | 修复后本地闭环 | 修复后同轮对照组 |
| --- | ---: | ---: | ---: |
| 无扰动 | 8/10 | 10/10 | 10/10 |
| 首抓偏移 75 mm | 0/5 | 4/5 | 0/5 |
| 总成功率 | 53.3%（8/15） | 93.3%（14/15） | 66.7%（10/15） |

实际执行的 4 个扰动场景均在第一次重抓后成功。种子 3 的共享规划未通过校验，两组均未执行该局。种子 8 在模型误报放偏时由稳定放置判据确认成功。修复前未通过规划校验的种子 7 在本轮生成了有效计划，两组均完成任务。结果衡量的是本地视觉模型与仿真反馈共同工作的闭环策略。
