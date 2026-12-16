"""Phase 3 check: the investigator (evidence + grounded explanation + status).

Run from the project root:  python check_security_step3.py
Parts A and C use a FAKE LLM, so they are deterministic and use no API quota.
Part B calls the real LLM only if GROQ_API_KEY is set (one request).
"""
import os
import re
import sys
import tempfile
import traceback
from pathlib import Path

FAILURES = []


def check(label, fn):
    try:
        fn()
        print(f"  PASS  {label}")
    except Exception:
        FAILURES.append(label)
        print(f"  FAIL  {label}")
        traceback.print_exc()


SOURCE = '''import subprocess


def entry(cmd):
    return handler(cmd)


def handler(cmd):
    return run(cmd)


def run(cmd):
    subprocess.call(cmd, shell=True)  # MARK_RUN


def lone():
    return eval("1+1")  # MARK_LONE


PASSWORD = "hunter2"  # MARK_SECRET
'''


def line_of(marker):
    for i, line in enumerate(SOURCE.splitlines(), start=1):
        if marker in line:
            return i
    raise AssertionError(marker)


class LocalSource:
    def clone(self, url):
        return url


class FakeLLM:
    """Deterministic stand-in. Reads node ids out of the prompt the same way
    a real model would: the FLAGGED CODE block and the other blocks."""

    def __init__(self, mode):
        self.mode, self.calls, self.prompt = mode, 0, ""

    def complete(self, prompt):
        self.calls += 1
        self.prompt = prompt
        flagged = int(re.search(r"\[node_id=(\d+)\][^\n]*\nrole: FLAGGED CODE", prompt).group(1))
        others = [int(x) for x in re.findall(r"\[node_id=(\d+)\]", prompt) if int(x) != flagged]
        if self.mode == "good":
            reach = others[0] if others else flagged
            return ('[{"text": "flagged", "node_ids": [%d]}, '
                    '{"text": "reach", "node_ids": [%d]}]' % (flagged, reach))
        if self.mode == "others_only":
            return '[{"text": "x", "node_ids": [%d]}]' % others[0]
        if self.mode == "invented":
            return '[{"text": "x", "node_ids": [99999]}]'
        if self.mode == "empty":
            return "[]"
        if self.mode == "garbage":
            return "I think it is bad"
        raise RuntimeError("429 rate limit")


def build(tmp):
    from adapters.parsing.python_parser import PythonParser
    from adapters.storage.sqlite_store import SqliteGraphStore
    from core.graph.graph_builder import GraphBuilder
    from core.security.models import Level, RawFinding
    from core.security.scan_service import scan_and_map

    root = Path(tmp) / "demo_project"
    root.mkdir()
    (root / "vuln.py").write_text(SOURCE)
    store = SqliteGraphStore(str(Path(tmp) / "graph.db"))
    repo_id = GraphBuilder(LocalSource(), PythonParser(), store).index_repo(str(root))

    def raw(rule, cat, path, line):
        return RawFinding("bandit", rule, cat, rule, "scanner says so", Level.HIGH,
                          Level.HIGH, path, line, line, 78, "code")

    class Fake:
        def scan(self, p):
            return [raw("B602", "command_injection", "vuln.py", line_of("MARK_RUN")),
                    raw("B307", "unsafe_code_execution", "vuln.py", line_of("MARK_LONE")),
                    raw("B105", "hardcoded_secrets", "vuln.py", line_of("MARK_SECRET")),
                    raw("B999", "other", "ghost.py", 1)]

    scan_and_map(store, Fake(), repo_id, str(root))
    by_rule = {f.rule_id: f.id for f in store.list_findings(repo_id)}
    return root, store, repo_id, by_rule


def part_a():
    from core.agent.investigator import Investigator, STATUS_NEEDS_MORE, STATUS_POTENTIAL

    with tempfile.TemporaryDirectory() as tmp:
        root, store, repo_id, ids = build(tmp)

        def run(mode, rule):
            llm = FakeLLM(mode)
            return Investigator(store, llm).investigate(ids[rule]), llm

        res, llm = run("good", "B602")

        def status_potential():
            assert res["status"] == STATUS_POTENTIAL, res["status_reason"]

        def never_confirmed():
            assert "confirm" not in res["status"]

        def callers_found():
            assert [c["name"] for c in res["evidence"]["callers"]] == ["handler"], res["evidence"]["callers"]

        def entry_chain():
            paths = res["evidence"]["entry_paths"]
            assert paths and [n["name"] for n in paths[0]] == ["entry", "handler", "run"], paths
            assert "entry -> handler -> run" in res["evidence"]["reachability"]["summary"]

        def label_honest():
            assert "not data-flow" in res["evidence"]["reachability"]["label"]

        def prompt_has_marked_line():
            p = llm.prompt
            assert "FLAGGED CODE" in p and ">>" in p and "subprocess.call" in p
            assert "CALLER of run" in p and "ENTRY CHAIN" in p
            assert "Never say it is confirmed" in p

        def citations_hydrated():
            for chunk in res["explanation"]:
                for nid in chunk["node_ids"]:
                    n = res["nodes"][str(nid)]
                    assert n["source_text"] and n["file_path"] == "vuln.py"

        check("A1 grounded explanation -> potential_issue", status_potential)
        check("A2 status is never 'confirmed'", never_confirmed)
        check("A3 callers found (handler)", callers_found)
        check("A4 entry chain entry -> handler -> run", entry_chain)
        check("A5 reachability labelled as not data-flow", label_honest)
        check("A6 prompt: flagged line marked, roles present", prompt_has_marked_line)
        check("A7 cited nodes hydrated with source", citations_hydrated)

        for mode, label in [("others_only", "A8 explanation not citing flagged code"),
                            ("invented", "A9 invented node id dropped"),
                            ("empty", "A10 LLM says []"),
                            ("garbage", "A11 LLM returns non-JSON"),
                            ("boom", "A12 LLM raises (rate limit)")]:
            def f(mode=mode):
                r, _ = run(mode, "B602")
                assert r["status"] == STATUS_NEEDS_MORE, (r["status"], r["status_reason"])
                assert r["evidence"]["callers"], "evidence must survive LLM failure"
                if mode == "invented":
                    assert r["explanation"] == []
                if mode == "boom":
                    assert "unavailable" in r["status_reason"]
            check(label + " -> needs_further_investigation", f)

        def unmapped_no_llm():
            r, l = run("good", "B999")
            assert r["status"] == STATUS_NEEDS_MORE and l.calls == 0 and r["evidence"]["node"] is None

        def module_level():
            r, _ = run("good", "B105")
            assert r["status"] == STATUS_POTENTIAL
            assert "Module-level" in r["evidence"]["reachability"]["summary"]

        def no_callers():
            r, _ = run("good", "B307")
            assert "No callers found" in r["evidence"]["reachability"]["summary"]
            assert r["evidence"]["entry_paths"] == []

        def unknown_id():
            try:
                Investigator(store, FakeLLM("good")).investigate(99999)
            except LookupError:
                return
            raise AssertionError("expected LookupError")

        check("A13 unmapped finding: no LLM call, needs_further_investigation", unmapped_no_llm)
        check("A14 module-level finding handled", module_level)
        check("A15 function with no callers says so", no_callers)
        check("A16 unknown finding id -> LookupError", unknown_id)


def part_b():
    if not os.getenv("GROQ_API_KEY"):
        print("  SKIP  B (set GROQ_API_KEY to run one real LLM request)")
        return
    from adapters.llm.groq_provider import GroqProvider
    from core.agent.investigator import Investigator

    with tempfile.TemporaryDirectory() as tmp:
        root, store, repo_id, ids = build(tmp)
        res = Investigator(store, GroqProvider()).investigate(ids["B602"])
        print("      status:", res["status"], "-", res["status_reason"])
        print("      reachability:", res["evidence"]["reachability"]["summary"])
        for c in res["explanation"]:
            print("      -", c["text"], c["node_ids"])

        def valid():
            assert res["status"] in ("potential_issue", "needs_further_investigation")
            for c in res["explanation"]:
                assert all(str(i) in res["nodes"] for i in c["node_ids"])
        check("B1 real LLM: valid status, every citation resolves (read the text above)", valid)


def part_c():
    try:
        from fastapi.testclient import TestClient
    except Exception:
        print("  SKIP  C (pip install httpx)")
        return
    import api.app as appmod

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "demo_project"
        root.mkdir()
        (root / "vuln.py").write_text(SOURCE)
        url = str(root)
        appmod.scanner = LocalSource()
        appmod._DB_ROOT = Path(tmp) / "dbs"
        appmod._llm_provider = FakeLLM("good")
        client = TestClient(appmod.app)

        check("C1 /investigate before /index -> 404", lambda: _a(
            client.post("/investigate", json={"url": url, "finding_id": 1}).status_code == 404))
        client.post("/index", json={"url": url})
        client.post("/scan", json={"url": url})
        items = client.post("/findings", json={"url": url}).json()["findings"]
        target = next(f for f in items if f["node"] and f["node"]["name"] == "run"
                      and f["category"] == "command_injection")

        check("C2 unknown finding -> 404", lambda: _a(
            client.post("/investigate", json={"url": url, "finding_id": 99999}).status_code == 404))
        r = client.post("/investigate", json={"url": url, "finding_id": target["id"]})
        body = r.json() if r.status_code == 200 else {}
        check("C3 /investigate ok with status, evidence, explanation, nodes", lambda: _a(
            r.status_code == 200 and body["status"] == "potential_issue"
            and body["evidence"]["entry_paths"] and body["explanation"] and body["nodes"], r.text))


def _a(cond, msg=""):
    assert cond, msg


if __name__ == "__main__":
    print("A. investigator (fake LLM)")
    part_a()
    print("B. real LLM (optional)")
    part_b()
    print("C. endpoint")
    part_c()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: {FAILURES}")
        sys.exit(1)
    print("All Phase 3 checks passed.")