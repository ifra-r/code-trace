"""Bandit adapter: implements the Scanner port. Deterministic, no LLM.

_run_bandit() does the I/O; normalize() is a pure function over Bandit's
JSON report, so the mapping is testable without Bandit installed.

Coverage honesty: Bandit covers command injection, exec/eval, SQL string
building, pickle/yaml deserialization, weak hashes and hardcoded secrets
well. Path traversal is only weakly covered. Bandit does no taint tracking,
so nothing here claims data-flow.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from core.security.models import Level, RawFinding

_CATEGORY_BY_RULE = {
    "B601": "command_injection", "B602": "command_injection",
    "B603": "command_injection", "B604": "command_injection",
    "B605": "command_injection", "B606": "command_injection",
    "B607": "command_injection", "B404": "command_injection",
    "B102": "unsafe_code_execution", "B307": "unsafe_code_execution",
    "B608": "sql_injection",
    "B301": "unsafe_deserialization", "B302": "unsafe_deserialization",
    "B403": "unsafe_deserialization", "B506": "unsafe_deserialization",
    "B303": "insecure_crypto", "B304": "insecure_crypto",
    "B305": "insecure_crypto", "B311": "insecure_crypto",
    "B324": "insecure_crypto", "B413": "insecure_crypto",
    "B501": "insecure_crypto", "B502": "insecure_crypto",
    "B503": "insecure_crypto", "B504": "insecure_crypto",
    "B505": "insecure_crypto",
    "B105": "hardcoded_secrets", "B106": "hardcoded_secrets",
    "B107": "hardcoded_secrets",
    "B202": "path_traversal",
}

# Bandit matches these as substrings of each path ("./pkg/x.py"); the slashes
# stop "/build/" from matching a file called "rebuild.py".
_ALWAYS_EXCLUDE = ("/.git/", "/venv/", "/.venv/", "/node_modules/",
                   "/build/", "/dist/", "/__pycache__/")
_TEST_EXCLUDE = ("/tests/", "/test/")
_DEFAULT_SKIP = ("B101",)  # assert_used: code-quality noise, not a vuln


class BanditScanner:
    def __init__(self, include_tests: bool = False,
                 skip_tests: Sequence[str] = _DEFAULT_SKIP,
                 timeout: int = 300) -> None:
        self.include_tests = include_tests
        self.skip_tests = tuple(skip_tests)
        self.timeout = timeout

    def scan(self, repo_path: str) -> List[RawFinding]:
        root = Path(repo_path).resolve()
        return self.normalize(self._run_bandit(root), root)

    def _run_bandit(self, root: Path) -> dict:
        excludes = list(_ALWAYS_EXCLUDE)
        if not self.include_tests:
            excludes += _TEST_EXCLUDE

        # sys.executable -m bandit: same venv as the backend, no PATH reliance.
        # --exit-zero: a non-zero exit then means Bandit itself failed.
        cmd = [sys.executable, "-m", "bandit", "-r", ".", "-f", "json", "-q",
               "--exit-zero", "-x", ",".join(excludes)]
        if self.skip_tests:
            cmd += ["-s", ",".join(self.skip_tests)]

        try:
            proc = subprocess.run(cmd, cwd=root, capture_output=True,
                                  text=True, timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"bandit timed out after {self.timeout}s") from exc

        if "No module named bandit" in proc.stderr:
            raise RuntimeError("bandit is not installed: pip install bandit")
        if proc.returncode != 0:
            raise RuntimeError(f"bandit failed: {proc.stderr.strip()[-500:]}")
        try:
            return json.loads(proc.stdout[proc.stdout.index("{"):])
        except ValueError as exc:
            raise RuntimeError(
                f"could not parse bandit output: {proc.stdout[:200]!r}") from exc

    @staticmethod
    def normalize(report: dict, repo_root: Path) -> List[RawFinding]:
        out: List[RawFinding] = []
        for item in report.get("results", []):
            lines = item.get("line_range") or [item.get("line_number", 1)]
            cwe_id = (item.get("issue_cwe") or {}).get("id")
            rule_id = item.get("test_id", "")
            out.append(RawFinding(
                tool="bandit",
                rule_id=rule_id,
                category=_CATEGORY_BY_RULE.get(rule_id, "other"),
                title=_title(item.get("test_name", rule_id)),
                description=item.get("issue_text", "").strip(),
                severity=_level(item.get("issue_severity")),
                confidence=_level(item.get("issue_confidence")),
                file_path=_relative_path(item.get("filename", ""), repo_root),
                start_line=int(min(lines)),
                end_line=int(max(lines)),
                cwe=int(cwe_id) if cwe_id is not None else None,
                code_snippet=(item.get("code") or "").rstrip(),
            ))
        return out


def _level(value: Optional[str]) -> Level:
    try:
        return Level((value or "").upper())
    except ValueError:  # e.g. "UNDEFINED"
        return Level.LOW


def _title(test_name: str) -> str:
    text = test_name.replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else "Security issue"


def _relative_path(filename: str, root: Path) -> str:
    path = Path(filename)
    if path.is_absolute():
        try:
            path = path.relative_to(root)
        except ValueError:
            pass
    return os.path.normpath(str(path)).replace(os.sep, "/")