import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import Layout from "../components/Layout.jsx";
import LoadingDots from "../components/LoadingDots.jsx";
import FindingInvestigation, { StatusBadge } from "../components/FindingInvestigation.jsx";
import { api } from "../api.js";
import "../security.css";

const SEV_RANK = { HIGH: 3, MEDIUM: 2, LOW: 1 };
const SEV_FILTERS = [
  { key: "ALL", label: "All", min: 0 },
  { key: "MEDIUM", label: "Medium+", min: 2 },
  { key: "HIGH", label: "High", min: 3 },
];

const prettyCategory = (c) => c.replace(/_/g, " ");

function SeverityBadge({ level }) {
  return <span className={`sev-badge sev-${level.toLowerCase()}`}>{level}</span>;
}

function FindingRow({ finding, repoUrl, expanded, onToggle, result, onResult }) {
  const f = finding;
  const lines =
    f.start_line === f.end_line ? `${f.start_line}` : `${f.start_line}-${f.end_line}`;

  function onKey(e) {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onToggle();
    }
  }

  return (
    <div className={`finding${expanded ? " finding-open" : ""}`}>
      <div
        className="finding-head"
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        onClick={onToggle}
        onKeyDown={onKey}
      >
        <SeverityBadge level={f.severity} />
        <div className="finding-main">
          <div className="finding-title">{f.title}</div>
          <div className="finding-meta">
            <span className="finding-cat">{prettyCategory(f.category)}</span>
            <span className="finding-loc">
              {f.file_path}:{lines}
            </span>
            {f.node ? (
              <span className="finding-fn">
                in <strong>{f.node.name}</strong>
                {f.node.type !== "file" ? "()" : " (module level)"}
              </span>
            ) : (
              <span className="finding-fn finding-unlinked">not linked to the graph</span>
            )}
          </div>
        </div>
        <div className="finding-side">
          <span className="finding-rule">{f.rule_id}</span>
          <span className="finding-conf">{f.confidence.toLowerCase()} confidence</span>
          {result && <StatusBadge status={result.status} />}
        </div>
      </div>

      {expanded && (
        <div className="finding-body">
          <p className="finding-desc">{f.description}</p>
          {f.cwe && <p className="finding-cwe">CWE-{f.cwe}</p>}
          {f.code_snippet && <pre className="finding-code">{f.code_snippet}</pre>}
          <FindingInvestigation
            repoUrl={repoUrl}
            finding={f}
            result={result}
            onResult={onResult}
          />
        </div>
      )}
    </div>
  );
}

export default function SecurityPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const repoUrl = params.get("repo");
  const repoName = params.get("name") || repoUrl;

  const [findings, setFindings] = useState(null); // null = still loading
  const [loadError, setLoadError] = useState("");
  const [scanState, setScanState] = useState("idle"); // idle | scanning | error
  const [scanError, setScanError] = useState("");
  const [scanSummary, setScanSummary] = useState(null);
  const [minSeverity, setMinSeverity] = useState("ALL");
  const [category, setCategory] = useState("ALL");
  const [expandedId, setExpandedId] = useState(null);
  const [investigations, setInvestigations] = useState({}); // finding id -> result

  useEffect(() => {
    if (!repoUrl) navigate("/");
  }, [repoUrl, navigate]);

  const loadFindings = useCallback(async () => {
    try {
      const data = await api.findings(repoUrl);
      setFindings(data.findings);
      setLoadError("");
    } catch (err) {
      setLoadError(err.message);
      setFindings([]);
    }
  }, [repoUrl]);

  useEffect(() => {
    if (repoUrl) loadFindings();
  }, [repoUrl, loadFindings]);

  async function handleScan() {
    if (scanState === "scanning") return;
    setScanState("scanning");
    setScanError("");
    try {
      const summary = await api.scan(repoUrl);
      setScanSummary(summary);
      setExpandedId(null);
      setInvestigations({}); // finding ids change on re-scan
      await loadFindings();
      setScanState("idle");
    } catch (err) {
      setScanError(err.message);
      setScanState("error");
    }
  }

  const counts = useMemo(() => {
    const c = { HIGH: 0, MEDIUM: 0, LOW: 0 };
    (findings || []).forEach((f) => {
      c[f.severity] = (c[f.severity] || 0) + 1;
    });
    return c;
  }, [findings]);

  const categories = useMemo(() => {
    const m = {};
    (findings || []).forEach((f) => {
      m[f.category] = (m[f.category] || 0) + 1;
    });
    return Object.entries(m).sort((a, b) => b[1] - a[1]);
  }, [findings]);

  const visible = useMemo(() => {
    const min = SEV_FILTERS.find((s) => s.key === minSeverity).min;
    return (findings || []).filter(
      (f) =>
        (SEV_RANK[f.severity] || 0) >= min &&
        (category === "ALL" || f.category === category)
    );
  }, [findings, minSeverity, category]);

  if (!repoUrl) return null; // redirecting to "/"

  const total = findings ? findings.length : 0;
  const scanning = scanState === "scanning";

  return (
    <Layout repoName={repoName} repoUrl={repoUrl} mode="security">
      <div className="security-page">
        <div className="security-top">
          <div>
            <h2 className="security-heading">Security findings</h2>
            <p className="security-note">
              Potential issues reported by Bandit and linked to the code graph. They are
              not confirmed vulnerabilities.
            </p>
          </div>
          <button type="button" onClick={handleScan} disabled={scanning}>
            {scanning ? "Scanning…" : total > 0 ? "Re-scan" : "Run scan"}
          </button>
        </div>

        {scanning && (
          <div className="security-status">
            <LoadingDots label="Running Bandit" />
          </div>
        )}

        {scanState === "error" && (
          <div className="security-status error-banner">
            <strong>Scan failed.</strong>
            <p style={{ margin: "8px 0 0" }}>{scanError}</p>
          </div>
        )}

        {loadError && (
          <div className="security-status error-banner">
            <strong>Could not load findings.</strong>
            <p style={{ margin: "8px 0 0" }}>{loadError}</p>
          </div>
        )}

        {scanSummary && scanState === "idle" && (
          <div className="security-status success-banner">
            Scan complete: {scanSummary.total} finding{scanSummary.total === 1 ? "" : "s"}
            {scanSummary.total > 0 &&
              `, ${scanSummary.mapped} linked to a function or file in the graph`}
            .
          </div>
        )}

        {findings === null && !loadError && (
          <div className="security-status">
            <LoadingDots label="Loading findings" />
          </div>
        )}

        {findings !== null && total === 0 && !scanning && !loadError && (
          <div className="security-empty">
            {scanSummary
              ? "Bandit found nothing to report in this repository."
              : "No findings stored yet. Run a scan to check this repository."}
          </div>
        )}

        {total > 0 && (
          <>
            <div className="sev-tiles">
              {["HIGH", "MEDIUM", "LOW"].map((lvl) => (
                <div key={lvl} className={`sev-tile sev-${lvl.toLowerCase()}`}>
                  <span className="sev-tile-count">{counts[lvl]}</span>
                  <span className="sev-tile-label">{lvl.toLowerCase()}</span>
                </div>
              ))}
            </div>

            <div className="security-filters">
              <div className="seg" role="group" aria-label="Severity filter">
                {SEV_FILTERS.map((s) => (
                  <button
                    key={s.key}
                    type="button"
                    className={`secondary seg-btn${minSeverity === s.key ? " active" : ""}`}
                    aria-pressed={minSeverity === s.key}
                    onClick={() => setMinSeverity(s.key)}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
              <select
                className="cat-select"
                value={category}
                onChange={(e) => setCategory(e.target.value)}
                aria-label="Category filter"
              >
                <option value="ALL">All categories ({total})</option>
                {categories.map(([cat, n]) => (
                  <option key={cat} value={cat}>
                    {prettyCategory(cat)} ({n})
                  </option>
                ))}
              </select>
              <span className="security-count">
                showing {visible.length} of {total}
              </span>
            </div>

            <div className="finding-list">
              {visible.map((f) => (
                <FindingRow
                  key={f.id}
                  finding={f}
                  repoUrl={repoUrl}
                  expanded={expandedId === f.id}
                  onToggle={() => setExpandedId(expandedId === f.id ? null : f.id)}
                  result={investigations[f.id]}
                  onResult={(r) => setInvestigations((prev) => ({ ...prev, [f.id]: r }))}
                />
              ))}
              {visible.length === 0 && (
                <div className="security-empty">No findings match these filters.</div>
              )}
            </div>
          </>
        )}
      </div>
    </Layout>
  );
}