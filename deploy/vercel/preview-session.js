(() => {
  const nativeFetch = window.fetch.bind(window);
  const key = "c30-vercel-preview-session";
  const stateful = new Set([
    "/api/batches", "/api/run-agent", "/api/execute-action", "/api/hitl-action",
    "/api/ledger", "/api/hitl-actions", "/api/agent-run-logs", "/api/events-log",
  ]);
  let memory = null;
  let writeTail = Promise.resolve();

  function readSession() {
    try {
      return JSON.parse(localStorage.getItem(key)) ?? memory;
    } catch {
      return memory;
    }
  }

  function writeSession(session) {
    memory = session;
    try {
      localStorage.setItem(key, JSON.stringify(session));
    } catch {
      // A private or restricted browser can keep the demo in this tab.
    }
  }

  window.fetch = async (resource, options) => {
    const url = new URL(resource instanceof Request ? resource.url : resource, location.href);
    if (url.origin !== location.origin || !stateful.has(url.pathname)) return nativeFetch(resource, options);
    const request = new Request(resource, options);
    const mutation = request.method === "POST";
    const input = mutation ? await request.json() : null;

    const perform = async () => {
      const headers = new Headers(request.headers);
      headers.set("Content-Type", "application/json");
      headers.set("X-C30-Preview", "browser");
      const response = await nativeFetch(url, {
        method: "POST",
        headers,
        signal: request.signal,
        cache: "no-store",
        body: JSON.stringify({ input, session: readSession() }),
      });
      if (mutation && response.ok) {
        const data = await response.clone().json();
        if (data.previewSession) writeSession(data.previewSession);
      }
      return response;
    };

    if (!mutation) return perform();
    if (navigator.locks) return navigator.locks.request(key, perform);
    const next = writeTail.then(perform);
    writeTail = next.catch(() => {});
    return next;
  };
})();
