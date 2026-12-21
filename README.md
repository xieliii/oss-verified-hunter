# OSS Verified Hunter

Reproduce a reported Python bug twice, evaluate a source change against the same tests, and export the fix with its reproducer and review record. GitHub access is read-only. No hosted model or API key is required.

这是一个面向 Python 开源项目的本地验证工具。它把“有人提出了补丁”和“已经证明补丁有效”分开记录。每次实验都从指定提交建立独立 Git 工作树和虚拟环境，保留成功与失败的原始记录。是否向上游投稿，仍由贡献者依据项目规则决定。

[五分钟验收](candidates/INDEX.md) · [实测与面试讲解](INTERVIEW_PLAYBOOK.md) · [新建案例和本地适配器](docs/REPLAY.md) · [实验记录](evidence/2026-12-21/funnel.json)

## 一次实际运行

2026 年 12 月 21 日，在七个仓库的 [245 个开放议题](evidence/2026-12-21/scan.json)中，57 个通过规则初筛。选取其中 10 个，加上人工补选的 5 个，逐一执行隔离实验。10 个稳定复现，8 个尝试修复，7 个进入审查，4 个通过。四份补丁已独立复核，重新从 GitHub 取回固定提交后再次导出的内容逐字节一致。

| 通过的案例 | 新增测试 | 相关回归 | 验证的行为 |
| --- | ---: | ---: | --- |
| [pyexcel #258](cases/pyexcel-pyexcel-258/) | 5 | 167 | 合并工作表后保留列名、行名与 XLSX 表头，已向上游提交 [PR #329](https://github.com/pyexcel/pyexcel/pull/329) |
| [MCP Python SDK #4151](cases/modelcontextprotocol-python-sdk-4151/) | 2 | 29 | 同步和异步提示函数返回 deque 时保留消息数量、角色及顺序 |
| [Rich #4250](cases/textualize-rich-4250/) | 6 | 54 | 带缓冲的写操作返回接收的字符数 |
| [Rich #4267](cases/textualize-rich-4267/) | 10 | 240 | 正确应用默认 emoji 变体，避免重复选择符 |

也可以看一次[审查拒绝的实验](cases/tqdm-tqdm-1575/review.json)。原有回归全部通过，但固定三位小数会让尚未完成的任务显示相同的分子和分母。[20 组边界对照](evidence/2026-12-21/tqdm-comparison.json)记录了这一问题。

## 安装与试用

需要 Python 3.11 或更高版本、Git 和 [uv](https://docs.astral.sh/uv/)。开发和实测使用 macOS。首次运行需要下载依赖。

```sh
git clone https://github.com/xieliii/oss-verified-hunter.git
cd oss-verified-hunter
uv venv --python 3.12
uv pip install -e '.[dev]'
.venv/bin/verified-hunter --help
.venv/bin/verified-hunter verify cases/textualize-rich-4250
.venv/bin/verified-hunter harvest Textualize/rich --limit 10
.venv/bin/python -m pytest -q
```

采集结果保存在 `evidence/triage.json`，每次请求的时间、状态码和内容摘要在 `evidence/harvest/`。若只想核对单个报告，可用 `harvest --include https://github.com/pyexcel/pyexcel/issues/258`。报告文本只用于筛选，不会被当作命令执行。

要体验一次失败后的自动重试，运行 `.venv/bin/verified-hunter verify cases/textualize-rich-4267`。第一轮新增测试还剩 3 项失败。程序退回固定提交，第二轮通过全部 10 项新增测试和 240 项回归。两版补丁与审查记录已随仓库提供。

## 四个步骤

| 步骤 | 判断依据 | 何时停止 |
| --- | --- | --- |
| 采集与初筛 | 公开报告的状态、缺陷描述、复现线索、外部依赖和关联 PR | 已有在途 PR 时排除，时间线不完整时暂缓 |
| 最小复现 | 固定上游提交，只添加新的 pytest 文件，连续运行两次 | 基线已绿、收集错误、跳过或两次失败不一致时停止 |
| 修复与回归 | 校验补丁路径和变更范围，同一批新增测试转绿，再跑原有测试与项目检查 | 最多四轮，每轮从原始源码开始。回归失败或跳过都不能导出 |
| 独立审查 | 核对输入与补丁摘要、根因、兼容性、边界和剩余风险 | 拒绝缺失、过期或要求修改的审查记录。只有全部通过才导出候选 |

`verify` 对每个可信的本地实验目录读取 `plan.json`、`repro.py`、依赖清单及候选源码差异。可使用冻结的 `uv.lock`。操作者也能显式提供独立的本地 `--solver` 和 `--critic` 可执行文件，按轮次接收上次失败的原因、路径和测试结果。程序不自带联网推理服务。

## 证据和边界

每次运行在 `.runs/` 生成唯一目录。查看 `result.json` 判断最终状态，用 `trajectory.jsonl` 查找逐步退出码、持续时间和日志摘要。原始输出与 JUnit XML 留在 `logs/`。通过后生成 `card.json` 和可直接用 `git apply --check` 检查的补丁，包含源码与新测试。任何失败都不会改写调用者的工作树。

Git 工作树和虚拟环境用于隔离版本及依赖。它们没有隔离文件系统权限或网络。运行前请先阅读测试、上游代码和安装配置。对不信任的项目使用独立虚拟机或容器。`--offline` 只禁止工具自行获取上游源码并要求 uv 使用本地缓存。所有程序日志和未脱敏实验数据均默认留在本地。

## 开发

```sh
.venv/bin/python -m pytest -q
.venv/bin/ruff check backend
.venv/bin/ruff format --check backend
.venv/bin/mypy backend/src
.venv/bin/python -m build
```

集成测试会创建短期测试仓库、安装测试依赖、执行真实的 pytest、Ruff 和 Git 命令，并检查导出补丁可以应用到原始提交。依赖缓存齐全时可以设置 `HUNTER_TEST_OFFLINE=1`。

## 许可

流水线代码采用 [MIT 许可](LICENSE)。上游源码片段和实验补丁的许可见[第三方声明](THIRD_PARTY_NOTICES.md)。
