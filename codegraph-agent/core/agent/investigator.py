"""Security investigator (security extension, phase 3).

Takes one stored finding and builds an evidence-grounded investigation:

  finding -> containing graph node (set at scan time)
          -> callers / callees via CALLS edges
          -> call reachability: shortest call chains from entry points
             (functions nobody calls) down to the flagged function
          -> LLM explanation as structured {text, node_ids} chunks
          -> validate_chunks (core/agent/evidence.py), same guard as Q&A

STATUS IS DETERMINISTIC, NEVER LLM-DECIDED:
  potential_issue            at least one validated explanation chunk cites the
                             flagged node itself
  needs_further_investigation  anything else: finding not mapped to code, LLM
                             unavailable, LLM output dropped by validation, or
                             no surviving chunk cites the flagged code
There is deliberately no "confirmed" status. A scanner hit plus a grounded
explanation is still a potential issue until a human verifies it.

HONESTY OF "REACHABILITY": this is static call-graph reachability only. It
says "this function can be reached from that entry point through resolved
calls", NOT "attacker-controlled data flows into the dangerous call". Dynamic
and unresolved calls are not followed. The wording in every output says so.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.agent.evidence import validate_chunks
from core.agent.qa_agent import QAAgent
from core.graph.models import EdgeType, Node, NodeType
from core.retrieval.interfaces import GraphStore, LLMProvider
from core.security.models import Finding

STATUS_POTENTIAL = "potential_issue"
STATUS_NEEDS_MORE = "needs_further_investigation"

REACHABILITY_LABEL = ("static call reachability (best-effort; dynamic and "
                      "unresolved calls are not followed; this is not data-flow)")

_EXTERNAL_FILE = "<external>"  # keep in sync with core/graph/graph_builder.py

_MAX_CALLERS = 4
_MAX_CALLEES = 4
_MAX_ENTRY_PATHS = 2
_MAX_BACK_DEPTH = 6        # hops walked upward looking for entry points
_MAX_BACK_NODES = 300      # safety cap on the upward walk
_MAIN_CHARS = 1500         # flagged node's source excerpt in the prompt
_CTX_CHARS = 600           # each caller / callee / path node's source in the prompt
_EXCERPT_RADIUS = 12       # lines either side of the flagged line


class Investigator:
    def __init__(self, store: Any, llm: LLMProvider) -> None:
        # `store` is a SqliteGraphStore: besides the GraphStore contract it
        # needs get_finding (adapters/storage/sqlite_store.py).
        self.store = store
        self.llm = llm

    def investigate(self, finding_id: int) -> Dict[str, Any]:
        finding = self.store.get_finding(finding_id)
        if finding is None:
            raise LookupError(f"finding {finding_id} not found")

        node = (self.store.get_node(finding.node_id)
                if finding.node_id is not None else None)
        if node is None:
            return self._result(
                finding, STATUS_NEEDS_MORE,
                "This finding is not linked to any indexed code (its file is "
                "not in the code graph), so there is no evidence to ground an "
                "explanation in.",
                [], _empty_evidence(), {})

        callers = [n for n in self.store.get_neighbors(
            node.id, EdgeType.CALLS, direction="in") if n.id != node.id][:_MAX_CALLERS]
        callees = [n for n in self.store.get_neighbors(
            node.id, EdgeType.CALLS, direction="out")
            if n.file_path != _EXTERNAL_FILE and n.id != node.id][:_MAX_CALLEES]
        entry_paths = self._entry_paths(node)

        evidence = {
            "node": _summary(node),
            "callers": [_summary(n) for n in callers],
            "callees": [_summary(n) for n in callees],
            "entry_paths": [[_summary(n) for n in p] for p in entry_paths],
            "reachability": {
                "label": REACHABILITY_LABEL,
                "summary": self._reachability_summary(node, callers, entry_paths),
            },
        }

        context = self._context_nodes(node, callers, callees, entry_paths)
        prompt = self._build_prompt(finding, node, context, callers, callees, entry_paths)

        chunks: List[dict] = []
        status_reason = ""
        try:
            raw = self.llm.complete(prompt)
            chunks = validate_chunks(QAAgent._parse_chunks(raw), self.store)
        except Exception as exc:  # rate limits, transient API errors
            status_reason = f"The LLM explanation was unavailable ({exc})."

        cited = {nid for c in chunks for nid in c["node_ids"]}
        if node.id in cited:
            status = STATUS_POTENTIAL
            status_reason = ("The explanation is grounded in the flagged code. "
                             "This is a potential issue reported by a scanner, "
                             "not a confirmed vulnerability.")
        else:
            status = STATUS_NEEDS_MORE
            if not status_reason:
                status_reason = (
                    "No grounded explanation survived validation that cites "
                    "the flagged code." if not chunks else
                    "The explanation did not cite the flagged code itself.")

        # hydrate every node a citation chip or the UI might need
        ids = {n.id for n in context.values()} | cited
        nodes = {}
        for nid in ids:
            n = self.store.get_node(nid)
            if n is not None:
                nodes[str(nid)] = _full(n)
        return self._result(finding, status, status_reason, chunks, evidence, nodes)

    # ---------------- reachability ----------------

    def _entry_paths(self, node: Node) -> List[List[Node]]:
        """Shortest call chains from entry points (functions with no callers)
        down to `node`. Walks UP the CALLS edges breadth-first to discover
        entry points, then builds each chain forward with find_call_path."""
        from core.graph.traversal import find_call_path

        if node.type == NodeType.FILE:
            return []
        seen = {node.id}
        frontier = [node.id]
        roots: List[int] = []
        depth = 0
        while frontier and depth < _MAX_BACK_DEPTH and len(seen) < _MAX_BACK_NODES:
            nxt: List[int] = []
            for nid in frontier:
                callers = [c for c in self.store.get_neighbors(
                    nid, EdgeType.CALLS, direction="in") if c.id != nid]
                if nid != node.id and not callers:
                    roots.append(nid)
                for c in callers:
                    if c.id not in seen:
                        seen.add(c.id)
                        nxt.append(c.id)
            frontier = nxt
            depth += 1

        paths: List[List[Node]] = []
        for root_id in roots:
            if len(paths) >= _MAX_ENTRY_PATHS:
                break
            path = find_call_path(self.store, root_id, node.id,
                                  max_depth=_MAX_BACK_DEPTH + 1)
            if path:
                paths.append(path)
        return paths

    @staticmethod
    def _reachability_summary(node: Node, callers: List[Node],
                              paths: List[List[Node]]) -> str:
        if node.type == NodeType.FILE:
            return ("Module-level code: it runs when this module is imported, "
                    "so there is no calling function to trace.")
        if not callers:
            return ("No callers found in the indexed code. This function may be "
                    "an entry point, be invoked dynamically, or be unused.")
        if paths:
            chain = " -> ".join(n.name for n in paths[0])
            extra = f" (+{len(paths) - 1} more chain)" if len(paths) > 1 else ""
            return f"Reachable from an entry point through resolved calls: {chain}{extra}."
        names = ", ".join(n.name for n in callers)
        return (f"Called by {names}, but no entry point was found within "
                f"{_MAX_BACK_DEPTH} hops (cycle, deep chain or dynamic call).")

    # ---------------- prompt ----------------

    def _context_nodes(self, node, callers, callees, paths) -> Dict[int, Node]:
        """Ordered {id: Node} of everything shown to the LLM."""
        ctx: Dict[int, Node] = {node.id: node}
        for n in callers + callees:
            ctx.setdefault(n.id, n)
        for p in paths:
            for n in p:
                ctx.setdefault(n.id, n)
        return ctx

    def _build_prompt(self, f: Finding, node: Node, ctx: Dict[int, Node],
                      callers: List[Node], callees: List[Node],
                      paths: List[List[Node]]) -> str:
        roles: Dict[int, List[str]] = {nid: [] for nid in ctx}
        roles[node.id].append(
            f"FLAGGED CODE: contains line {f.start_line} reported by the scanner")
        for c in callers:
            roles[c.id].append(f"CALLER of {node.name}")
        for c in callees:
            roles[c.id].append(f"CALLEE of {node.name}")
        for p in paths:
            for i, n in enumerate(p):
                if n.id != node.id:
                    roles[n.id].append(
                        f"ENTRY CHAIN step {i + 1}/{len(p)} toward {node.name}")

        blocks = []
        for nid, n in ctx.items():
            if nid == node.id:
                source = _numbered_excerpt(n, f.start_line, _MAIN_CHARS)
            else:
                source = n.source_text[:_CTX_CHARS]
                if len(n.source_text) > _CTX_CHARS:
                    source += "\n... (truncated)"
            blocks.append(
                f"[node_id={nid}] {n.type.value} {n.name} "
                f"({n.file_path}:{n.start_line}-{n.end_line})\n"
                f"role: {'; '.join(roles[nid]) or 'context'}\n"
                f"source:\n{source}")
        evidence = "\n\n".join(blocks)
        cwe = f"CWE-{f.cwe}" if f.cwe else "none given"

        return f"""You are a security code reviewer. A static scanner reported a
POTENTIAL issue. Explain it using ONLY the EVIDENCE below: real source code
from the repository, each block tagged with its exact node_id and its role.
Do not use outside knowledge about this codebase. Do not invent node ids.

SCANNER FINDING (not citable, this is the scanner's claim, not evidence):
- tool/rule: {f.tool} {f.rule_id}  ({f.title})
- category: {f.category}   severity: {f.severity.value}   confidence: {f.confidence.value}   {cwe}
- scanner message: {f.description}
- flagged line: {f.start_line} in {f.file_path}
- scanner snippet:
{f.code_snippet or '(none)'}

Respond with ONLY a JSON array, no prose, no markdown code fences, no keys
other than these two per item:
[{{"text": "one claim, in your own words", "node_ids": [<int>, ...]}}, ...]

Write 3 to 5 short items covering, in order:
1. What the flagged code does and why a scanner flags it. Cite the FLAGGED CODE node.
2. How it is reached: use the CALLER / ENTRY CHAIN blocks. If there are none,
   say no callers were found in the indexed code. Cite the nodes you rely on.
3. What would have to be true for this to be exploitable (for example, whether
   the value reaching the dangerous call could come from outside), and any
   safeguard visible in the evidence. Cite the nodes you rely on.

Rules:
- Every item's "node_ids" must be a non-empty list of node_id integers taken
  verbatim from the EVIDENCE blocks that directly support that item's text.
- Call it a "potential issue". Never say it is confirmed or definitely
  exploitable, and never claim to have traced data flow: you only have a call
  graph and source snippets. If you cannot tell whether untrusted input can
  reach the call, say that plainly.
- If the EVIDENCE is not enough to explain the finding, respond with exactly: []

EVIDENCE:
{evidence}
"""

    # ---------------- output ----------------

    @staticmethod
    def _result(f: Finding, status: str, reason: str, chunks: List[dict],
                evidence: Dict[str, Any], nodes: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "finding_id": f.id,
            "status": status,
            "status_reason": reason,
            "explanation": chunks,
            "evidence": evidence,
            "nodes": nodes,
        }


def _empty_evidence() -> Dict[str, Any]:
    return {"node": None, "callers": [], "callees": [], "entry_paths": [],
            "reachability": {"label": REACHABILITY_LABEL,
                             "summary": "No linked code, nothing to trace."}}


def _summary(n: Node) -> Dict[str, Any]:
    return {"id": n.id, "type": n.type.value, "name": n.name,
            "file_path": n.file_path, "start_line": n.start_line,
            "end_line": n.end_line}


def _full(n: Node) -> Dict[str, Any]:
    d = _summary(n)
    d["source_text"] = n.source_text
    return d


def _numbered_excerpt(node: Node, line: int, max_chars: int) -> str:
    """Source of `node` with real file line numbers and a >> marker on the
    flagged line. Large nodes (e.g. a whole file) are cut to a window around
    the flagged line."""
    lines = node.source_text.splitlines()
    first = node.start_line
    idx = line - first
    lo, hi = 0, len(lines)
    if len(lines) > 2 * _EXCERPT_RADIUS + 1 and 0 <= idx < len(lines):
        lo, hi = max(0, idx - _EXCERPT_RADIUS), min(len(lines), idx + _EXCERPT_RADIUS + 1)
    out = []
    for i in range(lo, hi):
        marker = ">>" if i == idx else "  "
        out.append(f"{marker} {first + i:>5} | {lines[i]}")
    text = "\n".join(out)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... (truncated)"
    return text