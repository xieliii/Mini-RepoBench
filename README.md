# Mini-RepoBench

在同一个历史缺陷上分别运行三套 Coding Agent Harness，观察工具反馈如何改变模型的定位、编辑和交卷行为。模型在本机推理，pytest 在独立的文件系统和网络访问边界内运行。题目来自 Pallets 的 Click 和 Jinja，仓库附带历史数据、标准修复、黄金校验记录、逐轮对话与提交补丁。

[三阶段实验报告](EXPERIMENT_REPORT.md) · [题库索引](corpus/manifest.json) · [第一轮归档](results/reference/analysis.md) · [第二轮配对结果](results/round2/analysis.md) · [第三轮逐题对照](results/round3/analysis.md)

## 复现

参考机为 Apple Silicon Mac，已验证的推理解释器为 CPython 3.12，测试解释器为 CPython 3.9。需要 Git、macOS 自带的 `sandbox-exec` 和可用的 Metal 设备。首次冷启动需要能取得固定版本的 Python wheel 和约 4.28 GB 的模型权重。已准备好的环境可以断网重跑。权重另存于 Hugging Face 缓存，两个 Git 历史包随仓库提供。请在本仓库执行以下命令。

```bash
./scripts/reproduce.sh run
```

此命令准备环境、复验全部黄金对照、运行单测，按 A、B、C 的顺序独立作答、评分和分析，随后重放提交补丁、核对轨迹，并运行上游修复和空补丁的裁判对照。新结果默认写入 `results/reproduction/`。中断后重复执行可从已完成的题目继续。输入或 Harness 实现发生变化时需选择新的结果目录。推理环境首次创建时优先使用 `python3.12`，也可通过 `BENCH_PYTHON` 指定解释器。已有依赖缓存时可设置 `BENCH_OFFLINE=1`。

| 目的 | 命令 |
| --- | --- |
| 阅读第一轮归档指标 | [原始统计表](results/reference/analysis.md) · [逐题数据](results/reference/summary.json) |
| 校验归档轨迹和协议，无需模型 | `./scripts/reproduce.sh logs results/reference` |
| 在独立目录重评所有归档提交，无需推理 | `./scripts/reproduce.sh audit results/reference` |
| 在两次红灯、两次绿灯和两次公开对照上复验每题 | `./scripts/reproduce.sh gold` |
| 阅读第一轮空补丁与上游修复裁判校准 | [已归档的 25 对裁判结果](results/reference/controls.json) |
| 运行机制与隔离边界单测 | `./scripts/reproduce.sh test` |
| 按代码/测试范围扫描两个版本锚点的历史 | `python3 -m bench.corpus scan` |
| 按已登记的题面与项目配额重建题库 | `python3 -m bench.corpus mine --offline` |

第一轮 `results/reference/` 用作只读对照。需要重新生成其派生统计或校准记录时，先用 `mktemp -d` 创建新的工作目录并将归档复制进去，再对副本运行 `report` 或 `controls`。`logs` 和 `audit` 可以直接读取原始归档。

## 第二轮配对实验

第二轮沿用同一批 25 道题和外部裁判。每种配置都使用贪心解码，每题最多 24 个动作，累计输入与输出共 96,000 token，单轮输出最多 640 token。8 种配置共对应 200 次独立作答。[冻结协议](results/round2/protocol.json)

| 模型 | 按顺序比较的配置 | 这组比较能回答什么 |
| --- | --- | --- |
| Qwen2.5-7B-Instruct | `general-v1c` → `general-edit-gate` → `general-v2c` | 先在相同步数下比较按行编辑诊断和提前门禁，再比较完整 V2 的检索与反思机制。 |
| Qwen2.5-Coder-14B-Instruct | `coder-v2a` → `coder-map` → `coder-v2b` → `coder-reflect` → `coder-v2c` | 从共用编辑工具出发，逐项加入函数内部 AST 索引、结构化搜索与测试输出、自适应反思、语法和公开冒烟门禁。 |

同为完整 V2-C 时，两条路线的末组可用于比较更换模型后的整体差异。两款模型同时在规模和训练方式上有差别。程序入口为 `bench.harness_v2.run(workspace, issue, group, trace, backend=..., features=...)`。每个配置实际使用的后端、开关和预算可查 [配置表](bench/round2.py)。

在 Apple Silicon macOS 主机上执行以下命令。仓库的 Git 历史需包含第一轮归档提交 `16c475f`，启动时会逐文件比对原始树。默认新复现写入 `results/round2/replications/local/`，重复执行会续跑已冻结的同一配置。单题会保存工具轨迹、源码补丁和裁判结果。

```bash
./scripts/round2.sh run
```

离线复现需预先备齐测试和推理 wheel、CPython 3.9/3.12、Git、Metal，以及两款 4-bit 模型的锁定快照与 tokenizer。两套权重文件合计约 12.59 GB，另需运行内存和依赖空间。保留 `.cache/wheels/`、`.cache/inference-wheels/` 及对应 Hugging Face 缓存中的 snapshots、blobs。缓存就绪后，正式命令前加 `BENCH_OFFLINE=1` 即可使用本地资源。[模型文件与校验值](bench/models_v2.json)

| 复核归档 | 命令 |
| --- | --- |
| 从原始记录重算八组配对指标，写出 `summary.json` 与 `analysis.md` | `./scripts/round2.sh report results/round2` |
| 重放模型工具调用、逐轮复算输入 token、用同一裁判重新评分 | `BENCH_OFFLINE=1 ./scripts/round2.sh audit results/round2` |
| 用空补丁与上游修复对照校准裁判，写出 `controls.json` | `BENCH_OFFLINE=1 ./scripts/round2.sh controls results/round2` |

## 第三轮 · 先复现题面，再修改源码

第三轮沿用第二轮的 25 个父版本、Qwen2.5-Coder-14B-Instruct-4bit、贪心解码和 V2-C 的全部基础工具。每题仍限 24 步、累计 96,000 token、单次输出 640 token。逐题对照取自只读归档 `results/round2/coder-v2c/`。需要包含第二轮归档提交 `1324ba5` 的 Git 历史、上文的 Apple Silicon 推理环境和锁定的 14B 模型。

```bash
./scripts/round3.sh run
```

默认新实验写入 `results/round3/replications/local/`，缓存齐备时可设置 `BENCH_OFFLINE=1`。按题面生成的测试在父版本上稳定失败后即锁定，允许模型编辑源码。公开门禁同时检查候选源码和同一份自写测试。外部裁判仍只接收源码补丁，独立运行公开冒烟与隐藏回归。每题归档实际写出的测试草稿、轨迹、补丁和裁判结果，空的 `authored_regression.py` 表示没有非空测试文本。中途耗尽预算也会评分。

| 复核正式归档 | 命令 |
| --- | --- |
| 重放全部动作和自写测试，逐轮重算输入 token，复判提交 | `BENCH_OFFLINE=1 ./scripts/round3.sh audit results/round3` |
| 以空补丁、上游修复校准同一个外部裁判 | `BENCH_OFFLINE=1 ./scripts/round3.sh controls results/round3` |
| 从证据重算 25 对结果 | `./scripts/round3.sh report results/round3` |

## 读一条实验记录

1. 在 `corpus/manifest.json` 中找到题号、父提交、上游修复、公开题面和裁判节点。每题的 `gold.json` 保存独立进程的命令结果和 pytest 摘要。
2. 打开 `results/reference/{A,B,C}/题号/trajectory.jsonl`。首条记录给出模型的完整初始消息。随后每条记录包含模型原文、解析出的命令、模型看到的观察、实际 token 数和耗时。把原文和观察依次追加即可重建下一轮输入。
3. `submission.patch` 是预算结束或交卷时的实际源码变化，空文件表示源码与父版本一致。`result.json` 分别给出公开冒烟和隐藏回归的日志。两者都过才计为 Resolved。
4. `results/reference/analysis.md` 和同目录下的 `summary.json` 记录归因、成本和同题配对变化。报告中的轨迹步骤可以回到上述原始文件逐条核对。

## 实现

| 模块 | 职责 |
| --- | --- |
| `bench/corpus.py` | 在发布锚点可达的历史中筛选紧凑变更，按路径拆分补丁，定位改动的 pytest 节点并验证红绿对照 |
| `bench/sandbox.py` | 导出目录的受限工具、隔离 pytest 及交卷后的双目录外部评分 |
| `bench/model.py` | 固定 revision 的本地 MLX 推理、真实 chat template 计数及贪心解码 |
| `bench/harness.py` | A 基础工具、B 的 AST 索引与上下文截断、C 的循环检测和交卷门禁 |
| `bench/experiment.py` | 固化协议，分题落盘与恢复，向模型仅传递公开题面和工具观察 |
| `bench/analysis.py`、`bench/audit.py` | 从原始轨迹统计失败和配对变化；独立核算预算及重评源码提交 |

测试程序只能读取当前快照、运行时和系统所需文件，临时目录可写。模型的权重进程只接收文本。答题阶段的快照不含 `.git`、后续提交或黄金测试补丁。裁判在答题循环退出后从原始父版本分别构建公开与隐藏测试目录，只移交允许范围内的源码。模型自写测试可以在答题时运行，不能进入裁判。历史包、权重缓存和结果集位于答题目录外。

### 接入其他模型

`bench.harness.run(workspace, issue, group, trace, backend=...)` 接受提供 `count(messages)` 和 `decide(messages, max_tokens)` 的后端。前者使用目标模型的 chat template 计算输入长度，后者返回 `text`、`input_tokens`、`output_tokens`。Workspace 提供快照内工具，`run` 只接收公开题面。更换模型时应在新的结果目录登记模型标识、权重版本和预算，保持每个配对实验内部设置相同。

本机另已缓存约 111 MiB 推理 wheel 和约 500 KiB 测试 wheel，并在空的 CPython 3.12 虚拟环境中通过这些 wheel 离线安装、校验本地权重和完成一次推理。带到同架构同版本平台时，保留 `.cache/inference-wheels/`、`.cache/wheels/` 和 Hugging Face 对应的完整模型缓存（包括 snapshots 与 blobs）即可重新安装依赖。

## 来源

Click 和 Jinja 的许可证随题库保留。权重按固定 revision 获取，模型文件的 SHA-256 在运行前校验。参考结果的模型、硬件、Python 与依赖版本以及关键源码哈希列在协议中。[Click](https://github.com/pallets/click) · [Jinja](https://github.com/pallets/jinja) · [模型卡](https://huggingface.co/mlx-community/Qwen2.5-7B-Instruct-4bit) · [MLX LM](https://github.com/ml-explore/mlx-lm)
