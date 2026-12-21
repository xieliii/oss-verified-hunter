"""End-to-end exercises using actual Git, uv, pytest, CLI adapters and on-disk output."""

import json
import os
import sys
import textwrap
from importlib.metadata import version
from pathlib import Path

import pytest
from verified_hunter.adapters import Adapters
from verified_hunter.cli import main
from verified_hunter.harvest import save_json
from verified_hunter.pipeline import run
from verified_hunter.plan import GateError, Plan, digest, object_at
from verified_hunter.report import evidence
from verified_hunter.workspace import git

BUG = "def price(quantity):\n    return quantity or 1\n"
FIX = "def price(quantity):\n    return 1 if quantity is None else quantity\n"
TEST = "from shop import price\n\n\ndef test_zero():\n    assert price(0) == 0\n"
ORIGINAL = "from shop import price\n\n\ndef test_default():\n    assert price(None) == 1\n"
NOTES = dict(
    reviewer="test maintainer",
    root_cause="Falsy quantity was replaced with the default",
    boundaries="Zero and None are checked separately",
    compatibility="Positive quantities are untouched",
    residual_risk="Booleans share the integer protocol",
    decision="accept",
)


def write_patch(source: Path, file: str, new: str) -> bytes:
    path = source / file
    original = path.read_bytes()
    try:
        path.write_text(new)
        return git(source, "diff", "--", file)
    finally:
        path.write_bytes(original)


@pytest.fixture
def experiment(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    git(repo, "init", "-q", "--initial-branch=feature/fixture")
    (repo / "shop.py").write_text(BUG)
    (repo / "tests").mkdir()
    (repo / "tests/test_existing.py").write_text(ORIGINAL)
    git(repo, "add", "--", "shop.py", "tests/test_existing.py")
    git(
        repo,
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=fixture@example.org",
        "-c",
        "commit.gpgSign=false",
        "commit",
        "-q",
        "-m",
        "test: 创建价格计算回归样例",
        "-m",
        "用于验证本地隔离测试、补丁范围和审查流程。",
    )
    case = tmp_path / "case with spaces"
    case.mkdir()
    (case / "repro.py").write_text(TEST)
    (case / "requirements.txt").write_text(
        f"pytest=={version('pytest')}\nruff=={version('ruff')}\n"
    )
    save_json(
        case / "plan.json",
        {
            "repo": "fixture/shop",
            "number": 19,
            "base": git(repo, "rev-parse", "HEAD").decode().strip(),
            "python": f"{sys.version_info.major}.{sys.version_info.minor}",
            "test_path": "tests/test_zero.py",
            "source_files": ["shop.py"],
            "regression": ["tests/test_existing.py::test_default"],
            "install": [
                ["uv", "pip", "install", "--python", "{python}", "-r", "{case}/requirements.txt"]
            ],
            "failure": "assert 1 == 0",
            "checks": [["ruff", "check", "shop.py", "tests/test_zero.py"]],
        },
    )
    return repo, case


def execute(experiment, **kwargs):
    repo, case = experiment
    location = os.environ.get("HUNTER_TEST_WORKTREES")
    folder, result = run(
        Plan.read(case),
        case.parent / "runs",
        source=repo,
        worktree_root=Path(location) if location else None,
        offline=os.environ.get("HUNTER_TEST_OFFLINE") == "1",
        **kwargs,
    )
    events = [json.loads(row) for row in (folder / "trajectory.jsonl").read_text().splitlines()]
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    assert events[-1]["phase"] == "result"
    assert events[-1]["status"] == result["status"]
    assert git(repo, "status", "--porcelain") == b""
    for e in events:
        if e["phase"] == "finish":
            assert digest((folder / e["log"]).read_bytes()) == e["sha256"]
    if result["status"] != "accepted":
        assert not (folder / "fixture-shop-19.patch").exists()
        assert not (folder / "card.json").exists()
    return folder, result, events


def test_proposal_rejections_then_complete_export(experiment):
    repo, case = experiment
    wrong = write_patch(repo, "shop.py", "def price(quantity):\n    return quantity\n")
    fix = write_patch(repo, "shop.py", FIX)
    (case / "fix.patch").write_bytes(wrong)
    (case / "fix-2.patch").write_bytes(fix)
    save_json(case / "review-2.json", NOTES | {"fingerprint": "outdated"})
    (case / "fix-3.patch").write_bytes(fix)
    save_json(case / "review-3.json", NOTES | {"fingerprint": Plan.read(case).fingerprint(fix)})
    folder, result, events = execute(experiment)
    assert result["status"] == "accepted", result.get("reason")
    assert result["attempts"] == 3
    assert [e["step"] for e in events if e["phase"] == "tests"][:2] == ["red-1", "red-2"]
    assert [e["score"] for e in events if e["phase"] == "critic"] == [80, 100]
    assert [e["reason"] for e in events if e["phase"] == "rejected"] == [
        "Expected a nonempty, passing suite with no skips",
        "Review is stale for these inputs",
    ]
    assert result["regression"]["passed"] == 1
    bundle = folder / result["patch"]
    assert object_at(folder / "card.json")["sha256"] == digest(bundle.read_bytes())
    record = evidence(folder, Plan.read(case))
    assert record["patch_sha256"] == digest(bundle.read_bytes())
    assert not any(item in json.dumps(record) for item in [str(repo), str(case), str(folder)])
    (folder / "logs/red-1.log").write_text("incomplete")
    with pytest.raises(GateError, match="Changed log"):
        evidence(folder, Plan.read(case))
    assert git(repo, "apply", "--check", str(bundle)) == b""
    git(repo, "apply", str(bundle))
    assert (repo / "shop.py").read_text() == FIX
    assert (repo / "tests/test_zero.py").read_text() == TEST
    assert (repo / "tests/test_existing.py").read_text() == ORIGINAL


def test_four_attempt_cap_and_test_edits_denied(experiment):
    repo, case = experiment
    bad = write_patch(repo, "tests/test_existing.py", ORIGINAL.replace("== 1", "== 3"))
    for suffix in ("", "-2", "-3", "-4"):
        (case / f"fix{suffix}.patch").write_bytes(bad)
    (case / "fix-5.patch").write_bytes(write_patch(repo, "shop.py", FIX))
    folder, result, events = execute(experiment)
    assert (result["status"], result.get("attempts")) == ("rejected", 4), result
    assert "Outside declared source" in result["reason"]
    assert len([e for e in events if e["phase"] == "proposal"]) == 4
    assert not (folder / "try-5.diff").exists()


@pytest.mark.parametrize(
    ("new_test", "status", "reason"),
    [
        (ORIGINAL, "not_reproduced", "already passes"),
        ("import no_such_shop_package_304418\n", "blocked", "did not reproduce"),
        ("def test_other():\n    assert 9 == 2\n", "blocked", "did not reproduce"),
        (TEST + "\nopen('shop.py', 'a').write('# edited\\n')\n", "blocked", "Tracked files"),
        (
            "def test_extra_file():\n    from pathlib import Path\n    Path('unexpected.txt').touch()\n    assert 1 == 0\n",
            "blocked",
            "Unexpected files",
        ),
    ],
)
def test_unproven_baselines_never_enter_solver(experiment, new_test, status, reason):
    _, case = experiment
    (case / "repro.py").write_text(new_test)
    (case / "fix.patch").write_text("invalid patch")
    folder, result, events = execute(experiment)
    assert result["status"] == status and reason in result["reason"], result
    assert not any(e["phase"] == "proposal" for e in events)
    assert not (folder / "try-1.diff").exists()


def test_two_runs_required_even_when_only_checking_baseline(experiment):
    folder, result, _ = execute(experiment, baseline_only=True)
    assert result["status"] == "reproduced", result
    assert (folder / "logs/red-2.xml").is_file()
    assert result["attempts"] == 0


def executable(path: Path, program: str) -> Path:
    path.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(program))
    path.chmod(0o755)
    return path


@pytest.mark.skipif(os.name != "posix", reason="test adapter uses a POSIX shebang")
def test_adapters_receive_failure_before_retry(experiment):
    repo, case = experiment
    first = write_patch(repo, "shop.py", "def price(quantity):\n    return 2\n")
    second = write_patch(repo, "shop.py", FIX)
    solver = executable(
        case / "propose",
        f"""
        import json, sys
        from pathlib import Path
        job = json.loads(Path(sys.argv[1]).read_text())
        assert job["role"] == "solver" and job["red"]["matched"]
        if job["attempt"] == 1:
            assert job["previous_rejection"] is None
            patch = {first!r}
        else:
            assert job["previous_rejection"].startswith("Expected a nonempty")
            assert "assert 2 == 0" in (Path(job["logs"]) / "try-1-green.log").read_text()
            assert (Path(job["tree"]) / "shop.py").read_text() == {BUG!r}
            patch = {second!r}
        Path(sys.argv[2]).write_bytes(patch)
    """,
    )
    critic = executable(
        case / "inspect",
        f"""
        import json, sys
        from pathlib import Path
        job = json.loads(Path(sys.argv[1]).read_text())
        assert job["role"] == "critic" and job["regression"]["passed"] == 1
        assert Path(job["patch"]).read_bytes() == {second!r}
        notes = {NOTES!r}
        notes["fingerprint"] = job["fingerprint"]
        Path(sys.argv[2]).write_text(json.dumps(notes))
    """,
    )
    with pytest.raises(GateError):
        Adapters(solver, solver)
    _, result, _ = execute(experiment, adapters=Adapters(solver, critic))
    assert result["status"] == "accepted" and result["attempts"] == 2, result.get("reason")


def test_cli_and_blocked_run_without_source(experiment, capsys):
    repo, case = experiment
    (case / "fix.patch").write_bytes(write_patch(repo, "shop.py", FIX))
    assert main(["fingerprint", str(case)]) == 0
    assert capsys.readouterr().out.strip() == Plan.read(case).fingerprint(
        (case / "fix.patch").read_bytes()
    )
    assert main(["verify", str(case), "--offline", "--output", str(case / "out")]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "blocked"
    assert main(["verify", str(case), "--timeout", "0"]) == 2
    assert "positive timeout" in capsys.readouterr().err
