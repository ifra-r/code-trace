"""Phase 2 check: findings mapped onto graph nodes + /scan and /findings.

Run from the project root:  python check_security_step2.py
Needs: pip install bandit httpx   (httpx is only for part C; it is skipped
without it).

A  builds a tiny project, indexes it, maps scanner findings onto graph nodes
   (uses a fake scanner, so it tests the MAPPING, not Bandit)
B  same project with real Bandit
C  the HTTP endpoints, through FastAPI's TestClient (no server needed)
"""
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


SOURCE = '''import subprocess, pickle, hashlib

PASSWORD = "hunter2"  # MARK_SECRET


def run(cmd):
    subprocess.call(cmd, shell=True)  # MARK_RUN


class Handler:
    def load(self, blob):
        return pickle.loads(blob)  # MARK_LOAD

    def digest(self, data):
        def inner():
            return hashlib.md5(data).hexdigest()  # MARK_INNER
        return inner()


def calc(expr):
    return eval(expr)  # MARK_CALC
'''


def line_of(marker):
    for i, line in enumerate(SOURCE.splitlines(), start=1):
        if marker in line:
            return i
    raise AssertionError(marker)


class LocalSource:
    """RepoSource stand-in: the 'url' is just a local folder path."""

    def clone(self, url):
        return url


def make_project(tmp):
    root = Path(tmp) / "demo_project"
    root.mkdir()
    (root / "vuln.py").write_text(SOURCE)
    return root


def index(root, db_path):
    from adapters.parsing.python_parser import PythonParser
    from adapters.storage.sqlite_store import SqliteGraphStore
    from core.graph.graph_builder import GraphBuilder

    store = SqliteGraphStore(str(db_path))
    repo_id = GraphBuilder(LocalSource(), PythonParser(), store).index_repo(str(root))
    return store, repo_id


# ---------------------------------------------------------------- A
def part_a():
    from core.graph.models import NodeType
    from core.security.models import Level, RawFinding
    from core.security.scan_service import scan_and_map

    def raw(rule, cat, path, line):
        return RawFinding("bandit", rule, cat, rule, "d", Level.HIGH, Level.HIGH,
                          path, line, line)

    class FakeScanner:
        def scan(self, repo_path):
            return [
                raw("B602", "command_injection", "vuln.py", line_of("MARK_RUN")),
                raw("B301", "unsafe_deserialization", "vuln.py", line_of("MARK_LOAD")),
                raw("B324", "insecure_crypto", "vuln.py", line_of("MARK_INNER")),
                raw("B307", "unsafe_code_execution", "vuln.py", line_of("MARK_CALC")),
                raw("B105", "hardcoded_secrets", "vuln.py", line_of("MARK_SECRET")),
                raw("B999", "other", "ghost.py", 1),  # file not in the graph
            ]

    with tempfile.TemporaryDirectory() as tmp:
        root = make_project(tmp)
        store, repo_id = index(root, Path(tmp) / "graph.db")
        summary = scan_and_map(store, FakeScanner(), repo_id, str(root))

        def node_for(rule):
            f = next(x for x in store.list_findings(repo_id) if x.rule_id == rule)
            return f, (store.get_node(f.node_id) if f.node_id else None)

        def summary_counts():
            assert summary["total"] == 6, summary
            assert summary["mapped"] == 5 and summary["unmapped"] == 1, summary

        def run_maps_to_function():
            _, n = node_for("B602")
            assert n is not None and n.name == "run", n

        def method_maps_to_method():
            _, n = node_for("B301")
            assert n is not None and n.name == "load" and n.type == NodeType.METHOD, n

        def nested_maps_to_innermost():
            _, n = node_for("B324")
            assert n is not None and n.name == "inner", (
                f"expected innermost 'inner', got {n and n.name}")

        def calc_maps_to_function():
            _, n = node_for("B307")
            assert n is not None and n.name == "calc", n

        def module_level_maps_to_file():
            _, n = node_for("B105")
            assert n is not None and n.type == NodeType.FILE, n

        def unknown_file_unmapped_but_stored():
            f, n = node_for("B999")
            assert n is None and f.node_id is None

        def rescan_replaces():
            scan_and_map(store, FakeScanner(), repo_id, str(root))
            assert len(store.list_findings(repo_id)) == 6, "re-scan duplicated findings"

        def scanner_failure_keeps_old():
            class Boom:
                def scan(self, p):
                    raise RuntimeError("boom")
            try:
                scan_and_map(store, Boom(), repo_id, str(root))
            except RuntimeError:
                pass
            assert len(store.list_findings(repo_id)) == 6

        check("A1 summary counts (5 mapped, 1 unmapped)", summary_counts)
        check("A2 shell=True line -> function run", run_maps_to_function)
        check("A3 pickle line -> method Handler.load", method_maps_to_method)
        check("A4 nested md5 line -> innermost 'inner' (not digest)", nested_maps_to_innermost)
        check("A5 eval line -> function calc", calc_maps_to_function)
        check("A6 module-level password -> FILE node", module_level_maps_to_file)
        check("A7 finding in unknown file kept, node_id None", unknown_file_unmapped_but_stored)
        check("A8 re-scan replaces, no duplicates", rescan_replaces)
        check("A9 scanner failure keeps previous findings", scanner_failure_keeps_old)


# ---------------------------------------------------------------- B
def part_b():
    from adapters.security.bandit_scanner import BanditScanner
    from core.graph.models import NodeType
    from core.security.scan_service import scan_and_map

    with tempfile.TemporaryDirectory() as tmp:
        root = make_project(tmp)
        store, repo_id = index(root, Path(tmp) / "graph.db")
        try:
            summary = scan_and_map(store, BanditScanner(), repo_id, str(root))
        except RuntimeError as exc:
            check("B0 bandit ran", lambda: (_ for _ in ()).throw(AssertionError(str(exc))))
            return
        print("      summary:", summary)

        def finding_in(category, name=None, ntype=None):
            for f in store.list_findings(repo_id, category=category):
                n = store.get_node(f.node_id) if f.node_id else None
                if n and (name is None or n.name == name) and (ntype is None or n.type == ntype):
                    return True
            return False

        check("B1 command_injection inside run()",
              lambda: _assert(finding_in("command_injection", "run")))
        check("B2 unsafe_code_execution inside calc()",
              lambda: _assert(finding_in("unsafe_code_execution", "calc")))
        check("B3 unsafe_deserialization inside load()",
              lambda: _assert(finding_in("unsafe_deserialization", "load")))
        check("B4 insecure_crypto inside inner()",
              lambda: _assert(finding_in("insecure_crypto", "inner")))
        check("B5 hardcoded_secrets on the FILE node",
              lambda: _assert(finding_in("hardcoded_secrets", ntype=NodeType.FILE)))
        check("B6 every finding mapped (single known file)",
              lambda: _assert(summary["unmapped"] == 0, summary))


def _assert(cond, msg=""):
    assert cond, msg


# ---------------------------------------------------------------- C
def part_c():
    try:
        from fastapi.testclient import TestClient
    except Exception:
        print("  SKIP  C (pip install httpx to run the endpoint checks)")
        return

    import api.app as appmod

    with tempfile.TemporaryDirectory() as tmp:
        root = make_project(tmp)
        url = str(root)
        appmod.scanner = LocalSource()
        appmod._DB_ROOT = Path(tmp) / "dbs"
        client = TestClient(appmod.app)

        def scan_before_index_404():
            assert client.post("/scan", json={"url": url}).status_code == 404

        def findings_before_index_404():
            assert client.post("/findings", json={"url": url}).status_code == 404

        check("C1 /scan before /index -> 404", scan_before_index_404)
        check("C2 /findings before /index -> 404", findings_before_index_404)

        r = client.post("/index", json={"url": url})
        check("C3 /index ok", lambda: _assert(r.status_code == 200, r.text))

        r = client.post("/scan", json={"url": url})
        body = r.json() if r.status_code == 200 else {}
        print("      /scan ->", body or r.text)
        check("C4 /scan ok, found things, all mapped",
              lambda: _assert(r.status_code == 200 and body["total"] > 0
                              and body["unmapped"] == 0, r.text))

        r = client.post("/findings", json={"url": url})
        data = r.json() if r.status_code == 200 else {"findings": []}
        check("C5 /findings returns same count as /scan",
              lambda: _assert(data.get("count") == body.get("total"), r.text))
        check("C6 each finding carries its node (name/type/lines)",
              lambda: _assert(all(f["node"] and {"id", "name", "type"} <= set(f["node"])
                                  for f in data["findings"])))
        check("C7 sorted most severe first",
              lambda: _assert([f["severity"] for f in data["findings"]]
                              == sorted((f["severity"] for f in data["findings"]),
                                        key=lambda s: -["LOW", "MEDIUM", "HIGH"].index(s))))

        r = client.post("/findings", json={"url": url, "category": "command_injection"})
        check("C8 category filter",
              lambda: _assert(r.status_code == 200 and r.json()["count"] > 0 and
                              all(f["category"] == "command_injection"
                                  for f in r.json()["findings"]), r.text))
        r = client.post("/findings", json={"url": url, "min_severity": "HIGH"})
        check("C9 min_severity filter",
              lambda: _assert(r.status_code == 200 and
                              all(f["severity"] == "HIGH" for f in r.json()["findings"]), r.text))
        check("C10 bad category -> 400", lambda: _assert(
            client.post("/findings", json={"url": url, "category": "nope"}).status_code == 400))
        check("C11 bad severity -> 400", lambda: _assert(
            client.post("/findings", json={"url": url, "min_severity": "nope"}).status_code == 400))

        r2 = client.post("/scan", json={"url": url})
        r3 = client.post("/findings", json={"url": url})
        check("C12 second /scan replaces, count unchanged",
              lambda: _assert(r3.json()["count"] == data["count"], r3.text))


if __name__ == "__main__":
    print("A. mapping (fake scanner)")
    part_a()
    print("B. mapping (real Bandit)")
    part_b()
    print("C. endpoints")
    part_c()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: {FAILURES}")
        sys.exit(1)
    print("All Phase 2 checks passed.")