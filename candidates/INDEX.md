# 候选补丁与五分钟验收

2026 年 12 月 21 日的固定版本实验。下表列出通过技术验证的四个候选。每份补丁都含新增测试，已在未修改的基线索引中单独执行 `git apply --cached --check --whitespace=error`，并逐字节核对新增测试和原始复现文件。

| 问题 | 两轮基线每轮失败数 | 修复后新增测试 | 上游回归 | 投稿情况 |
| --- | ---: | ---: | ---: | --- |
| [pyexcel #258](https://github.com/pyexcel/pyexcel/issues/258) | 4 / 5 | 5 | 167 | 已提交 [#329](https://github.com/pyexcel/pyexcel/pull/329) |
| [MCP #4151](https://github.com/modelcontextprotocol/python-sdk/issues/4151) | 2 / 2 | 2 | 29 | 未获分配，已有贡献者跟进 |
| [Rich #4250](https://github.com/Textualize/rich/issues/4250) | 5 / 6 | 6 | 54 | 上游暂停收 PR |
| [Rich #4267](https://github.com/Textualize/rich/issues/4267) | 6 / 10 | 10 | 240 | 上游暂停收 PR |

## 如何验收

按 [README](../README.md) 安装后，从项目根目录运行任一命令。首次下载及构建依赖的时间另计。只查原始失败时，加 `--baseline-only`。完整命令会在一次运行中重建基线并验收补丁。

1. 第一分钟对照上游议题与固定版本，确认输入和预期输出一致。
2. 第二分钟核对 `logs/red-1.xml`、`red-2.xml` 的失败节点及异常，排除导入失败。
3. 第三分钟对照 `fix.patch`、`repro.py` 与候选补丁，确认未改动原断言。
4. 第四分钟核对最后一轮的 `green`、`regression` 和各项质量检查的退出码。
5. 第五分钟读审查卡的兼容性与剩余风险，核对最新投稿规则和同类 PR。原始日志在命令输出的运行目录中，公开记录见 [汇总](../evidence/2026-12-21/funnel.json)。

英文标题与说明供工程复核。MCP 的[贡献指南](https://github.com/modelcontextprotocol/python-sdk/blob/159edd355ced5c9be0ae6f3b8a51981e71af9a8e/CONTRIBUTING.md)要求获得指派或符合公开认领条件。Rich 的[项目规则](https://github.com/Textualize/rich/blob/7d1483398facc2a90e7dd247cf5a355980fb2d97/AI_POLICY.md)暂停接收 PR 并要求人类亲自沟通。这里的 Rich 英文材料仅作本地案例分析，请勿转发给维护者。

## pyexcel · 两张工作表相加后保留标签

[复现与源码修改](../cases/pyexcel-pyexcel-258/) · [完整补丁](pyexcel-pyexcel-258/pyexcel-pyexcel-258.patch) · [审查卡](pyexcel-pyexcel-258/card.json)

`name_columns_by_row(0)` 会把表头移出数据数组。加法只把数据数组传给工作簿，保存时表头消失，后续也无法按列名读取。修复在新工作表上分别保留数据、行名与列名。

```sh
.venv/bin/verified-hunter verify cases/pyexcel-pyexcel-258
```

- `pyexcel/internal/sheets/matrix.py` 增 19 行、删 3 行，`tests/test_issue_258.py` 增 67 行。上游 PR 另按模板更新了 `changelog.yml`。
- 重点检查 XLSX 保存重读、同名工作表、空表头、按列名取值和 `+=`。两份已关闭的方案 [#315](https://github.com/pyexcel/pyexcel/pull/315) 与 [#322](https://github.com/pyexcel/pyexcel/pull/322) 仍各有 3 项新测试失败。[#321](https://github.com/pyexcel/pyexcel/pull/321) 处理克隆，套用后 4 项失败。
- 保留原来的数据复制策略。自定义子类的额外属性及以 Book 为左操作数的行为不在范围内。另测含 doctest 的 610 项全部通过。带额外插件的另一环境在基线及补丁版均有相同的 64 项既有失败。

**Keep named columns and rows addressable after Sheet addition**

Adding sheets used only the underlying cell arrays. Once a header had been extracted, both the saved workbook and named lookups lost it. This change supplies fresh sheets with independent labels to the existing book loader. Tests cover an XLSX round trip, lookup by name, duplicate names, header-only sheets and plain matrix copying.

## MCP Python SDK · 保留提示消息顺序和角色

[复现与源码修改](../cases/modelcontextprotocol-python-sdk-4151/) · [完整补丁](modelcontextprotocol-python-sdk-4151/modelcontextprotocol-python-sdk-4151.patch) · [审查卡](modelcontextprotocol-python-sdk-4151/card.json)

提示函数签名允许返回消息序列。渲染器只展开 list 和 tuple，导致 deque 的多条消息被转成单条用户文本。修复沿用原有逐项转换逻辑，并保留字符串、字节及映射的单项行为。

```sh
.venv/bin/verified-hunter verify cases/modelcontextprotocol-python-sdk-4151
```

- `src/mcp/server/mcpserver/prompts/base.py` 增 2 行、删 2 行，`tests/server/mcpserver/prompts/test_issue_4151.py` 增 33 行。
- 同步 deque 应返回原来的两条消息，角色、对象身份及顺序都不变。异步空 deque 应得到空列表。再对比单字符串、映射、元组和自定义序列。
- 自定义序列会被迭代。检查元素是否属于公开返回类型。此次验证限于本地消息转换，未依赖模型服务。

**Preserve prompt message order and roles for sequence returns**

A prompt returning a deque of messages was rendered as one JSON string. Use the declared sequence interface before applying the existing per-message conversion. Keep scalar content and mappings on the single-item path. The tests exercise synchronous and asynchronous prompt functions, including an empty sequence.

## Rich · write 返回实际接收的字符数

[复现与源码修改](../cases/textualize-rich-4250/) · [完整补丁](textualize-rich-4250/textualize-rich-4250.patch) · [审查卡](textualize-rich-4250/card.json)

`FileProxy.write` 拆行过程中反复重写输入变量，最终返回了剩余文本的长度。修复在类型检查之后保存输入字符数。

```sh
.venv/bin/verified-hunter verify cases/textualize-rich-4250
```

- `rich/file_proxy.py` 增 2 行、删 1 行，`tests/test_issue_4250.py` 增 24 行。
- 重点检查写入 `"界🙂"` 返回 2、空串返回 0、无换行文本留在缓冲区、跨两次写入的内容按原顺序输出。
- 返回值只说明接收了多少字符。实际刷新时机保持不变。

**Report the number of characters accepted by FileProxy.write**

The line-splitting loop consumed the local text variable before the return value was calculated. Saving the original character count after type validation fixes the return value while preserving output and buffering. The tests cover Unicode input, empty writes and partial lines across writes.

## Rich · 带样式的 emoji 使用正确的变体

[复现与两轮修改](../cases/textualize-rich-4267/) · [完整补丁](textualize-rich-4267/textualize-rich-4267.patch) · [审查卡](textualize-rich-4267/card.json)

带标签的解析分支漏传默认变体。第一轮补丁补传参数，但已有变体选择符的别名又追加了一个选择符，10 项中仍有 3 项失败。第二轮保留序列内部字符，只在指定变体时替换末尾已有的选择符。

```sh
.venv/bin/verified-hunter verify cases/textualize-rich-4267
```

- `rich/markup.py` 增 5 行、删 1 行，`rich/_emoji_replace.py` 增 5 行、删 3 行，`tests/test_issue_4267.py` 增 45 行。
- 对比有标签和无标签的 `:warning:`、`:mermaid:`，检查显式后缀优先、禁用 emoji、连接符保留以及样式范围。检查 `try-1-green.log` 的反例和 `try-2-green.log` 的修正。
- 修复也会影响无标签路径中重复的末尾选择符。测试验证 Unicode 码点和跨度，字体与终端的实际绘制仍可能不同。

**Respect emoji variants in styled markup without duplicating selectors**

Tagged text did not receive the requested default variant. Forward it to the shared replacement helper and replace a trailing selector when an alias already supplies one. The tests compare plain and styled text, check explicit overrides, and guard the style boundary after a joined emoji.
