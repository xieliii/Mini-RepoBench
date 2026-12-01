# 题库构建与黄金校验

## 数据来源与使用条件

| 项目 | 已发布标签 | 对应源码提交 | Git bundle 字节数 | 配额 |
| --- | --- | --- | ---: | ---: |
| Pallets Click | 8.1.8 | 934813e4d421071a1b3db3973c02fe2721359a6e | 3,356,782 | 13 |
| Pallets Jinja | 3.1.4 | dd4a8b5466d8790540c181590b14db4d4d889d57 | 6,503,196 | 12 |

两个上游都使用 BSD 三条款许可证。原文保存在 `corpus/licenses/`。题库随仓库分发两个固定发布标签的 Git 历史，压缩包和校验和保存在 `corpus/upstream/`。归属和历史作者信息随 Git 对象保留。首次安装 pytest 依赖需要适合本机 Python 和平台的 wheel。有本机 `.cache/wheels/` 后可以离线重建测试环境。该工作站使用 Python 3.9.6。模型推理环境单独安装。[Click 发布标签](https://github.com/pallets/click/tree/8.1.8) · [Jinja 发布标签](https://github.com/pallets/jinja/tree/3.1.4)

在可访问上游的机器上，下列命令可以重新生成携带同一发布历史的包。不同 Git 打包配置和版本生成的 pack 压缩字节可能不同。随仓库发布的包按 `sha256.json` 检查字节完整性，恢复后还会查验源码提交。

```sh
git clone --bare https://github.com/pallets/click.git click.git
git --git-dir=click.git bundle create click.bundle refs/tags/8.1.8
git clone --bare https://github.com/pallets/jinja.git jinja.git
git --git-dir=jinja.git bundle create jinja.bundle refs/tags/3.1.4
```

## 从历史走到 25 题

1. 从固定发版提交向后遍历祖先，排除合并提交，读取每个提交的 `numstat`。保留共改动 2–4 个文件、同时修改包源码与 pytest 测试、源码增删之和不超过 50 行的历史变更。再根据路径和主题排除安全相关议题。两库分别留下 105 和 41 个结构候选。
2. 在候选中人工审阅普通功能缺陷，写面向使用者的英文现象描述。`corpus/briefs.json` 记录按顺序处理的 19 个 Click 和 20 个 Jinja 候选。人工步骤负责语义判断和出题，脚本负责遍历、抽取补丁、选择测试与准入。该样本偏向有简洁回归测试、小修复和可描述现象的提交。
3. 对修复提交的直接父提交导出干净副本。根据零上下文测试 diff 的新增侧区间与修复后测试文件的语法树，确定变更涉及的整条测试函数，保留其全部参数化实例。源码补丁和测试补丁分别保存。文档等其他变更只在来源清单中登记。
4. 每题在六份新的父版本导出目录中，按顺序运行父版本公开冒烟、两次父版本加测试补丁、两次父版本加测试及真实源码补丁、真实修复后的公开冒烟。隐藏测试的两次红灯必须均为 pytest 退出码 1、只出现目标节点的真实测试失败且失败实例集合相同。两次绿灯须实际通过测试。收集错误、超时和跳过会使候选落选。每组达到预设配额后结束录取，顺序与 Agent 得分无关。
5. `corpus/manifest.json` 保存来源提交、直接父提交、源码及测试文件列表、补丁摘要、公开和隐藏节点、题目描述。每题的 `gold.json` 保存六次 pytest 的退出码、摘要、耗时与输出。`corpus/rejections.json` 保存配额截断前未通过的候选及原因。

Click 冒烟覆盖最基本的命令和组、参数转换与必需性、文件参数及命令行拆词，涉及 3 个测试模块。Jinja 冒烟覆盖过滤器、继承、词法流和语法解析，涉及 3 个测试模块。同库所有题使用同一组公开节点，避免根据隐藏测试位置选择公开提示。引入新特性所需年代不兼容的依赖、完整上游套件以及跨操作系统行为，不在本次通过率的测量范围内。

## 复现与检查

从仓库根目录运行以下命令。重挖会将新证据写入 `.cache/remine/` 并比较入库清单；复核会写入 `.cache/verification.json`。原始研究记录保留在 `corpus/`。

```sh
python3 -m bench.corpus prepare
python3 -m bench.corpus scan --offline > .cache/candidates.jsonl
python3 -m bench.corpus mine --offline
python3 -m bench.corpus verify --offline
```

复核会从 Git 再次生成真实补丁与节点清单并比较字节和父提交，再按相同沙盒规则跑六次。所有 bundle、补丁、日志和来源提交均位于可信协调器一侧。作答工具只能接触为本题导出的父版本常规文件。裁判在交卷后的副本中注入隐藏测试。
