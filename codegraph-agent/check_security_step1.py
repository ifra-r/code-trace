"""Phase 1 check: Bandit adapter + findings table.

Run from the project root:  python check_security_step1.py
Part A tests the normalizer on hand-written Bandit JSON (no Bandit needed).
Part B runs real Bandit on a tiny vulnerable folder (needs: pip install bandit).
Part C round-trips findings through the SQLite store.
"""
import sys
import tempfile
from pathlib import Path

from adapters.security.bandit_scanner import BanditScanner
from adapters.storage.sqlite_store import SqliteGraphStore
from core.security.models import Level, RawFinding

failures = []


def check(name, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        failures.append(name)


# ---------- A. normalize() on fake Bandit output ----------
root = Path("/repo")
report = {"results": [
    {"test_id": "B602", "test_name": "subprocess_popen_with_shell_equals_true",
     "issue_text": "subprocess call with shell=True identified.",
     "issue_severity": "HIGH", "issue_confidence": "HIGH",
     "issue_cwe": {"id": 78}, "filename": "/repo/app/run.py",
     "line_number": 10, "line_range": [10, 11], "code": "subprocess.call(cmd, shell=True)\n"},
    {"test_id": "B105", "test_name": "hardcoded_password_string",
     "issue_text": "Possible hardcoded password", "issue_severity": "LOW",
     "issue_confidence": "MEDIUM", "issue_cwe": {"id": 259},
     "filename": "./cfg.py", "line_number": 3, "line_range": [3], "code": "PW='x'"},
    {"test_id": "B999", "test_name": "weird_rule", "issue_text": "?",
     "issue_severity": "BOGUS", "issue_confidence": "UNDEFINED",
     "filename": "x.py", "line_number": 1},
]}
f = BanditScanner.normalize(report, root)
check("A1 three findings", len(f) == 3)
check("A2 B602 -> command_injection", f[0].category == "command_injection")
check("A3 path made repo-relative", f[0].file_path == "app/run.py", f[0].file_path)
check("A4 './cfg.py' normalized", f[1].file_path == "cfg.py", f[1].file_path)
check("A5 line range kept", (f[0].start_line, f[0].end_line) == (10, 11))
check("A6 severity/confidence/cwe", f[0].severity == Level.HIGH and f[0].cwe == 78)
check("A7 B105 -> hardcoded_secrets", f[1].category == "hardcoded_secrets")
check("A8 unknown rule -> other, bad levels -> LOW",
      f[2].category == "other" and f[2].severity == Level.LOW and f[2].confidence == Level.LOW)
check("A9 title humanized", f[0].title.startswith("Subprocess popen"), f[0].title)

# ---------- B. real Bandit run ----------
VULN = '''import subprocess, pickle, hashlib

PASSWORD = "hunter2"

def run(cmd):
    subprocess.call(cmd, shell=True)

def calc(expr):
    return eval(expr)

def load(blob):
    return pickle.loads(blob)

def digest(data):
    return hashlib.md5(data).hexdigest()
'''
with tempfile.TemporaryDirectory() as tmp:
    (Path(tmp) / "vuln.py").write_text(VULN)
    (Path(tmp) / "tests").mkdir()
    (Path(tmp) / "tests" / "test_x.py").write_text("import pickle\npickle.loads(b'')\n")
    try:
        real = BanditScanner().scan(tmp)
    except RuntimeError as e:
        real = None
        check("B0 bandit ran", False, str(e))
    if real is not None:
        cats = {x.category for x in real}
        print("      categories found:", sorted(cats))
        for want in ("command_injection", "unsafe_code_execution",
                     "unsafe_deserialization", "insecure_crypto", "hardcoded_secrets"):
            check(f"B {want} detected", want in cats)
        check("B tests/ excluded", all(not x.file_path.startswith("tests/") for x in real))
        check("B paths relative", all(x.file_path == "vuln.py" for x in real),
              str({x.file_path for x in real}))
        check("B no assert noise (B101 skipped)", all(x.rule_id != "B101" for x in real))

# ---------- C. store round-trip ----------
with tempfile.TemporaryDirectory() as tmp:
    store = SqliteGraphStore(str(Path(tmp) / "graph.db"))
    rid = store.add_repo("demo", "https://x/demo", tmp)
    hi = RawFinding("bandit", "B602", "command_injection", "Shell", "d",
                    Level.HIGH, Level.HIGH, "a.py", 5, 5, 78, "code")
    lo = RawFinding("bandit", "B105", "hardcoded_secrets", "Pw", "d",
                    Level.LOW, Level.MEDIUM, "a.py", 1, 1)
    store.add_finding(rid, lo)
    store.add_finding(rid, hi)
    got = store.list_findings(rid)
    check("C1 two stored", len(got) == 2)
    check("C2 sorted most severe first", got[0].rule_id == "B602")
    check("C3 fields round-trip", got[0].cwe == 78 and got[0].severity == Level.HIGH
          and got[0].code_snippet == "code" and got[0].node_id is None)
    check("C4 category filter", len(store.list_findings(rid, category="hardcoded_secrets")) == 1)
    check("C5 min_severity filter", len(store.list_findings(rid, min_severity=Level.MEDIUM)) == 1)
    store.clear_findings(rid)
    check("C6 clear_findings", store.list_findings(rid) == [])

print()
if failures:
    print(f"{len(failures)} FAILED: {failures}")
    sys.exit(1)
print("All Phase 1 checks passed.")