"""One process log per step and one append-only, machine-readable trace per run."""

import json
import os
import re
import signal
import subprocess
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .harvest import utc_now
from .plan import GateError, digest


@dataclass(frozen=True)
class Results:
    passed: int
    skipped: int
    failures: tuple[str, ...]
    errors: tuple[str, ...]
    collected: tuple[str, ...]
    matched: tuple[str, ...]
    signatures: tuple[str, ...]

    @classmethod
    def from_xml(cls, path: Path, signature: str = "") -> "Results":
        try:
            root = ElementTree.parse(path)
        except (OSError, ElementTree.ParseError) as exc:
            raise GateError(f"Missing or invalid test report {path.name}") from exc
        nodes, failures, errors, matched, signatures = [], [], [], [], []
        skipped = 0
        for case in root.iter("testcase"):
            if not case.get("name"):
                raise GateError("Missing test name in JUnit output")
            name = case.attrib.get("classname", "") + "::" + case.attrib["name"]
            nodes.append(name)
            failure = case.find("failure")
            if case.find("error") is not None:
                errors.append(name)
            elif failure is not None:
                failures.append(name)
                message = failure.get("message", "")
                # Object repr addresses vary from one interpreter process to another.
                stable = re.sub(r" at 0x[0-9a-fA-F]+>", " at <address>>", message)
                signatures.append(digest((name + "\n" + stable).encode()))
                if signature and signature in message:
                    matched.append(name)
            elif case.find("skipped") is not None:
                skipped += 1
        if not nodes:
            raise GateError("No test cases ran")
        passed = len(nodes) - len(errors) - len(failures) - skipped
        return cls(
            passed,
            skipped,
            tuple(sorted(failures)),
            tuple(sorted(errors)),
            tuple(sorted(nodes)),
            tuple(sorted(matched)),
            tuple(sorted(signatures)),
        )

    def summary(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if k != "collected"} | {
            "tests": len(self.collected)
        }

    def require_red(self, code: int) -> None:
        if code != 1 or self.errors or self.skipped or not self.matched:
            raise GateError("Baseline did not reproduce the expected failure cleanly")

    def require_green(self, code: int, baseline: "Results | None" = None) -> None:
        if code or self.failures or self.errors or self.skipped or not self.passed:
            raise GateError("Expected a nonempty, passing suite with no skips")
        if baseline and Counter(self.collected) != Counter(baseline.collected):
            raise GateError("The patched run changed test collection")


class Trace:
    def __init__(self, folder: Path, timeout: int = 300):
        self.folder = folder
        self.logs = folder / "logs"
        self.logs.mkdir(parents=True, exist_ok=False)
        self.path = folder / "trajectory.jsonl"
        self.timeout = timeout
        self.sequence = 0

    def event(self, phase: str, **details: Any) -> None:
        self.sequence += 1
        record = dict(sequence=self.sequence, at=utc_now(), phase=phase, **details)
        with self.path.open("a", encoding="utf8") as out:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            os.fsync(out.fileno())

    def command(
        self, step: str, args: list[str], cwd: Path, env: dict[str, str], *, check: bool = True
    ) -> int:
        log = self.logs / f"{step}.log"
        start = time.monotonic()
        self.event("start", step=step, argv=args, cwd=str(cwd))
        with log.open("xb") as stream:
            try:
                process = subprocess.Popen(
                    args,
                    cwd=cwd,
                    env=env,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                )
            except OSError as exc:
                stream.write(str(exc).encode())
                code = 127
            else:
                try:
                    code = process.wait(timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    if os.name == "posix":
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                    else:
                        process.kill()
                    process.wait()
                    stream.write(b"\nTime limit exceeded.\n")
                    code = 124
        self.event(
            "finish",
            step=step,
            returncode=code,
            seconds=round(time.monotonic() - start, 3),
            log=f"logs/{log.name}",
            sha256=digest(log.read_bytes()),
        )
        if code and check:
            raise GateError(f"{step} returned {code} (see logs/{log.name})")
        return code
