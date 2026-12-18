# Round 3 配对结果

同一 14B Coder、25 个父版本，24 步、96,000 累计 token、640 单轮输出。V2-C 使用第二轮已归档答卷。所有题都进入分母。

| 配置 | 解决 | 公开通过 | 隐藏通过 | 非空补丁 | 非空且公开通过 | 其中隐藏未过 | 主动交卷 / 步满 / token 满 | 平均步数 | 平均输入 / 输出 token | 平均作答秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| coder-v2c | 0/25 | 19 | 0 | 19 | 13 | 13 | 13 / 7 / 5 | 13.96 | 41,305 / 692 | 64.66 |
| coder-v3c | 0/25 | 23 | 0 | 10 | 8 | 8 | 0 / 7 / 18 | 20.36 | 86,607 / 879 | 130.09 |

## 自写测试与外部行为

V2-C 有 1 题写出自测，1 题的最终源码有已记录的自测通过。V2-C 当时未测父版双红，因此其稳定红转绿率缺少可比记录。

V3-C 共 19 题写出测试，13 题在干净父版稳定失败并锁定，12 题发生过源码编辑，0 题的同一测试在最终源码独立重跑两次通过。同时出现自测稳定红转绿与隐藏评测未过的有 0 题。0/13 份锁定测试在历史修复后也稳定通过。上游兼容性只在交卷后测量。

基线 13 份非空、公开通过但隐藏未过的补丁，在 V3-C 中的去向如下。将该组按原题号追踪可以区分修复题面和失去原有补丁。

| V3-C 去向 | 数量 | 题号 |
| --- | ---: | --- |
| 已解决 | 0 | — |
| 公开绿、隐藏未过 | 5 | click-06, click-09, click-10, click-12, jinja-02 |
| 空补丁 | 7 | click-03, click-07, click-13, jinja-04, jinja-05, jinja-07, jinja-10 |
| 非空且公开未过 | 1 | click-11 |

对同一批基线语义漏修题，交卷后另将锁定的 V3 自测放到各自 V2-C 提交上，两次独立执行。仅重复出现可识别的行为失败归入第一行，收集失败等归入不确定。

| 在 V2-C 源码上的观测 | 数量 | 题号 |
| --- | ---: | --- |
| 稳定行为失败 | 7 | click-06, click-09, click-10, click-11, click-12, jinja-02, jinja-04 |
| 稳定通过 | 0 | — |
| 结果不确定 | 0 | — |
| 没有锁定测试 | 6 | click-03, click-07, click-13, jinja-05, jinja-07, jinja-10 |

其中 0 道题同时满足 V2-C 补丁稳定失败且历史上游修复稳定通过（无）。这衡量测试在两个具体实现之间的区分能力。

## 同题变化

| 指标 | 新获题号 | 丢失题号 | 净差（百分点） |
| --- | --- | --- | ---: |
| 解决 | — | — | +0 |
| 隐藏通过 | — | — | +0 |
| 公开通过 | click-02, click-04, click-08, jinja-01, jinja-11 | click-11 | +16 |
| 非空补丁 | click-01, jinja-12 | click-02, click-03, click-07, click-08, click-13, jinja-01, jinja-04, jinja-05, jinja-07, jinja-10, jinja-11 | -36 |
| 非空且公开通过 | click-01, click-04, jinja-12 | click-03, click-07, click-11, click-13, jinja-04, jinja-05, jinja-07, jinja-10 | -20 |
| 非空且仅公开通过 | click-01, click-04, jinja-12 | click-03, click-07, click-11, click-13, jinja-04, jinja-05, jinja-07, jinja-10 | -20 |
| 写出自测 | click-01, click-04, click-05, click-06, click-07, click-09, click-10, click-11, click-12, jinja-01, jinja-02, jinja-04, jinja-05, jinja-06, jinja-07, jinja-08, jinja-09, jinja-12 | — | +72 |

## 逐题对照

题级解决要求实际提交的源码同时通过独立公开与隐藏套件。作答期间的自写测试单列。

| 题 | V2-C 裁判 | V3-C 裁判 | V3-C 自测阶段 | 第一次写测 / 锁红 / 源码编辑 / 自测绿步号 | 两轮步数 | V3-C 证据 |
| --- | --- | --- | --- | --- | ---: | --- |
| click-01 | [空补丁](../round2/coder-v2c/click-01/result.json) | [公开绿、隐藏未过](coder-v3c/click-01/result.json) | 稳定红 | 1 / 1 / 3 / — | 22 / 17 | [轨迹](coder-v3c/click-01/trajectory.jsonl) · [测试](coder-v3c/click-01/authored_regression.py) |
| click-02 | [非空且公开未过](../round2/coder-v2c/click-02/result.json) | [空补丁](coder-v3c/click-02/result.json) | 未写出 | — / — / — / — | 24 / 23 | [轨迹](coder-v3c/click-02/trajectory.jsonl) · [测试](coder-v3c/click-02/authored_regression.py) |
| click-03 | [公开绿、隐藏未过](../round2/coder-v2c/click-03/result.json) | [空补丁](coder-v3c/click-03/result.json) | 未写出 | — / — / — / — | 3 / 24 | [轨迹](coder-v3c/click-03/trajectory.jsonl) · [测试](coder-v3c/click-03/authored_regression.py) |
| click-04 | [非空且公开未过](../round2/coder-v2c/click-04/result.json) | [公开绿、隐藏未过](coder-v3c/click-04/result.json) | 稳定红 | 5 / 5 / 7 / — | 24 / 22 | [轨迹](coder-v3c/click-04/trajectory.jsonl) · [测试](coder-v3c/click-04/authored_regression.py) |
| click-05 | [空补丁](../round2/coder-v2c/click-05/result.json) | [空补丁](coder-v3c/click-05/result.json) | 稳定红 | 24 / 24 / — / — | 24 / 24 | [轨迹](coder-v3c/click-05/trajectory.jsonl) · [测试](coder-v3c/click-05/authored_regression.py) |
| click-06 | [公开绿、隐藏未过](../round2/coder-v2c/click-06/result.json) | [公开绿、隐藏未过](coder-v3c/click-06/result.json) | 稳定红 | 3 / 3 / 5 / — | 3 / 24 | [轨迹](coder-v3c/click-06/trajectory.jsonl) · [测试](coder-v3c/click-06/authored_regression.py) |
| click-07 | [公开绿、隐藏未过](../round2/coder-v2c/click-07/result.json) | [空补丁](coder-v3c/click-07/result.json) | 已写未锁红 | 2 / — / — / — | 6 / 21 | [轨迹](coder-v3c/click-07/trajectory.jsonl) · [测试](coder-v3c/click-07/authored_regression.py) |
| click-08 | [非空且公开未过](../round2/coder-v2c/click-08/result.json) | [空补丁](coder-v3c/click-08/result.json) | 未写出 | — / — / — / — | 20 / 24 | [轨迹](coder-v3c/click-08/trajectory.jsonl) · [测试](coder-v3c/click-08/authored_regression.py) |
| click-09 | [公开绿、隐藏未过](../round2/coder-v2c/click-09/result.json) | [公开绿、隐藏未过](coder-v3c/click-09/result.json) | 稳定红 | 3 / 3 / 5 / — | 4 / 20 | [轨迹](coder-v3c/click-09/trajectory.jsonl) · [测试](coder-v3c/click-09/authored_regression.py) |
| click-10 | [公开绿、隐藏未过](../round2/coder-v2c/click-10/result.json) | [公开绿、隐藏未过](coder-v3c/click-10/result.json) | 稳定红 | 4 / 4 / 6 / — | 4 / 18 | [轨迹](coder-v3c/click-10/trajectory.jsonl) · [测试](coder-v3c/click-10/authored_regression.py) |
| click-11 | [公开绿、隐藏未过](../round2/coder-v2c/click-11/result.json) | [非空且公开未过](coder-v3c/click-11/result.json) | 稳定红 | 4 / 4 / 6 / — | 8 / 14 | [轨迹](coder-v3c/click-11/trajectory.jsonl) · [测试](coder-v3c/click-11/authored_regression.py) |
| click-12 | [公开绿、隐藏未过](../round2/coder-v2c/click-12/result.json) | [公开绿、隐藏未过](coder-v3c/click-12/result.json) | 稳定红 | 5 / 5 / 8 / — | 7 / 16 | [轨迹](coder-v3c/click-12/trajectory.jsonl) · [测试](coder-v3c/click-12/authored_regression.py) |
| click-13 | [公开绿、隐藏未过](../round2/coder-v2c/click-13/result.json) | [空补丁](coder-v3c/click-13/result.json) | 未写出 | — / — / — / — | 4 / 15 | [轨迹](coder-v3c/click-13/trajectory.jsonl) · [测试](coder-v3c/click-13/authored_regression.py) |
| jinja-01 | [非空且公开未过](../round2/coder-v2c/jinja-01/result.json) | [空补丁](coder-v3c/jinja-01/result.json) | 已写未锁红 | 2 / — / — / — | 24 / 24 | [轨迹](coder-v3c/jinja-01/trajectory.jsonl) · [测试](coder-v3c/jinja-01/authored_regression.py) |
| jinja-02 | [公开绿、隐藏未过](../round2/coder-v2c/jinja-02/result.json) | [公开绿、隐藏未过](coder-v3c/jinja-02/result.json) | 稳定红 | 2 / 2 / 4 / — | 6 / 19 | [轨迹](coder-v3c/jinja-02/trajectory.jsonl) · [测试](coder-v3c/jinja-02/authored_regression.py) |
| jinja-03 | [空补丁](../round2/coder-v2c/jinja-03/result.json) | [空补丁](coder-v3c/jinja-03/result.json) | 未写出 | — / — / — / — | 24 / 24 | [轨迹](coder-v3c/jinja-03/trajectory.jsonl) · [测试](coder-v3c/jinja-03/authored_regression.py) |
| jinja-04 | [公开绿、隐藏未过](../round2/coder-v2c/jinja-04/result.json) | [空补丁](coder-v3c/jinja-04/result.json) | 稳定红 | 5 / 5 / 7 / — | 4 / 21 | [轨迹](coder-v3c/jinja-04/trajectory.jsonl) · [测试](coder-v3c/jinja-04/authored_regression.py) |
| jinja-05 | [公开绿、隐藏未过](../round2/coder-v2c/jinja-05/result.json) | [空补丁](coder-v3c/jinja-05/result.json) | 已写未锁红 | 5 / — / — / — | 7 / 20 | [轨迹](coder-v3c/jinja-05/trajectory.jsonl) · [测试](coder-v3c/jinja-05/authored_regression.py) |
| jinja-06 | [空补丁](../round2/coder-v2c/jinja-06/result.json) | [空补丁](coder-v3c/jinja-06/result.json) | 稳定红 | 4 / 7 / 9 / — | 23 / 23 | [轨迹](coder-v3c/jinja-06/trajectory.jsonl) · [测试](coder-v3c/jinja-06/authored_regression.py) |
| jinja-07 | [公开绿、隐藏未过](../round2/coder-v2c/jinja-07/result.json) | [空补丁](coder-v3c/jinja-07/result.json) | 已写未锁红 | 5 / — / — / — | 15 / 24 | [轨迹](coder-v3c/jinja-07/trajectory.jsonl) · [测试](coder-v3c/jinja-07/authored_regression.py) |
| jinja-08 | [非空且公开未过](../round2/coder-v2c/jinja-08/result.json) | [非空且公开未过](coder-v3c/jinja-08/result.json) | 稳定红 | 2 / 2 / 4 / — | 24 / 19 | [轨迹](coder-v3c/jinja-08/trajectory.jsonl) · [测试](coder-v3c/jinja-08/authored_regression.py) |
| jinja-09 | [空补丁](../round2/coder-v2c/jinja-09/result.json) | [空补丁](coder-v3c/jinja-09/result.json) | 已写未锁红 | 3 / — / — / — | 24 / 20 | [轨迹](coder-v3c/jinja-09/trajectory.jsonl) · [测试](coder-v3c/jinja-09/authored_regression.py) |
| jinja-10 | [公开绿、隐藏未过](../round2/coder-v2c/jinja-10/result.json) | [空补丁](coder-v3c/jinja-10/result.json) | 已写未锁红 | 4 / — / — / — | 6 / 19 | [轨迹](coder-v3c/jinja-10/trajectory.jsonl) · [测试](coder-v3c/jinja-10/authored_regression.py) |
| jinja-11 | [非空且公开未过](../round2/coder-v2c/jinja-11/result.json) | [空补丁](coder-v3c/jinja-11/result.json) | 未写出 | — / — / — / — | 23 / 16 | [轨迹](coder-v3c/jinja-11/trajectory.jsonl) · [测试](coder-v3c/jinja-11/authored_regression.py) |
| jinja-12 | [空补丁](../round2/coder-v2c/jinja-12/result.json) | [公开绿、隐藏未过](coder-v3c/jinja-12/result.json) | 稳定红 | 5 / 5 / 7 / — | 16 / 18 | [轨迹](coder-v3c/jinja-12/trajectory.jsonl) · [测试](coder-v3c/jinja-12/authored_regression.py) |
