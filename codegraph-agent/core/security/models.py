"""
Security findings data model.

RawFinding : what a Scanner adapter produces (no ids, no graph link yet).
Finding    : persisted form, with an id, a repo_id and (after phase 2) the
             graph node that contains the flagged line.

Stdlib-only: core must not depend on any scanner. Scanner findings are
always POTENTIAL issues; nothing here says "confirmed".
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Optional


class Level(str, enum.Enum):
    """Severity / confidence. Values are exactly the strings stored in SQLite."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


CATEGORIES = (
    "unsafe_code_execution",
    "command_injection",
    "sql_injection",
    "unsafe_deserialization",
    "path_traversal",
    "insecure_crypto",
    "hardcoded_secrets",
    "other",
)


@dataclass
class RawFinding:
    tool: str
    rule_id: str
    category: str
    title: str
    description: str
    severity: Level
    confidence: Level
    file_path: str          # repo-relative, posix separators
    start_line: int         # 1-based, inclusive
    end_line: int
    cwe: Optional[int] = None
    code_snippet: str = ""


@dataclass(frozen=True)
class Finding:
    id: Optional[int]
    repo_id: int
    tool: str
    rule_id: str
    category: str
    title: str
    description: str
    severity: Level
    confidence: Level
    file_path: str
    start_line: int
    end_line: int
    cwe: Optional[int] = None
    code_snippet: str = ""
    node_id: Optional[int] = None