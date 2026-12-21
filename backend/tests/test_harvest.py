import hashlib
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from verified_hunter.harvest import (
    Source,
    classify,
    evaluate,
    harvest,
    inspect_issue,
    issue_links,
    payload,
    save_json,
)

URL = "https://github.com/example/package/issues/7"


def report():
    return {
        "title": "Formatting empty lists returns the wrong text",
        "number": 7,
        "body": "Expected an empty string.\n```python\nfrom example import render\nassert render([]) == ''\n```",
        "labels": [],
        "state": "open",
        "updated_at": "2025-01-01T00:00:00Z",
    }


def detail():
    item = report()
    return {
        **item,
        "__isIssueOrPullRequest": "Issue",
        "url": URL,
        "state": "OPEN",
        "updatedAt": item["updated_at"],
        "labels": {"edges": []},
        "linkedPullRequests": {"nodes": []},
        "closedByPullRequestsReferences": {"nodes": []},
        "timelineItems": {
            "totalCount": 0,
            "edges": [],
            "pageInfo": {"hasNextPage": False, "hasPreviousPage": False},
        },
    }


def html(route, obj):
    return '<script type="application/json">' + json.dumps({"payload": {route: obj}}) + "</script>"


def page(issue):
    return html("issueViewerRoute", {"data": {"repository": {"issue": issue}}})


def event(issue, node):
    timeline = issue["timelineItems"]
    timeline["edges"].append({"node": node})
    timeline["totalCount"] += 1


class HarvesterTests(unittest.TestCase):
    def test_current_conversation_layout(self):
        issue = detail()
        del issue["timelineItems"]
        issue["conversation"] = {
            "complete": True,
            "reason": "exhausted",
            "withheldItemTypes": [],
            "commentContinuation": None,
            "activityContinuation": None,
            "entries": [{"comment": {"__typename": "IssueComment", "body": "Tested locally"}}],
            "activity": {"exhausted": True, "rows": [], "subjects": []},
        }
        self.assertEqual(inspect_issue(URL, {URL: page(issue)}.__getitem__)["status"], "eligible")
        issue["conversation"]["withheldItemTypes"] = ["IssueComment"]
        self.assertEqual(inspect_issue(URL, {URL: page(issue)}.__getitem__)["status"], "deferred")
        for address in ("https://example.org/issues/7", "https://github.com/../repo/issues/7"):
            with self.assertRaises(ValueError):
                inspect_issue(address, {}.__getitem__)

    def test_skip_unrelated_json_scripts(self):
        prefix = '<script type="application/json">[]</script><script type="application/json">bad</script>'
        self.assertEqual(payload(prefix + html("test", {"active": True}), "test"), {"active": True})

    def test_request_log_records_real_get_and_http_failure(self):
        class FixturePage(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == "/issue" else 404)
                self.end_headers()
                self.wfile.write(b"example")

            def log_message(self, *args):
                pass

        with (
            HTTPServer(("127.0.0.1", 0), FixturePage) as server,
            tempfile.TemporaryDirectory() as temp,
        ):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                path = Path(temp) / "requests.jsonl"
                source = Source(path)
                host = f"http://127.0.0.1:{server.server_port}"
                self.assertEqual(source.fetch(host + "/issue"), "example")
                with self.assertRaises(OSError):
                    source.fetch(host + "/missing")
                records = [json.loads(line) for line in path.read_text().splitlines()]
                self.assertEqual([row["method"] for row in records], ["GET", "GET"])
                self.assertEqual([row["status"] for row in records], [200, 404])
                self.assertEqual(records[0]["sha256"], hashlib.sha256(b"example").hexdigest())
                self.assertIn("404", records[1]["error"])
            finally:
                server.shutdown()
                thread.join()

    def test_policy_precedes_scoring(self):
        body = report()["body"]
        for title, description, expect in [
            ("Typo in help", body, "docs_feature_or_discussion"),
            ("Add support for async", body, "docs_feature_or_discussion"),
            ("Parse error", body + " Requires an API key", "external_environment"),
            ("Parse error", body + " Requires a GPU cluster", "external_environment"),
            ("Parse error", body + " Security advisory", "outside_functional_scope"),
            ("Parse error", "Help!", "insufficient_reproduction_clues"),
        ]:
            with self.subTest(title=title, description=description):
                self.assertEqual(classify(title, description, []), (0, expect))
        self.assertEqual(classify("Parse error", body, ["enhancement"])[0], 0)
        self.assertGreater(classify(report()["title"], body, ["bug"])[0], 0)
        self.assertGreater(
            classify(report()["title"], body + " Awaiting PR approval.", ["bug"])[0], 0
        )

    def test_only_current_open_issue_is_eligible(self):
        issue = detail()
        row = evaluate(report(), "example/package", lambda _, issue=issue: page(issue))
        self.assertEqual((row["status"], row["pr_check"]), ("eligible", "verified"))
        issue["state"] = "CLOSED"
        self.assertEqual(
            evaluate(report(), "example/package", lambda _, issue=issue: page(issue))["reason"],
            "no_longer_open",
        )
        issue["url"] += "1"
        self.assertEqual(
            evaluate(report(), "example/package", lambda _, issue=issue: page(issue))["status"],
            "deferred",
        )

    def test_missing_link_data_or_partial_timeline_is_deferred(self):
        for change in ["missing", "truncated", "count"]:
            with self.subTest(change=change):
                issue = detail()
                if change == "missing":
                    issue.pop("linkedPullRequests")
                elif change == "truncated":
                    issue["timelineItems"]["pageInfo"]["hasPreviousPage"] = True
                else:
                    issue["timelineItems"]["totalCount"] += 1
                row = evaluate(report(), "example/package", lambda _, issue=issue: page(issue))
                self.assertEqual((row["status"], row["pr_check"]), ("deferred", "unknown"))
                self.assertIn("lookup_error", row)

    def test_open_pr_in_sidebar_or_cross_reference_blocks(self):
        for where in ("closedByPullRequestsReferences", "linkedPullRequests", "timelineItems"):
            with self.subTest(where=where):
                issue = detail()
                pr = {
                    "__typename": "PullRequest",
                    "url": "https://github.com/fork/package/pull/2",
                    "state": "OPEN",
                }
                if where == "timelineItems":
                    event(issue, {"__typename": "CrossReferencedEvent", "source": pr})
                else:
                    issue[where]["nodes"] = [pr]
                row = evaluate(report(), "example/package", lambda _, issue=issue: page(issue))
                self.assertEqual(row["reason"], "linked_open_pr")
                self.assertEqual(row["open_prs"], [pr["url"]])

    def test_comment_reference_resolves_pr_state(self):
        issue = detail()
        event(issue, {"__typename": "IssueComment", "body": "I made a PR for this: #21"})
        url = "https://github.com/example/package/pull/21"
        for state in ["CLOSED", "OPEN"]:
            sources = {
                URL: page(issue),
                url: html("pullRequestsLayoutRoute", {"pullRequest": {"state": state}}),
            }
            row = evaluate(report(), "example/package", sources.__getitem__)
            self.assertEqual(row["checked_prs"], {url: state})
            self.assertEqual(row["status"], "eligible" if state == "CLOSED" else "excluded")

    def test_failed_lookup_never_qualifies(self):
        for text in ["", "<html></html>", html("issueViewerRoute", {})]:
            self.assertEqual(
                evaluate(report(), "example/package", lambda _, text=text: text)["status"],
                "deferred",
            )
        row = evaluate(report(), "example/package", {}.__getitem__)
        self.assertEqual(row["status"], "deferred")

    def test_stale_body_rechecked(self):
        issue = detail()
        issue["body"] = "No example available"
        row = evaluate(report(), "example/package", lambda _, issue=issue: page(issue))
        self.assertEqual((row["score"], row["reason"]), (0, "insufficient_reproduction_clues"))

    def test_inputs_and_snapshot_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "result.json"
            with self.assertRaises(ValueError):
                harvest(["https://example.org"], 1, path)
            with self.assertRaises(ValueError):
                harvest(["owner/name"], 101, path)
            save_json(path, {"previous": True})
            save_json(path, {"updated": True})
            self.assertEqual(json.loads(path.read_text()), {"updated": True})
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_unknown_pr_state_is_an_error(self):
        issue = detail()
        issue["linkedPullRequests"]["nodes"] = [
            {"url": "https://github.com/o/n/pull/2", "state": "UNAVAILABLE"}
        ]
        with self.assertRaises(ValueError):
            issue_links(issue, "example/package", {}.__getitem__)
        with self.assertRaises(ValueError):
            payload("unavailable", "issueViewerRoute")


if __name__ == "__main__":
    unittest.main()
