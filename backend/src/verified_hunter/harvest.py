"""Read public issue reports and rank ordinary, locally testable behavior bugs."""

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

DEFAULT_REPOS = (
    "encode/httpx",
    "pydantic/pydantic-ai",
    "567-labs/instructor",
    "Textualize/rich",
    "pypa/packaging",
)
REPO = re.compile(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+")
PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)\b")
SCRIPT = re.compile(r'<script\b[^>]*\btype="application/json"[^>]*>(.*?)</script>', re.S)
SECURITY = re.compile(
    r"\b(?:security|advisory|CVE-\d+|exploit|vulnerabilit\w*|denial.of.service|"
    r"credential leak|path traversal|bypass(?:es)?|injection|smuggling|untrusted|"
    r"symlink|containment|exfiltrat\w*|unsafe deseriali\w*|ReDoS|XSS|SSRF|sandbox escape|"
    r"privilege escalation|permission checks?|credentials?|authentication|authorization|access control|"
    r"with_authority|symlinks?|unbounded memory|infinite loop)\b",
    re.I,
)
OFF_TOPIC = re.compile(
    r"\b(typo|doc(?:s|umentation|string)?|readme|wishlist|question|roadmap|feature request|"
    r"RFC|proposal|meta issue|benchmark|test coverage|test suite|refactor)\b|^\s*"
    r"(?:\[feature\]|feat:|perf:|CI:|add support|add (?:a |an )?|support for|"
    r"consider |allow |enable |improve |plans? |request:|could we|how (?:can|do|to))",
    re.I,
)
BUG = re.compile(
    r"\b(?:bug|incorrect|wrong|fails?|errors?|raises?|crash(?:es)?|broken|ignores?|"
    r"ignored|returns?|loses?|drops?|cannot|corrupt\w*|doesn.t|never|instead|"
    r"unexpected|inconsistent|skips?|missing|empty|regression|mismatch|undercounts|"
    r"outside|silently|overrid\w*|misplaces?|does not|cuts off|keeps|still inherits|"
    r"omits|leaves|exceeds|regardless|assertionerror|typeerror|valueerror|indexerror)\b",
    re.I,
)
HEAVY = re.compile(
    r"(?i)\b(?:kubernetes|spark cluster|multi[- ]gpu|distributed cluster|"
    r"(?:requires?|needs?) (?:an? )?(?:paid |live |real )?(?:API key|subscription|GPU cluster)|"
    r"requires? (?:a |an )?(?:running|live) (?:Redis|MongoDB|PostgreSQL|server)|"
    r"(?:OPENAI|ANTHROPIC|GEMINI|GOOGLE|AZURE_OPENAI|COHERE|XAI)_API_KEY)\b"
)


def utc_now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        except BaseException:
            tmp.unlink()
            raise
    os.replace(tmp, path)


class Source:
    """Only GET requests are made; response bodies never become runnable inputs."""

    def __init__(self, log_path):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def fetch(self, url):
        for attempt in range(2):
            record = {"at": utc_now(), "url": url, "method": "GET", "attempt": attempt + 1}
            try:
                req = Request(url, headers={"User-Agent": "oss-verified-hunter"})
                with urlopen(req, timeout=30) as response:
                    body = response.read(16_000_001)
                    if len(body) > 16_000_000:
                        raise ValueError("response exceeds 16 MB")
                    record.update(
                        status=response.status,
                        bytes=len(body),
                        sha256=hashlib.sha256(body).hexdigest(),
                    )
                    return body.decode("utf8")
            except (OSError, ValueError) as exc:
                record["error"] = str(exc)
                if isinstance(exc, HTTPError):
                    record["status"] = exc.code
                if attempt or isinstance(exc, (HTTPError, ValueError)):
                    raise
            finally:
                with self.lock, self.log_path.open("a", encoding="utf8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            time.sleep(1)


def payload(text, route):
    for script in SCRIPT.findall(text):
        try:
            data = json.loads(script)
        except ValueError:
            continue
        if not isinstance(data, dict) or not isinstance(data.get("payload"), dict):
            continue
        obj = data["payload"].get(route)
        if obj:
            return obj
    raise ValueError(f"GitHub did not return {route}")


def classify(title, body, labels):
    """The reason is stable for reporting; the score ranks reports, not fixes."""
    labels = [label.lower() for label in labels]
    if (
        SECURITY.search(title + "\n" + body)
        or re.search(r"\bapprovals?\b", title, re.I)
        or any(SECURITY.search(s) for s in labels)
    ):
        return 0, "outside_functional_scope"
    if OFF_TOPIC.search(title) or any(
        s in {"documentation", "enhancement", "question", "feature request"} for s in labels
    ):
        return 0, "docs_feature_or_discussion"
    if HEAVY.search(title + "\n" + body):
        return 0, "external_environment"
    if not (BUG.search(title) or any("bug" in s for s in labels)):
        return 0, "no_clear_defect"
    snippet = bool(re.search(r"```(?:python|py|pycon)?\s*\n[^\n]*\S|^>>> ", body, re.M | re.I))
    example = bool(
        re.search(r"\bimport [\w.]+|\bfrom [\w.]+ import|\bassert |\w+\([^\n)]*\)", body)
    )
    traceback = bool(re.search(r"Traceback \(most recent call last\)|\b\w+Error:", body))
    if not (snippet and example or example and traceback):
        return 0, "insufficient_reproduction_clues"
    expected = bool(re.search(r"\bexpected\b|\bshould\b|\bassert ", body, re.I))
    return 40 + 20 * snippet + 15 * expected + 10 * traceback + 5 * bool(labels), "local_example"


def timeline_events(issue):
    """Return visible events and a completeness flag for both GitHub issue layouts."""
    if "timelineItems" in issue:
        timeline = issue["timelineItems"]
        info = timeline["pageInfo"]
        return [edge["node"] for edge in timeline["edges"]], (
            not info["hasNextPage"]
            and not info["hasPreviousPage"]
            and len(timeline["edges"]) == timeline["totalCount"]
        )
    conversation = issue["conversation"]
    activity = conversation["activity"]
    events = [entry["comment"] for entry in conversation["entries"] if entry["comment"]]
    events.extend(activity["rows"])
    complete = (
        conversation["complete"]
        and conversation["reason"] == "exhausted"
        and not conversation["commentContinuation"]
        and not conversation["activityContinuation"]
        and not conversation["withheldItemTypes"]
        and activity["exhausted"]
        and not activity["subjects"]
    )
    return events, complete


def issue_links(issue, repo, fetch):
    """Check public development links, cross references, and PRs mentioned in prose."""
    urls = {}
    texts = [issue.get("body") or ""]
    for field in ("linkedPullRequests", "closedByPullRequestsReferences"):
        for node in issue[field]["nodes"]:
            urls[node["url"]] = node["state"]
    events, complete = timeline_events(issue)
    for event in events:
        kind = event.get("__typename") or event.get("typename")
        if not kind:
            raise ValueError("unavailable timeline event")
        if kind == "CrossReferencedEvent":
            source = event.get("source") or {}
            if source.get("__typename") == "PullRequest":
                urls[source["url"]] = source["state"]
            elif source.get("__typename") != "Issue":
                raise ValueError("unavailable cross-reference source")
        if kind == "IssueComment":
            texts.append(event.get("body") or "")
    if any(state == "OPEN" for state in urls.values()):
        return urls
    if not complete:
        raise ValueError("incomplete public timeline")
    for content in texts:
        mentions = {
            f"https://github.com/{slug}/pull/{number}" for slug, number in PR_URL.findall(content)
        }
        for line in content.splitlines():
            if re.search(r"\bPR\b|pull request", line, re.I):
                mentions.update(
                    f"https://github.com/{repo}/pull/{n}"
                    for n in re.findall(r"(?<![\w/])#(\d+)\b", line)
                )
        for url in sorted(mentions - urls.keys()):
            pr = payload(fetch(url), "pullRequestsLayoutRoute")["pullRequest"]
            urls[url] = pr["state"]
    if any(state not in {"OPEN", "MERGED", "CLOSED"} for state in urls.values()):
        raise ValueError("unknown pull request state")
    return urls


def evaluate(item, repo, fetch):
    title, body = item["title"], item.get("body") or ""
    labels = [label["name"] for label in item.get("labels", [])]
    number = int(item["number"])
    url = f"https://github.com/{repo}/issues/{number}"
    score, reason = classify(title, body, labels)
    row = dict(
        repo=repo,
        number=number,
        url=url,
        title=title,
        labels=labels,
        state=item["state"],
        updated_at=item["updated_at"],
        checked_at=utc_now(),
        score=score,
        reason=reason,
        status="excluded",
        pr_check="not_required",
        open_prs=[],
    )
    if item["state"] != "open" or "pull_request" in item:
        row["reason"] = "not_an_open_issue"
        return row
    if not score:
        return row
    try:
        issue = payload(fetch(url), "issueViewerRoute")["data"]["repository"]["issue"]
        if (
            int(issue["number"]) != number
            or issue["url"].lower() != url.lower()
            or issue["__isIssueOrPullRequest"] != "Issue"
        ):
            raise ValueError("issue identity mismatch")
        row["state"] = issue["state"].lower()
        if row["state"] != "open":
            row["reason"] = "no_longer_open"
            return row
        row["title"] = issue["title"]
        row["labels"] = [edge["node"]["name"] for edge in issue["labels"]["edges"]]
        row["updated_at"] = issue["updatedAt"]
        row["score"], row["reason"] = classify(issue["title"], issue["body"] or "", row["labels"])
        if not row["score"]:
            return row
        links = issue_links(issue, repo, fetch)
        row["open_prs"] = sorted(url for url, state in links.items() if state == "OPEN")
        row["checked_prs"] = dict(sorted(links.items()))
        row["pr_check"] = "verified"
        if row["open_prs"]:
            row["reason"] = "linked_open_pr"
        else:
            row["status"] = "eligible"
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        row.update(
            status="deferred",
            pr_check="unknown",
            reason="unverified_issue_or_links",
            lookup_error=str(exc),
        )
    return row


def checked_repo(repo: str) -> str:
    if not REPO.fullmatch(repo) or any(part in {".", ".."} for part in repo.split("/")):
        raise ValueError("expected owner/repo")
    return repo


def inspect_issue(url, fetch):
    """Re-evaluate a supplied report with the same filters as a fresh search."""
    match = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)/issues/([1-9][0-9]*)", url)
    if not match:
        raise ValueError("expected a public GitHub issue URL")
    repo = checked_repo(match[1])
    html = fetch(url)
    issue = payload(html, "issueViewerRoute")["data"]["repository"]["issue"]
    if issue["url"].lower() != url.lower() or int(issue["number"]) != int(match[2]):
        raise ValueError("issue identity mismatch")
    item = {
        "number": issue["number"],
        "title": issue["title"],
        "body": issue["body"],
        "state": issue["state"].lower(),
        "updated_at": issue["updatedAt"],
        "labels": [edge["node"] for edge in issue["labels"]["edges"]],
    }
    return evaluate(item, repo, lambda target: html if target == url else fetch(target))


def harvest(repos, limit, output, *, include=()):
    if not (1 <= limit <= 100):
        raise ValueError("--limit must be between 1 and 100 per repository")
    repos = list(dict.fromkeys(checked_repo(repo) for repo in repos))
    history = output.parent / "harvest"
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
    source = Source(history / f"{run}.requests.jsonl")
    rows: list[dict] = []
    errors, searches = [], {}
    for repo in repos:
        query = f"repo:{repo} is:issue is:open"
        if repo.lower() == "pydantic/pydantic-ai":
            query += " label:bug"
        url = "https://api.github.com/search/issues?" + urlencode(
            dict(q=query, sort="created", order="desc", per_page=limit)
        )
        searches[repo] = url
        try:
            result = json.loads(source.fetch(url))
            if result.get("incomplete_results"):
                raise ValueError("GitHub search result is incomplete")
            items = result["items"]
            with ThreadPoolExecutor(max_workers=3) as pool:
                rows.extend(
                    pool.map(lambda item, owner=repo: evaluate(item, owner, source.fetch), items)
                )
        except (OSError, ValueError, KeyError) as exc:
            errors.append({"repo": repo, "error": str(exc), "url": url})
    seen = {row["url"].lower() for row in rows}
    for url in include:
        if url.lower() in seen:
            continue
        seen.add(url.lower())
        try:
            rows.append(inspect_issue(url, source.fetch))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            errors.append({"error": str(exc), "url": url})
    rows.sort(
        key=lambda row: (row["status"] != "eligible", -row["score"], row["repo"], -row["number"])
    )
    result = dict(
        schema_version=1,
        run=run,
        finished_at=utc_now(),
        searches=searches,
        source_log=f"harvest/{run}.requests.jsonl",
        errors=errors,
        issues=rows,
    )
    save_json(history / f"{run}.json", result)
    save_json(output, result)
    return result
