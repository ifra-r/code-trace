import { useState } from "react";
import ReactFlow, { Background, Controls, MarkerType } from "reactflow";
import "reactflow/dist/style.css";
import CitationChip from "./CitationChip.jsx";
import LoadingDots from "./LoadingDots.jsx";
import TraceNode from "./TraceNode.jsx";
import { api } from "../api.js";

const nodeTypes = { trace: TraceNode };

const STATUS_INFO = {
  potential_issue: { label: "Potential issue", cls: "inv-status-potential" },
  needs_further_investigation: {
    label: "Needs further investigation",
    cls: "inv-status-needs",
  },
};

const ROW_H = 110;
const COL_W = 280;

/**
 * Mini call graph around the flagged function, from the investigation's
 * evidence: entry chain (top) -> flagged function -> its callees (bottom).
 * Pure function so it can be tested without rendering.
 * Returns { nodes, edges } in react-flow shape, or null if nothing to draw.
 */
export function buildGraph(evidence) {
  const flagged = evidence && evidence.node;
  if (!flagged) return null;

  const path = (evidence.entry_paths && evidence.entry_paths[0]) || [];
  const chain = path.filter((n) => n.id !== flagged.id); // entry ... direct caller
  const levels = []; // levels[i] = array of {node, tag}
  chain.forEach((n, i) => (levels[i] = [{ node: n, tag: i === 0 ? "start" : "chain" }]));

  const callerLevel = chain.length > 0 ? chain.length - 1 : 0;
  const seen = new Set([flagged.id, ...chain.map((n) => n.id)]);
  (evidence.callers || []).forEach((c) => {
    if (seen.has(c.id)) return;
    seen.add(c.id);
    (levels[callerLevel] = levels[callerLevel] || []).push({ node: c, tag: "caller" });
  });

  const flaggedLevel = chain.length > 0 ? chain.length : callerLevel + ((evidence.callers || []).length ? 1 : 0);
  levels[flaggedLevel] = [{ node: flagged, tag: "flagged" }];

  const calleeLevel = flaggedLevel + 1;
  (evidence.callees || []).forEach((c) => {
    if (seen.has(c.id)) return;
    seen.add(c.id);
    (levels[calleeLevel] = levels[calleeLevel] || []).push({ node: c, tag: "callee" });
  });

  const nodes = [];
  levels.forEach((lvl, y) => {
    if (!lvl) return;
    lvl.forEach((entry, i) => {
      const { node, tag } = entry;
      nodes.push({
        id: String(node.id),
        type: "trace",
        draggable: false,
        position: { x: (i - (lvl.length - 1) / 2) * COL_W, y: y * ROW_H },
        data: {
          ...node,
          order: tag === "flagged" ? "!" : tag === "callee" ? "↓" : tag === "caller" ? "↑" : y + 1,
          isStart: tag === "start",
          isEnd: tag === "flagged",
        },
      });
    });
  });

  const edgeKeys = new Set();
  const edges = [];
  const addEdge = (a, b) => {
    const key = `${a}-${b}`;
    if (edgeKeys.has(key)) return;
    edgeKeys.add(key);
    edges.push({
      id: `e-${key}`,
      source: String(a),
      target: String(b),
      type: "smoothstep",
      markerEnd: { type: MarkerType.ArrowClosed, color: "var(--accent)" },
      style: { stroke: "var(--accent)", strokeWidth: 2 },
    });
  };
  for (let i = 0; i < path.length - 1; i++) addEdge(path[i].id, path[i + 1].id);
  (evidence.callers || []).forEach((c) => addEdge(c.id, flagged.id));
  (evidence.callees || []).forEach((c) => addEdge(flagged.id, c.id));

  const rows = levels.filter(Boolean).length;
  return { nodes, edges, height: Math.min(Math.max(rows * ROW_H + 60, 220), 560) };
}

export function StatusBadge({ status }) {
  const info = STATUS_INFO[status] || STATUS_INFO.needs_further_investigation;
  return <span className={`inv-status ${info.cls}`}>{info.label}</span>;
}

export default function FindingInvestigation({ repoUrl, finding, result, onResult }) {
  const [state, setState] = useState("idle"); // idle | loading | error
  const [error, setError] = useState("");

  async function run() {
    if (state === "loading") return;
    setState("loading");
    setError("");
    try {
      const data = await api.investigate(repoUrl, finding.id);
      onResult(data);
      setState("idle");
    } catch (err) {
      setError(err.message);
      setState("error");
    }
  }

  const graph = result ? buildGraph(result.evidence) : null;
  const nodeOf = (id) => (result ? result.nodes[String(id)] : null);

  return (
    <div className="inv">
      <div className="inv-actions">
        <button type="button" onClick={run} disabled={state === "loading"}>
          {state === "loading" ? "Investigating…" : result ? "Re-run investigation" : "Investigate"}
        </button>
        {state === "loading" && <LoadingDots label="Reading the code around this finding" />}
      </div>

      {state === "error" && (
        <div className="error-banner inv-error">
          <strong>Investigation failed.</strong>
          <p style={{ margin: "6px 0 0" }}>{error}</p>
        </div>
      )}

      {result && (
        <div className="inv-result">
          <div className="inv-status-row">
            <StatusBadge status={result.status} />
            <span className="inv-reason">{result.status_reason}</span>
          </div>

          {result.explanation.length > 0 && (
            <div className="inv-section">
              <h4>Explanation</h4>
              {result.explanation.map((chunk, i) => (
                <div className="inv-chunk" key={i}>
                  <p>{chunk.text}</p>
                  <div className="inv-chips">
                    {chunk.node_ids.map((id) => (
                      <CitationChip node={nodeOf(id)} key={id} />
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="inv-section">
            <h4>How it is reached</h4>
            <p className="inv-reach">{result.evidence.reachability.summary}</p>
            <p className="inv-reach-label">{result.evidence.reachability.label}</p>
          </div>

          {(result.evidence.callers.length > 0 || result.evidence.callees.length > 0) && (
            <div className="inv-section inv-cols">
              <div>
                <h4>Called by</h4>
                <div className="inv-chips">
                  {result.evidence.callers.length === 0 && <span className="inv-none">no callers found</span>}
                  {result.evidence.callers.map((n) => (
                    <CitationChip node={nodeOf(n.id)} key={n.id} />
                  ))}
                </div>
              </div>
              <div>
                <h4>Calls</h4>
                <div className="inv-chips">
                  {result.evidence.callees.length === 0 && <span className="inv-none">no resolved callees</span>}
                  {result.evidence.callees.map((n) => (
                    <CitationChip node={nodeOf(n.id)} key={n.id} />
                  ))}
                </div>
              </div>
            </div>
          )}

          {graph && graph.nodes.length > 1 && (
            <div className="inv-section">
              <h4>Call graph around the flagged code</h4>
              <div className="inv-graph" style={{ height: graph.height }}>
                <ReactFlow
                  nodes={graph.nodes}
                  edges={graph.edges}
                  nodeTypes={nodeTypes}
                  fitView
                  nodesDraggable={false}
                  nodesConnectable={false}
                  zoomOnScroll={false}
                  preventScrolling={false}
                  proOptions={{ hideAttribution: true }}
                >
                  <Background gap={18} color="var(--border)" />
                  <Controls showInteractive={false} />
                </ReactFlow>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}