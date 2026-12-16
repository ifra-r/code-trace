"""Scan a repo and link each finding to the graph node that contains it.

Pure orchestration, no I/O of its own: the scanner (a Scanner port
implementation) does the scanning, the store does the persistence. Deterministic,
no LLM.

Mapping rule: a finding is attached to the innermost node (method, function,
class, else the file) whose line span contains the finding's START line.
Findings in files the graph doesn't know (e.g. excluded or unparsable files)
are still stored, with node_id None, so nothing a scanner reported is lost.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict

from core.security.models import RawFinding


def scan_and_map(store: Any, scanner: Any, repo_id: int, repo_path: str,
                 tool: str = "bandit") -> Dict[str, Any]:
    """Run `scanner` on `repo_path`, replace this tool's old findings for the
    repo, store the new ones mapped to graph nodes. Returns a summary dict.

    The scan runs BEFORE old findings are cleared, so a scanner failure
    (RuntimeError) leaves the previous results intact.

    `store` needs add_finding / clear_findings / get_node_at
    (adapters/storage/sqlite_store.py). get_node_at is deliberately outside
    the frozen GraphStore query contract.
    """
    raw = scanner.scan(repo_path)

    store.clear_findings(repo_id, tool=tool)
    mapped = 0
    by_severity: Counter = Counter()
    by_category: Counter = Counter()
    for r in raw:
        node = store.get_node_at(repo_id, r.file_path, r.start_line)
        store.add_finding(repo_id, r, node_id=node.id if node else None)
        mapped += 1 if node else 0
        by_severity[r.severity.value] += 1
        by_category[r.category] += 1

    return {
        "total": len(raw),
        "mapped": mapped,
        "unmapped": len(raw) - mapped,
        "by_severity": dict(by_severity),
        "by_category": dict(by_category),
    }