const API = "/api"; // proxied to http://127.0.0.1:8000 by Vite

async function request(path, { method = "GET", body } = {}) {
  const res = await fetch(`${API}${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `${res.status} ${res.statusText}`);
  }
  return data;
}

export const api = {
  health: () => request("/health"),
  index: (url, force = false) =>
    request("/index", { method: "POST", body: { url, force } }),
  ask: (url, question) =>
    request("/ask", { method: "POST", body: { url, question } }),
  trace: (url, query, target) =>
    request("/trace", { method: "POST", body: { url, query, target: target || null } }),
  scan: (url) => request("/scan", { method: "POST", body: { url } }),
  findings: (url, category, minSeverity) =>
    request("/findings", {
      method: "POST",
      body: { url, category: category || null, min_severity: minSeverity || null },
    }),
  investigate: (url, findingId) =>
    request("/investigate", { method: "POST", body: { url, finding_id: findingId } }),
};