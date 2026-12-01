# Round 2 配对统计

| 组 | 解决 | 编辑成功 / 尝试 | 编辑成功率 | 非空 / 有效补丁 | 公开通过 | 有门禁的题 | 平均轮数 | 平均 token | 平均作答秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| round1-c | 0/25 | 32/114 | 28.1% | 14 / 8 | 19 | 6 | 13.72 | 24,573 | 19.46 |
| general-v1c | 0/25 | 45/220 | 20.5% | 13 / 8 | 20 | 12 | 23.08 | 56,754 | 49.43 |
| general-edit-gate | 0/25 | 43/114 | 37.7% | 18 / 14 | 21 | 25 | 16.60 | 42,991 | 34.11 |
| general-v2c | 0/25 | 83/115 | 72.2% | 21 / 15 | 19 | 25 | 13.16 | 46,687 | 37.58 |
| coder-v2a | 1/25 | 33/93 | 35.5% | 17 / 12 | 20 | 0 | 19.04 | 51,726 | 80.63 |
| coder-map | 0/25 | 63/130 | 48.5% | 20 / 10 | 15 | 0 | 20.24 | 72,993 | 116.31 |
| coder-v2b | 0/25 | 63/130 | 48.5% | 20 / 10 | 15 | 0 | 20.24 | 72,993 | 113.83 |
| coder-reflect | 0/25 | 77/120 | 64.2% | 20 / 10 | 15 | 0 | 20.56 | 78,201 | 113.74 |
| coder-v2c | 0/25 | 28/111 | 25.2% | 19 / 13 | 19 | 24 | 13.96 | 41,998 | 64.66 |

每对实验使用同样的 25 道题。以下为右侧配置相对左侧配置的变化，pp 表示百分点。

| 条件增量 | 两组 | 解决率 Δ pp | 新解决 / 丢失 | 有效补丁率 Δ pp | 编辑成功率 Δ pp | 平均 token Δ | 同动作序列 / 同补丁题数 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| V1 预算变化 | round1-c → general-v1c | +0 | 0 / 0 | +0 | -7.6 | +32,181 | 0 / 11 |
| 仅升级编辑与门禁 | general-v1c → general-edit-gate | +0 | 0 / 0 | +24 | +17.3 | -13,764 | 0 / 4 |
| 再升级定位、搜索和反思 | general-edit-gate → general-v2c | +0 | 0 / 0 | +4 | +34.5 | +3,696 | 0 / 0 |
| 同模型同预算的 V2 总效应 | general-v1c → general-v2c | +0 | 0 / 0 | +28 | +51.7 | -10,068 | 0 / 1 |
| 同一 V2-C 更换模型 | general-v2c → coder-v2c | +0 | 0 / 0 | -8 | -46.9 | -4,689 | 0 / 1 |
| 加入行级 AST 索引 | coder-v2a → coder-map | -4 | 0 / 1 | -8 | +13.0 | +21,267 | 0 / 3 |
| 加入搜索排序与上下文降噪 | coder-map → coder-v2b | +0 | 0 / 0 | +0 | +0.0 | +0 | 25 / 25 |
| 加入重复错误反思 | coder-v2b → coder-reflect | +0 | 0 / 0 | +0 | +15.7 | +5,208 | 16 / 23 |
| 加入自动反馈与单次交卷门禁 | coder-reflect → coder-v2c | +0 | 0 / 0 | +12 | -38.9 | -36,203 | 0 / 3 |

每题只取一个主标签。表内为题数，每列 25 题，每道题对应总样本的 4%。

| 观测结果 | round1-c | general-v1c | general-edit-gate | general-v2c | coder-v2a | coder-map | coder-v2b | coder-reflect | coder-v2c |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 公开冒烟和隐藏回归均通过 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 |
| 提交后 pytest 在导入或收集阶段报错 | 4 | 5 | 1 | 5 | 2 | 11 | 11 | 11 | 5 |
| 父版本已通过的公开冒烟在提交后失败 | 2 | 0 | 3 | 1 | 3 | 0 | 0 | 0 | 1 |
| 最终补丁通过自写测试，隐藏用例仍失败 | 0 | 0 | 0 | 0 | 5 | 1 | 1 | 1 | 1 |
| 提交有源码补丁，公开冒烟通过，隐藏用例仍失败 | 8 | 8 | 14 | 15 | 6 | 8 | 8 | 8 | 12 |
| 轨迹中出现过源码变更，交卷时源码差异为空 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| 源码替换片段无法唯一匹配，最终未留下补丁 | 6 | 8 | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| 最后两次实质操作均被工具拒绝，最终无补丁 | 1 | 0 | 2 | 3 | 2 | 2 | 2 | 2 | 0 |
| 未直接读取到包源码，最终无补丁 | 2 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 直接查阅至少三个源码文件，最终无补丁 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 |
| 已直接读取包源码，最终无补丁 | 2 | 0 | 0 | 0 | 6 | 3 | 3 | 3 | 3 |

### 同一道题的交卷去向

点击单元格查看该次裁判及实际停止原因。解＝已解决，可＝仅公开通过的非空补丁，坏＝公开未通过的非空补丁，空＝没有提交源码差异。

| 题号 | general-v1c | general-edit-gate | general-v2c | coder-v2a | coder-map | coder-v2b | coder-reflect | coder-v2c |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| click-01 | [可](general-v1c/click-01/result.json) | [可](general-edit-gate/click-01/result.json) | [可](general-v2c/click-01/result.json) | [可](coder-v2a/click-01/result.json) | [坏](coder-map/click-01/result.json) | [坏](coder-v2b/click-01/result.json) | [坏](coder-reflect/click-01/result.json) | [空](coder-v2c/click-01/result.json) |
| click-02 | [空](general-v1c/click-02/result.json) | [可](general-edit-gate/click-02/result.json) | [坏](general-v2c/click-02/result.json) | [空](coder-v2a/click-02/result.json) | [可](coder-map/click-02/result.json) | [可](coder-v2b/click-02/result.json) | [可](coder-reflect/click-02/result.json) | [坏](coder-v2c/click-02/result.json) |
| click-03 | [空](general-v1c/click-03/result.json) | [可](general-edit-gate/click-03/result.json) | [坏](general-v2c/click-03/result.json) | [可](coder-v2a/click-03/result.json) | [可](coder-map/click-03/result.json) | [可](coder-v2b/click-03/result.json) | [可](coder-reflect/click-03/result.json) | [可](coder-v2c/click-03/result.json) |
| click-04 | [空](general-v1c/click-04/result.json) | [可](general-edit-gate/click-04/result.json) | [可](general-v2c/click-04/result.json) | [坏](coder-v2a/click-04/result.json) | [可](coder-map/click-04/result.json) | [可](coder-v2b/click-04/result.json) | [可](coder-reflect/click-04/result.json) | [坏](coder-v2c/click-04/result.json) |
| click-05 | [空](general-v1c/click-05/result.json) | [空](general-edit-gate/click-05/result.json) | [坏](general-v2c/click-05/result.json) | [可](coder-v2a/click-05/result.json) | [可](coder-map/click-05/result.json) | [可](coder-v2b/click-05/result.json) | [可](coder-reflect/click-05/result.json) | [空](coder-v2c/click-05/result.json) |
| click-06 | [空](general-v1c/click-06/result.json) | [可](general-edit-gate/click-06/result.json) | [可](general-v2c/click-06/result.json) | [解](coder-v2a/click-06/result.json) | [坏](coder-map/click-06/result.json) | [坏](coder-v2b/click-06/result.json) | [坏](coder-reflect/click-06/result.json) | [可](coder-v2c/click-06/result.json) |
| click-07 | [可](general-v1c/click-07/result.json) | [坏](general-edit-gate/click-07/result.json) | [空](general-v2c/click-07/result.json) | [可](coder-v2a/click-07/result.json) | [坏](coder-map/click-07/result.json) | [坏](coder-v2b/click-07/result.json) | [坏](coder-reflect/click-07/result.json) | [可](coder-v2c/click-07/result.json) |
| click-08 | [坏](general-v1c/click-08/result.json) | [可](general-edit-gate/click-08/result.json) | [可](general-v2c/click-08/result.json) | [可](coder-v2a/click-08/result.json) | [可](coder-map/click-08/result.json) | [可](coder-v2b/click-08/result.json) | [可](coder-reflect/click-08/result.json) | [坏](coder-v2c/click-08/result.json) |
| click-09 | [坏](general-v1c/click-09/result.json) | [空](general-edit-gate/click-09/result.json) | [坏](general-v2c/click-09/result.json) | [可](coder-v2a/click-09/result.json) | [可](coder-map/click-09/result.json) | [可](coder-v2b/click-09/result.json) | [可](coder-reflect/click-09/result.json) | [可](coder-v2c/click-09/result.json) |
| click-10 | [空](general-v1c/click-10/result.json) | [空](general-edit-gate/click-10/result.json) | [坏](general-v2c/click-10/result.json) | [坏](coder-v2a/click-10/result.json) | [可](coder-map/click-10/result.json) | [可](coder-v2b/click-10/result.json) | [可](coder-reflect/click-10/result.json) | [可](coder-v2c/click-10/result.json) |
| click-11 | [空](general-v1c/click-11/result.json) | [空](general-edit-gate/click-11/result.json) | [可](general-v2c/click-11/result.json) | [可](coder-v2a/click-11/result.json) | [可](coder-map/click-11/result.json) | [可](coder-v2b/click-11/result.json) | [可](coder-reflect/click-11/result.json) | [可](coder-v2c/click-11/result.json) |
| click-12 | [坏](general-v1c/click-12/result.json) | [空](general-edit-gate/click-12/result.json) | [可](general-v2c/click-12/result.json) | [可](coder-v2a/click-12/result.json) | [可](coder-map/click-12/result.json) | [可](coder-v2b/click-12/result.json) | [可](coder-reflect/click-12/result.json) | [可](coder-v2c/click-12/result.json) |
| click-13 | [可](general-v1c/click-13/result.json) | [可](general-edit-gate/click-13/result.json) | [可](general-v2c/click-13/result.json) | [空](coder-v2a/click-13/result.json) | [空](coder-map/click-13/result.json) | [空](coder-v2b/click-13/result.json) | [空](coder-reflect/click-13/result.json) | [可](coder-v2c/click-13/result.json) |
| jinja-01 | [空](general-v1c/jinja-01/result.json) | [空](general-edit-gate/jinja-01/result.json) | [可](general-v2c/jinja-01/result.json) | [坏](coder-v2a/jinja-01/result.json) | [可](coder-map/jinja-01/result.json) | [可](coder-v2b/jinja-01/result.json) | [可](coder-reflect/jinja-01/result.json) | [坏](coder-v2c/jinja-01/result.json) |
| jinja-02 | [空](general-v1c/jinja-02/result.json) | [可](general-edit-gate/jinja-02/result.json) | [可](general-v2c/jinja-02/result.json) | [可](coder-v2a/jinja-02/result.json) | [坏](coder-map/jinja-02/result.json) | [坏](coder-v2b/jinja-02/result.json) | [坏](coder-reflect/jinja-02/result.json) | [可](coder-v2c/jinja-02/result.json) |
| jinja-03 | [坏](general-v1c/jinja-03/result.json) | [可](general-edit-gate/jinja-03/result.json) | [可](general-v2c/jinja-03/result.json) | [坏](coder-v2a/jinja-03/result.json) | [坏](coder-map/jinja-03/result.json) | [坏](coder-v2b/jinja-03/result.json) | [坏](coder-reflect/jinja-03/result.json) | [空](coder-v2c/jinja-03/result.json) |
| jinja-04 | [坏](general-v1c/jinja-04/result.json) | [可](general-edit-gate/jinja-04/result.json) | [可](general-v2c/jinja-04/result.json) | [可](coder-v2a/jinja-04/result.json) | [坏](coder-map/jinja-04/result.json) | [坏](coder-v2b/jinja-04/result.json) | [坏](coder-reflect/jinja-04/result.json) | [可](coder-v2c/jinja-04/result.json) |
| jinja-05 | [可](general-v1c/jinja-05/result.json) | [可](general-edit-gate/jinja-05/result.json) | [可](general-v2c/jinja-05/result.json) | [空](coder-v2a/jinja-05/result.json) | [坏](coder-map/jinja-05/result.json) | [坏](coder-v2b/jinja-05/result.json) | [坏](coder-reflect/jinja-05/result.json) | [可](coder-v2c/jinja-05/result.json) |
| jinja-06 | [可](general-v1c/jinja-06/result.json) | [可](general-edit-gate/jinja-06/result.json) | [坏](general-v2c/jinja-06/result.json) | [空](coder-v2a/jinja-06/result.json) | [空](coder-map/jinja-06/result.json) | [空](coder-v2b/jinja-06/result.json) | [空](coder-reflect/jinja-06/result.json) | [空](coder-v2c/jinja-06/result.json) |
| jinja-07 | [可](general-v1c/jinja-07/result.json) | [可](general-edit-gate/jinja-07/result.json) | [空](general-v2c/jinja-07/result.json) | [空](coder-v2a/jinja-07/result.json) | [坏](coder-map/jinja-07/result.json) | [坏](coder-v2b/jinja-07/result.json) | [坏](coder-reflect/jinja-07/result.json) | [可](coder-v2c/jinja-07/result.json) |
| jinja-08 | [空](general-v1c/jinja-08/result.json) | [可](general-edit-gate/jinja-08/result.json) | [可](general-v2c/jinja-08/result.json) | [空](coder-v2a/jinja-08/result.json) | [坏](coder-map/jinja-08/result.json) | [坏](coder-v2b/jinja-08/result.json) | [坏](coder-reflect/jinja-08/result.json) | [坏](coder-v2c/jinja-08/result.json) |
| jinja-09 | [可](general-v1c/jinja-09/result.json) | [空](general-edit-gate/jinja-09/result.json) | [可](general-v2c/jinja-09/result.json) | [空](coder-v2a/jinja-09/result.json) | [坏](coder-map/jinja-09/result.json) | [坏](coder-v2b/jinja-09/result.json) | [坏](coder-reflect/jinja-09/result.json) | [空](coder-v2c/jinja-09/result.json) |
| jinja-10 | [空](general-v1c/jinja-10/result.json) | [坏](general-edit-gate/jinja-10/result.json) | [可](general-v2c/jinja-10/result.json) | [空](coder-v2a/jinja-10/result.json) | [空](coder-map/jinja-10/result.json) | [空](coder-v2b/jinja-10/result.json) | [空](coder-reflect/jinja-10/result.json) | [可](coder-v2c/jinja-10/result.json) |
| jinja-11 | [空](general-v1c/jinja-11/result.json) | [坏](general-edit-gate/jinja-11/result.json) | [空](general-v2c/jinja-11/result.json) | [可](coder-v2a/jinja-11/result.json) | [空](coder-map/jinja-11/result.json) | [空](coder-v2b/jinja-11/result.json) | [空](coder-reflect/jinja-11/result.json) | [坏](coder-v2c/jinja-11/result.json) |
| jinja-12 | [可](general-v1c/jinja-12/result.json) | [坏](general-edit-gate/jinja-12/result.json) | [空](general-v2c/jinja-12/result.json) | [坏](coder-v2a/jinja-12/result.json) | [空](coder-map/jinja-12/result.json) | [空](coder-v2b/jinja-12/result.json) | [空](coder-reflect/jinja-12/result.json) | [空](coder-v2c/jinja-12/result.json) |
