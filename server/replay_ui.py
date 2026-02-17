from __future__ import annotations

import os


def render_replay_html() -> str:
    """
    Admin replay UI.

    This is adapted from the old local replay UI, but:
    - fetches payload from `/admin/api/replay/payload` (same-origin, Basic-auth protected)
    - preserves query params (user_id/project/session_id) while switching views via `view=...`
    """
    vercel_env = (os.environ.get("VERCEL_ENV") or "").strip().lower()
    env_label = "PREVIEW" if vercel_env == "preview" else ("PROD" if vercel_env == "production" else "")
    env_html = f'<span class="envpill">{env_label}</span>' if env_label else ""
    return """<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>cc-logger replay (admin)</title>
    <style>
      :root {
        --bg: #111315;
        --panel: #181a1d;
        --border: #2a2e35;
        --text: #e8e6e3;
        --muted: #b3b1ad;
        --muted2: #8b8882;
        --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono";
        --sans: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial;
        --shadow: 0 1px 2px rgba(0,0,0,0.35);
      }
      * { box-sizing: border-box; }
      html, body { height: 100%; }
      body { margin: 0; font-family: var(--sans); color: var(--text); background: var(--bg); }
      a { color: inherit; }

      .app { display: grid; grid-template-columns: 260px 1fr; height: 100%; }
      .side {
        background: var(--panel);
        border-right: 1px solid var(--border);
        padding: 12px;
        overflow: auto;
      }
      .brand { display: flex; flex-direction: column; gap: 2px; margin-bottom: 12px; }
      .envpill {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        font-family: var(--mono);
        font-size: 10px;
        letter-spacing: 0.12em;
        padding: 2px 8px;
        border-radius: 999px;
        border: 1px solid var(--border);
        background: rgba(255,255,255,0.04);
        color: var(--muted);
        margin-top: 6px;
        width: fit-content;
      }
      .brand h1 {
        font-size: 16px;
        margin: 0;
        font-weight: 750;
        letter-spacing: 0.01em;
        line-height: 1.1;
      }
      .brand .meta { font-size: 12px; color: var(--muted); }

      .nav-title {
        font-size: 12px;
        color: var(--muted2);
        margin: 14px 6px 6px;
        text-transform: uppercase;
        letter-spacing: 0.08em;
      }
      .nav a {
        display: flex;
        gap: 8px;
        align-items: center;
        padding: 8px 10px;
        border-radius: 10px;
        text-decoration: none;
      }
      .nav a:hover { background: rgba(255,255,255,0.05); }
      .nav a.active { background: rgba(255,255,255,0.08); }
      .badge {
        margin-left: auto;
        font-family: var(--mono);
        font-size: 11px;
        color: var(--muted);
        padding: 1px 8px;
        border: 1px solid var(--border);
        border-radius: 999px;
        background: rgba(255,255,255,0.03);
      }
      .dot { width: 8px; height: 8px; border-radius: 999px; background: #7aa2f7; }
      .dot.sub { background: #9ece6a; }

      .main { display: grid; grid-template-rows: auto 1fr; overflow: hidden; }
      .topbar {
        background: var(--panel);
        border-bottom: 1px solid var(--border);
        padding: 12px 14px;
      }
      .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
      .title { font-size: 16px; font-weight: 750; letter-spacing: 0.01em; }
      .pill {
        font-family: var(--mono);
        font-size: 11px;
        padding: 3px 8px;
        border-radius: 999px;
        border: 1px solid var(--border);
        color: var(--muted);
        background: rgba(255,255,255,0.03);
      }

      .controls { display: flex; gap: 10px; align-items: center; width: 100%; margin-top: 10px; }
      .btn {
        border: 1px solid var(--border);
        background: rgba(255,255,255,0.03);
        color: var(--text);
        padding: 8px 10px;
        border-radius: 10px;
        cursor: pointer;
        font-size: 12px;
      }
      .btn:hover { background: rgba(255,255,255,0.05); }

      .content { overflow: auto; padding: 14px; }
      .timeline { max-width: 1100px; margin: 0 auto; }

      .event {
        background: var(--panel);
        border: 1px solid var(--border);
        border-radius: 12px;
        padding: 10px 12px;
        margin: 10px 0;
        box-shadow: var(--shadow);
      }
      .event-header { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
      .etype {
        font-family: var(--mono);
        font-size: 11px;
        padding: 2px 8px;
        border-radius: 999px;
        border: 1px solid var(--border);
        background: rgba(255,255,255,0.03);
        color: var(--text);
      }
      .source {
        font-family: var(--mono);
        font-size: 11px;
        color: var(--muted);
      }
      .ts {
        font-family: var(--mono);
        font-size: 11px;
        color: var(--muted2);
        margin-left: auto;
      }
      .summary { color: var(--muted); font-size: 12px; }
      .text { white-space: pre-wrap; font-size: 13px; line-height: 1.45; margin-top: 8px; }
      details { margin-top: 8px; }
      summary { cursor: pointer; color: var(--muted); font-size: 12px; }
      pre {
        font-family: var(--mono);
        overflow: auto;
        max-height: 520px;
        background: #0e1013;
        color: var(--text);
        padding: 10px;
        border-radius: 10px;
      }
      .actions { display: flex; gap: 8px; align-items: center; }
      .copy { font-family: var(--mono); font-size: 11px; }

      @media (max-width: 900px) {
        .app { grid-template-columns: 1fr; }
        .side { display: none; }
      }
    </style>
  </head>
  <body>
    <div class="app">
      <aside class="side">
        <div class="brand">
          <h1>cc-logger replay</h1>
          <div class="meta">admin</div>
          """ + env_html + """
        </div>

        <div class="nav-title">Views</div>
        <nav class="nav" id="navViews"></nav>

        <div class="nav-title">Subagents</div>
        <nav class="nav" id="navAgents"></nav>
      </aside>

      <section class="main">
        <div class="topbar">
          <div class="row">
            <div class="title" id="title">Replay</div>
            <span class="pill" id="pillBucket"></span>
            <span class="pill" id="pillSession"></span>
          </div>
          <div class="controls">
            <button class="btn" id="btnExpand">Expand</button>
            <button class="btn" id="btnCollapse">Collapse</button>
          </div>
        </div>

        <div class="content">
          <div class="timeline" id="timeline"></div>
        </div>
      </section>
    </div>

    <script>
      const $ = (id) => document.getElementById(id);
      const escapeHtml = (s) => (s ?? "")
        .toString()
        .replaceAll("&","&amp;")
        .replaceAll("<","&lt;")
        .replaceAll(">","&gt;")
        .replaceAll('"',"&quot;");

      const parseTs = (ts) => {
        if (!ts) return null;
        const t = Date.parse(ts);
        return Number.isFinite(t) ? t : null;
      };

      const summarize = (e) => {
        // Raw Claude Code events (no server-side decipher/transform).
        const type = e.type ?? "unknown";
        if (type === "user") return "User event";
        if (type === "assistant") return "Assistant event";
        if (type === "system") return "System event";
        return type;
      };

      const extractText = (e) => {
        // Best-effort: show readable text for user/assistant messages.
        const msg = e.message;
        if (!msg || typeof msg !== "object") return "";
        const content = msg.content;
        if (typeof content === "string") return content;
        if (!Array.isArray(content)) return "";
        const parts = [];
        for (const b of content) {
          if (!b || typeof b !== "object") continue;
          if (b.type === "text" && typeof b.text === "string") parts.push(b.text);
          if (b.type === "thinking" && typeof b.thinking === "string") parts.push(b.thinking);
        }
        return parts.filter(Boolean).join("\n");
      };

      const eventCard = (e) => {
        const t = e.type ?? "unknown";
        const ts = e.ts ?? e.timestamp ?? "";
        const src = e._source ?? "main";

        const model = (e.message && e.message.model) ? `<span class="source">model:${escapeHtml(e.message.model)}</span>` : "";
        const stop = (e.message && e.message.stop_reason) ? `<span class="source">stop:${escapeHtml(e.message.stop_reason)}</span>` : "";

        const head = `
          <div class="event-header">
            <span class="etype">${escapeHtml(t)}</span>
            <span class="source">${escapeHtml(src)}</span>
            ${model}
            ${stop}
            <span class="summary">${escapeHtml(summarize(e))}</span>
            <span class="ts">${escapeHtml(ts)}</span>
          </div>`;

        const text = extractText(e) || "";
        const body = text ? `<div class="text">${escapeHtml(text)}</div>` : "";

        const rawJson = JSON.stringify(e, null, 2);
        const raw = `
          <details>
            <summary>Raw event JSON</summary>
            <div class="actions" style="margin-top:8px">
              <button class="btn copy" data-copy="${escapeHtml(rawJson)}">Copy JSON</button>
            </div>
            <pre>${escapeHtml(rawJson)}</pre>
          </details>`;

        return `<div class="event">${head}${body}${raw}</div>`;
      };

      let payload = null;
      let state = { view: "all" }; // all | main | agent:<id>

      const normalize = () => {
        const main = (payload.events || []).map((e, i) => ({...e, _source: "main", _i: i, _t: parseTs(e.ts ?? e.timestamp)}));
        const agents = payload.subagents || {};
        const sub = Object.entries(agents).flatMap(([agentId, events]) => {
          return (events || []).map((e, i) => ({...e, _source: `agent:${agentId}`, _i: i, _t: parseTs(e.ts ?? e.timestamp)}));
        });
        const all = main.concat(sub);
        all.sort((a,b) => {
          if (a._t !== null && b._t !== null) return a._t - b._t;
          if (a._t !== null) return -1;
          if (b._t !== null) return 1;
          if (a._source !== b._source) return a._source.localeCompare(b._source);
          return (a._i ?? 0) - (b._i ?? 0);
        });
        return { main, all, agents };
      };

      const setViewFromQuery = () => {
        const params = new URLSearchParams(location.search);
        const v = params.get("view") || "all";
        if (v === "main" || v === "all" || v.startsWith("agent:")) state.view = v;
      };

      const hrefWithView = (view) => {
        const params = new URLSearchParams(location.search);
        params.set("view", view);
        return location.pathname + "?" + params.toString();
      };

      const setActiveNav = () => {
        document.querySelectorAll(".nav a").forEach(a => a.classList.remove("active"));
        const id = state.view === "main" ? "nav-main"
          : state.view === "all" ? "nav-all"
          : `nav-${state.view.replace(":","-")}`;
        const el = document.getElementById(id);
        if (el) el.classList.add("active");
      };

      const buildSidebar = (norm) => {
        const navViews = $("navViews");
        const navAgents = $("navAgents");
        navViews.innerHTML = "";
        navAgents.innerHTML = "";

        const mk = (id, view, label, dotClass, count) => {
          const href = hrefWithView(view);
          const a = document.createElement("a");
          a.id = id;
          a.href = href;
          a.innerHTML = `<span class="dot ${dotClass}"></span><span>${escapeHtml(label)}</span><span class="badge">${count}</span>`;
          a.addEventListener("click", (ev) => {
            ev.preventDefault();
            state.view = view;
            history.replaceState(null, "", href);
            render(norm);
          });
          return a;
        };

        navViews.appendChild(mk("nav-all", "all", "All (merged timeline)", "main", norm.all.length));
        navViews.appendChild(mk("nav-main", "main", "Main session", "main", norm.main.length));

        const agentIds = Object.keys(norm.agents || {}).sort();
        for (const agentId of agentIds) {
          const count = (norm.agents[agentId] || []).length;
          navAgents.appendChild(mk(`nav-agent-${agentId}`, `agent:${agentId}`, agentId, "sub", count));
        }
      };

      let currentNorm = null;
      const render = (norm) => {
        currentNorm = norm;
        setActiveNav();

        const list =
          state.view === "main" ? norm.main
          : state.view.startsWith("agent:") ? (norm.agents[state.view.split(":")[1]] || []).map((e,i)=>({...e,_source:`agent:${state.view.split(":")[1]}`,_i:i,_t:parseTs(e.ts)}))
          : norm.all;

        const out = [];
        for (const e of list) out.push(eventCard(e));
        $("timeline").innerHTML = out.join("");

        document.querySelectorAll("button[data-copy]").forEach(btn => {
          btn.addEventListener("click", async () => {
            try {
              await navigator.clipboard.writeText(btn.getAttribute("data-copy"));
              btn.textContent = "Copied";
              setTimeout(() => { btn.textContent = "Copy JSON"; }, 900);
            } catch (e) {
              btn.textContent = "Copy failed";
              setTimeout(() => { btn.textContent = "Copy JSON"; }, 900);
            }
          });
        });

        const label =
          state.view === "all" ? "All events (merged timeline)"
          : state.view === "main" ? "Main session"
          : `Subagent ${state.view.split(":")[1]}`;
        $("title").textContent = label;
      };

      const hookUi = () => {
        $("btnExpand").addEventListener("click", () => document.querySelectorAll("details").forEach(d => d.open = true));
        $("btnCollapse").addEventListener("click", () => document.querySelectorAll("details").forEach(d => d.open = false));
      };

      $("timeline").innerHTML = '<div class="event"><div class="event-header"><span class="etype">loading</span><span class="summary">Fetching session data\u2026</span></div></div>';

      fetch("/admin/api/replay/payload" + location.search, { credentials: "same-origin" }).then(async (r) => {
        const txt = await r.text();
        let j = null;
        try { j = txt ? JSON.parse(txt) : {}; } catch(e){ j = { raw: txt }; }
        if (!r.ok) {
          const msg = (j && j.detail) ? JSON.stringify(j.detail) : (j ? JSON.stringify(j) : "HTTP " + r.status);
          $("pillBucket").textContent = "";
          $("pillSession").textContent = "";
          $("timeline").innerHTML = '<div class="event"><div class="event-header"><span class="etype">error</span><span class="summary">Failed to load replay payload</span><span class="ts">HTTP ' + r.status + '</span></div><div class="text">' + escapeHtml(msg) + '</div></div>';
          return;
        }
        payload = j || {};
        $("pillBucket").textContent = "bucket: " + (payload.bucket ?? "");
        $("pillSession").textContent = "session: " + (payload.session_id ?? "");
        setViewFromQuery();
        const norm = normalize();
        buildSidebar(norm);
        hookUi();
        render(norm);
      }).catch((e) => {
        const msg = e && e.message ? e.message : String(e);
        $("timeline").innerHTML = '<div class="event"><div class="event-header"><span class="etype">error</span><span class="summary">Replay UI error</span></div><div class="text">' + escapeHtml(msg) + '</div></div>';
      });
    </script>
  </body>
</html>"""

