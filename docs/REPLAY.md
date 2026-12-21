# 复现实验与本地适配器

从仓库根目录运行。以下示例假定已按 [README](../README.md) 安装并激活虚拟环境。

## 重建一个案例

```sh
source .venv/bin/activate
verified-hunter verify cases/textualize-rich-4250 --baseline-only
verified-hunter verify cases/textualize-rich-4250
verified-hunter verify cases/textualize-rich-4267
verified-hunter verify cases/modelcontextprotocol-python-sdk-4151
verified-hunter verify cases/pyexcel-pyexcel-258
```

每行都会创建新的运行目录。程序默认只向公开 GitHub 地址请求固定提交，也能通过 `--source /path/to/repo` 使用已有普通仓库或裸镜像。预先安装目标 Python、缓存依赖并提供本地源后可加 `--offline`。在断网环境中请一并准备上游锁文件里的 Git 依赖。`--timeout` 设置每条受记录命令的秒数。

`--worktree-root` 用于选择单独的工作树根目录，实际路径按实验标识和仓库名分层。默认在每次运行目录的 `checkout` 子目录。在清理自己的实验时，先检查输出的 `worktree` 路径和要留存的修改，使用创建它的 Git 仓库管理已关联的工作树。原始结果会保留供后续复现和审查。

| 状态 | 含义 |
| --- | --- |
| `not_reproduced` | 原始代码已通过新增测试，本次停止 |
| `reproduced` | 两次红基线成立，按要求停止或没有修复输入 |
| `rejected` | 方案未通过修复、回归或审查 |
| `blocked` | 环境、计划、输入一致性或复现判定有误 |
| `accepted` | 新测试通过，相关上游回归和配置的检查通过，独立审查接受 |

完整验证的退出码 0 代表接受。仅跑基线时，0 代表稳定复现。其余完成状态返回 1，无法启动的参数或文件问题通常返回 2。具体归因查看 `result.json`、`trajectory.jsonl` 与 `logs/`。

## 新增一个真实案例

1. 阅读上游项目的贡献指南、关联 PR 及需求讨论。确认预期输出可观察。以 [pyexcel 方案](../cases/pyexcel-pyexcel-258/plan.json) 为例，先固定完整提交号、解释器版本、允许修改的源码文件、相关回归路径和质量检查。只执行已经审阅过的来源。
2. 创建 `cases/<owner>-<repo>-<number>/repro.py`。新测试放在上游测试目录的全新路径。先跑基线，记录真实错误信息中可区分目标故障的字面片段，写入 `failure`。不要使用推测的异常或笼统的报错关键词。
3. 安装配置可以使用 `uv pip install --python {python} -r {case}/requirements.txt`，或者使用上游锁文件和 `uv sync --frozen`。冻结方案用 `uv run --frozen --no-sync` 执行项目内检查。命令由参数数组表示。新增测试和依赖文件不能与补丁一起更换。
4. 准备只改允许文件的统一差异 `fix.patch`。从干净的基线创建每个版本，第二轮起命名为 `fix-2.patch` 至 `fix-4.patch`。补丁按顺序尝试，遇到空缺即停止。测试文件由工具在验收成功后加入导出包。
5. 让另一位审查者核对补丁、失败日志、回归范围和未覆盖情形。运行 `verified-hunter fingerprint cases/pyexcel-pyexcel-258` 得到当前方案摘要。用 `--attempt 2` 等选择其他轮次。按 [审查卡输入](../cases/pyexcel-pyexcel-258/review.json) 记录决定和理由。只允许 `accept` 通过。缺失检查时还需解释 `checks_not_applicable`。超过 100 行的源码修改要求拆分。每项未满足条件扣 20 分，有任何拒绝理由即停止导出。

## 接入按失败反馈工作的本地程序

```sh
verified-hunter verify cases/owner-project-12 --solver /path/to/propose --critic /path/to/review
```

两个参数都可省略，缺省时使用方案目录中的文件。工具只调用操作者在命令行明确选择的可执行文件，不从议题正文或下载的仓库读取可执行入口。两个适配器应分别实现，不能指向同一个文件。它们都以运行目录为工作目录，接收两个参数，分别为请求 JSON 的绝对路径和需要新写的响应文件路径。

| 请求字段 | 内容 |
| --- | --- |
| `schema_version`、`role`、`attempt` | 协议版本 1、solver 或 critic、轮次 1 到 4 |
| `case`、`tree`、`base`、`sources` | 方案目录、工作树、固定提交和允许修改的文件 |
| `trace`、`logs`、`red` | JSONL 路径、日志目录、复现结果 |
| `previous_rejection` | 求解器收到上一轮拒绝原因，首轮为空 |
| `patch`、`fingerprint`、`green`、`regression` | 审查程序额外收到源补丁路径、输入指纹和两组实测结果 |

求解器把统一差异写到响应路径。它应读取上轮错误后生成针对原始提交的新方案，禁止直接改工作树。审查程序把审查 JSON 写到指定路径，含 `reviewer`、`decision`、`fingerprint`、`root_cause`、`compatibility`、`boundaries` 和 `residual_risk`。程序返回非零值会记录失败并停止。只写日志而不生成补丁表示没有新提案。参见[真实子进程集成测试](../backend/tests/test_pipeline.py)。

## 汇总自己的结果

```sh
verified-hunter verify cases/pyexcel-pyexcel-258 --output .runs/demo
verified-hunter report --triage evidence/2026-12-21/scan.json --runs .runs/demo --output .out/demo
```

选择只含每个议题一次运行的目录。输出目录必须尚不存在，重复议题、未完成记录或被替换的日志会导致校验失败。报告保留初筛分类，不会把人工补选自动记为初筛通过。`scan.json` 不含报告正文，`funnel.json` 汇总各阶段的退出码、统计与摘要。原始 stdout、stderr、XML 与工作路径仅保存在本地。公开摘要无法还原原始日志，如需验证真实行为应在指定版本重跑。
