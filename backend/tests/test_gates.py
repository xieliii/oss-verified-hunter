import json
import os
import sys
from pathlib import Path

import pytest
from verified_hunter.critic import review
from verified_hunter.execution import Results, Trace
from verified_hunter.harvest import save_json
from verified_hunter.plan import GateError, Plan, object_at, relative
from verified_hunter.report import report, snapshot


def write_plan(folder, **overrides):
    data = dict(
        repo="example/library",
        number=4,
        base="b" * 40,
        python="3.12",
        test_path="tests/test_missing.py",
        source_files=["library/api.py"],
        regression=["tests/test_api.py"],
        checks=[["ruff", "check", "."]],
        failure="missing",
        install=[["uv", "sync", "--frozen", "--no-default-groups", "--group", "dev"]],
    )
    save_json(folder / "plan.json", data | overrides)
    (folder / "repro.py").write_text("def test_missing():\n    raise AssertionError('missing')\n")
    return Plan.read(folder)


@pytest.mark.parametrize(
    "value", ["../source.py", "/tmp/name", "-s", "a//b", "a/.git/index", "a/../../b", r"a\b"]
)
def test_paths(value):
    with pytest.raises(GateError):
        relative(value)


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("base", "HEAD"),
        ("repo", "../library"),
        ("test_path", "tests/conftest.py"),
        ("source_files", ["tests/test_upstream.py"]),
        ("source_files", ["conftest.py"]),
        ("source_files", ["library/test_something.py"]),
        ("source_files", ["library/api.pyi"]),
        ("regression", ["tests/test_missing.py::test_missing"]),
        ("regression", ["tests/test_api.py::-x"]),
        ("regression", []),
        ("number", True),
        ("failure", "  "),
        ("checks", [["sh", "-c", "true"]]),
        ("install", [["uv", "sync"]]),
        ("install", [["uv", "pip", "install", "pytest"]]),
        ("install", [["uv", "sync", "--frozen", "--directory", ".."]]),
    ],
)
def test_malformed_plan_is_refused(tmp_path, field, bad):
    with pytest.raises(GateError):
        write_plan(tmp_path, **{field: bad})


def test_fingerprint_changes_with_every_review_input(tmp_path):
    plan = write_plan(tmp_path)
    assert plan.frozen and plan.slug == "example-library-4"
    original = plan.fingerprint(b"proposal")
    assert original != plan.fingerprint(b"new proposal")
    (tmp_path / "requirements.txt").write_text("pytest\n")
    with pytest.raises(GateError, match="inputs changed"):
        plan.fingerprint(b"proposal")
    changed = Plan.read(tmp_path)
    prior = changed.fingerprint(b"proposal")
    assert prior != original
    (tmp_path / "repro.py").write_text("def test_other():\n    assert False\n")
    assert Plan.read(tmp_path).fingerprint(b"proposal") != prior
    with pytest.raises(GateError):
        changed.unchanged()


def read_suite(file: Path, content: str) -> Results:
    file.write_text("<testsuite>" + content + "</testsuite>")
    return Results.from_xml(file, "missing")


def test_pytest_requires_reproducible_match_and_exact_collection(tmp_path):
    path = tmp_path / "suite.xml"
    red = read_suite(path, '<testcase name="a"><failure message="missing"/></testcase>')
    red.require_red(1)
    green = read_suite(path, '<testcase name="a"/>')
    green.require_green(0, red)
    other = read_suite(path, '<testcase name="b"/>')
    with pytest.raises(GateError, match="changed test collection"):
        other.require_green(0, red)
    for fragment in ["<skipped/>", "<error/>", '<failure message="different"/>']:
        outcome = read_suite(path, f'<testcase name="a">{fragment}</testcase>')
        with pytest.raises(GateError):
            outcome.require_red(1)
        with pytest.raises(GateError):
            outcome.require_green(0)
    with pytest.raises(GateError):
        red.require_red(2)
    with pytest.raises(GateError):
        green.require_green(2)
    with pytest.raises(GateError):
        read_suite(path, "")
    with pytest.raises(GateError):
        read_suite(path, "<testcase/>")
    with pytest.raises(GateError):
        read_suite(path, "<unfinished>")


def test_only_object_addresses_are_normalized(tmp_path):
    def result(value):
        return read_suite(
            tmp_path / "suite.xml",
            f'<testcase name="a"><failure message="missing {value}"/></testcase>',
        )

    assert result("object at 0xabcd&gt;") == result("object at 0x1234&gt;")
    assert result("expected 0xff") != result("expected 0xfa")


def test_critic_needs_compatibility_notes_and_bounded_scope(tmp_path):
    plan = write_plan(tmp_path)
    red = read_suite(
        tmp_path / "suite.xml", '<testcase name="a"><failure message="missing"/></testcase>'
    )
    green = read_suite(tmp_path / "suite.xml", '<testcase name="a"/>')
    card = tmp_path / "review.json"
    large = (plan.sources, 101, 0)
    verdict = review(plan, b"diff", card, large, red, green, green)
    assert not verdict.accepted and verdict.score == 60
    save_json(card, {"decision": "accept", "fingerprint": plan.fingerprint(b"diff")})
    verdict = review(plan, b"diff", card, (plan.sources, 1, 1), red, green, green)
    assert not verdict.accepted and "Missing review field compatibility" in verdict.reasons


def test_timeout_and_launch_error_are_recorded(tmp_path):
    trace = Trace(tmp_path / "run", 1)
    with pytest.raises(GateError, match="returned 124"):
        trace.command(
            "slow",
            [sys.executable, "-c", "import time; time.sleep(20)"],
            tmp_path,
            dict(os.environ),
        )
    assert trace.command("absent", [str(tmp_path / "no-command")], tmp_path, {}, check=False) == 127
    events = [json.loads(line) for line in trace.path.read_text().splitlines()]
    assert [e["returncode"] for e in events if e["phase"] == "finish"] == [124, 127]


def test_reporting_keeps_scope_and_detects_incomplete_runs(tmp_path):
    details = dict(
        url="https://github.com/a/b/issues/1",
        state="open",
        checked_at="now",
        updated_at="then",
        status="deferred",
        reason="unknown",
        score=0,
        pr_check="unknown",
        open_prs=[],
        body="scratch",
    )
    raw = dict(run="test", finished_at="now", searches={}, issues=[details])
    assert "body" not in snapshot(raw)["issues"][0]
    with pytest.raises(GateError):
        snapshot(raw | {"issues": [details, details]})
    with pytest.raises(GateError):
        snapshot(raw | {"errors": [{"error": "bad response"}]})
    with pytest.raises(GateError, match="No experiments"):
        report(raw, tmp_path, tmp_path)
    (tmp_path / "run").mkdir()
    (tmp_path / "run/trajectory.jsonl").touch()
    with pytest.raises(GateError, match="Incomplete"):
        report(raw, tmp_path, tmp_path)
    save_json(tmp_path / "run/result.json", {"case": ".."})
    with pytest.raises(GateError, match="Invalid"):
        report(raw, tmp_path, tmp_path)
    assert object_at(tmp_path / "run/result.json")["case"] == ".."
