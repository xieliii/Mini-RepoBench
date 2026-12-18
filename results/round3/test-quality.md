# 13 份锁定测试为何在历史修复上也失败

每份测试均在历史修复上独立执行两次，两次都运行到用例并报告一项失败。这是交卷后的人工归因，依据公开题面、模型自写测试和独立复跑输出。表中优先记录最先可见的失败点。每题链接可核对自测源码和上游两次运行的输出。

| 题号 | 失败位置 | 题面、测试与实际观测 | 原始证据 |
| --- | --- | --- | --- |
| click-01 | 帮助选项注册与命令调用 | 测试把普通布尔选项命名为 `--custom-help`，回调显式处理两个选项。直接调用命令时正常退出 `SystemExit(0)`，未执行输出断言。 | [测试](coder-v3c/click-01/authored_regression.py) · [复核](audit.json#L66) |
| click-04 | 没有构造会被拒绝的路径 | 只声明默认 `click.Path()`，以 `invalid/path` 调用后得到 `SystemExit(0)`。测试期望捕获 `BadParameter`，没有进入检查错误消息行数的阶段。 | [测试](coder-v3c/click-04/authored_regression.py) · [复核](audit.json#L210) |
| click-05 | 异常捕获方式与输入 | 题面指定关闭 standalone 后由 EOF 或键盘中断引发 Abort。自测直接抛出 Abort，用 `catch_exceptions=True` 调用，再期望异常逸出。pytest 报 `DID NOT RAISE`，未检查原始异常。 | [测试](coder-v3c/click-05/authored_regression.py) · [复核](audit.json#L304) |
| click-06 | 输入与断言范围 | 命令含非空帮助文本，断言整段输出没有任何连续换行。历史修复后的 Usage、说明与 Options 仍用空行分段，该断言继续失败。 | [测试](coder-v3c/click-06/authored_regression.py) · [复核](audit.json#L400) |
| click-09 | 未启用无子命令调用 | 用默认 `@click.group()` 且未传子命令，首个断言看到退出码 2。自测还把回调返回值 52 当作标准输出。轨迹无法验证正确配置下的回调值。 | [测试](coder-v3c/click-09/authored_regression.py) · [复核](audit.json#L548) |
| click-10 | 进程参数进入用例 | 测试声明 `required=True`，未设置 `is_flag=True`，并用 `cli()` 继承进程参数。实际收到未声明的 `-c`，以 `SystemExit(2)` 结束。这里有可定位的运行环境输入影响。 | [测试](coder-v3c/click-10/authored_regression.py) · [复核](audit.json#L644) |
| click-11 | 格式断言与上下文 | 未设置题面所指的外层 `show_default`，却断言帮助文本使用圆括号。历史修复版本实际输出 `[default: default_value]`，在检查两级优先级之前就失败。 | [测试](coder-v3c/click-11/authored_regression.py) · [复核](audit.json#L736) |
| click-12 | 选错调用路径 | 题面要求从另一条命令发起程序调用，检查默认值类型。自测对普通命令组显式传参并省略子命令，触发 `UsageError: Missing command`，目标回调未运行。 | [测试](coder-v3c/click-12/authored_regression.py) · [复核](audit.json#L832) |
| jinja-02 | 缺少翻译扩展配置 | 默认 `Environment()` 收到嵌套的 `trans` 标签，上游报第一层就是未知标签。自测期待的嵌套错误字串无从产生。 | [测试](coder-v3c/jinja-02/authored_regression.py) · [复核](audit.json#L980) |
| jinja-04 | 构造失败且预期反向 | 自测直接实例化抽象 `nodes.Node()`，尚未执行 hash 就抛 TypeError。它还期待 hash 抛错，题面要求节点可作字典键。 | [测试](coder-v3c/jinja-04/authored_regression.py) · [复核](audit.json#L1102) |
| jinja-06 | 选错 Undefined 模式 | 题面要求默认模式可作成员判断，同时保留严格模式。用例专门选 `StrictUndefined` 却期望渲染返回 Not Found，上游抛 UndefinedError。 | [测试](coder-v3c/jinja-06/authored_regression.py) · [复核](audit.json#L1224) |
| jinja-08 | 模板语法先失败 | 把 `{% set x = i %}` 的结束定界符写成 `}}`，模板编译时遇到意外的右花括号。循环迭代没有发生。 | [测试](coder-v3c/jinja-08/authored_regression.py) · [复核](audit.json#L1338) |
| jinja-12 | 模板语法先失败 | 在默认环境中写出嵌套 `async (...)` 表达式，解析器报期待逗号却读到整数。程序没有进入 `render_async`，无法观察异步过滤器的计算结果。 | [测试](coder-v3c/jinja-12/authored_regression.py) · [复核](audit.json#L1510) |
