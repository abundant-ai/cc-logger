from __future__ import annotations

import argparse
import json
import socketserver
import sys
from http.server import BaseHTTPRequestHandler
from typing import Any, Optional

import boto3
from botocore.exceptions import ClientError

from cc_logger.auth.main import _load_config as _load_auth_config


def _read_s3_text(*, s3: Any, bucket: str, key: str) -> str:
    obj = s3.get_object(Bucket=bucket, Key=key)
    body = obj.get("Body")
    data = body.read() if body is not None else b""
    return data.decode("utf-8", errors="replace")


def _list_s3_keys(*, s3: Any, bucket: str, prefix: str) -> list[str]:
    keys: list[str] = []
    token: Optional[str] = None
    while True:
        kwargs: dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        resp = s3.list_objects_v2(**kwargs)
        for obj in resp.get("Contents", []) or []:
            k = obj.get("Key")
            if isinstance(k, str) and k:
                keys.append(k)
        if resp.get("IsTruncated") is True:
            token = resp.get("NextContinuationToken")
            continue
        break
    return sorted(set(keys))


def _parse_jsonl(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            out.append(json.loads(ln))
        except Exception:
            out.append({"type": "parse_error", "raw": ln})
    return out


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="cc-logger replay", add_help=True)
    p.add_argument("--bucket", required=True)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("session_id")
    args = p.parse_args(argv)

    bucket = str(args.bucket).strip()
    session_id = str(args.session_id).strip()
    if not bucket or not session_id:
        return 2

    cfg = _load_auth_config()
    v = cfg.get("user_id")
    user_id = v.strip() if isinstance(v, str) and v.strip() else None
    if not user_id:
        print("ERROR: missing user_id. Re-run: cc-logger auth", file=sys.stderr)
        return 2

    # Find the session under: <user_id>/claude-projects/<project>/<session-id>/transformed-logs/session.jsonl
    prefix = f"{user_id}/claude-projects/"

    session = boto3.session.Session()
    s3 = session.client("s3", region_name=session.region_name)

    matches = [k for k in _list_s3_keys(s3=s3, bucket=bucket, prefix=prefix) if f"/{session_id}/transformed-logs/session.jsonl" in k]
    if len(matches) != 1:
        if not matches:
            print(
                "ERROR: transformed logs not found in S3.\n"
                f"- bucket: {bucket}\n"
                f"- searched under: s3://{bucket}/{prefix}\n"
                f"- session_id: {session_id}\n",
                file=sys.stderr,
            )
        else:
            print(
                "ERROR: session_id is ambiguous in S3.\n"
                f"- bucket: {bucket}\n"
                f"- session_id: {session_id}\n"
                f"- matches: {len(matches)}\n",
                file=sys.stderr,
            )
        return 2

    main_key = matches[0]
    sub_prefix = main_key.rsplit("/transformed-logs/session.jsonl", 1)[0] + "/transformed-logs/subagents/"

    main_events = _parse_jsonl(_read_s3_text(s3=s3, bucket=bucket, key=main_key))

    sub_keys = [k for k in _list_s3_keys(s3=s3, bucket=bucket, prefix=sub_prefix) if k.endswith("_session.jsonl")]
    subagents: dict[str, list[dict[str, Any]]] = {}
    for k in sub_keys:
        name = k.rsplit("/", 1)[-1]  # <agentId>_session.jsonl
        agent_id = name[: -len("_session.jsonl")] if name.endswith("_session.jsonl") else name
        subagents[agent_id] = _parse_jsonl(_read_s3_text(s3=s3, bucket=bucket, key=k))

    payload = {
        "bucket": bucket,
        "session_id": session_id,
        "main_key": main_key,
        "subagent_keys": sub_keys,
        "events": main_events,
        "subagents": subagents,
    }

    html = """<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>cc-logger replay</title>
    <style>
      :root {
        /* Claude-ish dark gray theme (minimal) */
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
        const type = e.type ?? "unknown";
        if (type === "user_prompt") return "User prompt";
        if (type === "user_interrupt") return "User interrupt";
        if (type === "assistant_text") return "Assistant message";
        if (type === "assistant_thinking") return "Assistant thinking";
        if (type === "system_message") return "System message";
        // Tool events: avoid repeating tool name (it's already in `type`).
        if (type === "tool_call") return (e.tool_name ?? "tool_call");
        if (type === "tool_result") return (e.tool_name ?? "tool_result");
        if (type === "summary") return "Summary";
        if (type === "file_history_snapshot") return "File snapshot";
        if (type === "local_command") return "Local command event";
        if (type === "meta_user") return "Meta user event";
        return type;
      };

      const category = (e) => {
        const t = e.type ?? "";
        if (t.startsWith("user")) return "user";
        if (t.startsWith("assistant")) return "assistant";
        if (t.startsWith("system")) return "other";
        if (t.startsWith("tool")) return "tool";
        return "other";
      };

      const eventCard = (e) => {
        const t = e.type ?? "unknown";
        const ts = e.ts ?? "";
        const src = e._source ?? "main";

        const model = e.model ? `<span class="source">model:${escapeHtml(e.model)}</span>` : "";
        const stop = e.stop_reason ? `<span class="source">stop:${escapeHtml(e.stop_reason)}</span>` : "";

        const head = `
          <div class="event-header">
            <span class="etype">${escapeHtml(t)}</span>
            <span class="source">${escapeHtml(src)}</span>
            ${model}
            ${stop}
            <span class="summary">${escapeHtml(summarize(e))}</span>
            <span class="ts">${escapeHtml(ts)}</span>
          </div>`;

        const text = e.text ?? e.content ?? "";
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
      let state = {
        view: "all", // all | main | agent:<id>
      };

      const normalize = () => {
        const main = (payload.events || []).map((e, i) => ({...e, _source: "main", _i: i, _t: parseTs(e.ts)}));
        const agents = payload.subagents || {};
        const sub = Object.entries(agents).flatMap(([agentId, events]) => {
          return (events || []).map((e, i) => ({...e, _source: `agent:${agentId}`, _i: i, _t: parseTs(e.ts)}));
        });
        const all = main.concat(sub);
        // Stable-ish ordering: timestamp first if present, otherwise group after.
        all.sort((a,b) => {
          if (a._t !== null && b._t !== null) return a._t - b._t;
          if (a._t !== null) return -1;
          if (b._t !== null) return 1;
          // fallback consistent ordering
          if (a._source !== b._source) return a._source.localeCompare(b._source);
          return (a._i ?? 0) - (b._i ?? 0);
        });
        return { main, all, agents };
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

        const mk = (id, href, label, dotClass, count) => {
          const a = document.createElement("a");
          a.id = id;
          a.href = href;
          a.innerHTML = `<span class="dot ${dotClass}"></span><span>${escapeHtml(label)}</span><span class="badge">${count}</span>`;
          a.addEventListener("click", (ev) => {
            ev.preventDefault();
            state.view = href.includes("view=main") ? "main"
              : href.includes("view=all") ? "all"
              : href.includes("view=agent:") ? href.split("view=")[1]
              : "all";
            history.replaceState(null, "", href);
            render(norm);
          });
          return a;
        };

        navViews.appendChild(mk("nav-all", "?view=all", "All (merged)", "main", norm.all.length));
        navViews.appendChild(mk("nav-main", "?view=main", "Main session", "main", norm.main.length));

        const agentIds = Object.keys(norm.agents || {}).sort();
        for (const agentId of agentIds) {
          const count = (norm.agents[agentId] || []).length;
          navAgents.appendChild(mk(`nav-agent-${agentId}`, `?view=agent:${agentId}`, agentId, "sub", count));
        }
      };

      const passes = (_e) => true;

      let currentNorm = null;
      const render = (norm) => {
        currentNorm = norm;
        setActiveNav();

        const list =
          state.view === "main" ? norm.main
          : state.view.startsWith("agent:") ? (norm.agents[state.view.split(":")[1]] || []).map((e,i)=>({...e,_source:`agent:${state.view.split(":")[1]}`,_i:i,_t:parseTs(e.ts)}))
          : norm.all;

        const out = [];
        for (const e of list) {
          if (passes(e)) out.push(eventCard(e));
        }
        $("timeline").innerHTML = out.join("");

        // attach copy handlers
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

      const setViewFromQuery = () => {
        const params = new URLSearchParams(location.search);
        const v = params.get("view") || "all";
        if (v === "main" || v === "all" || v.startsWith("agent:")) state.view = v;
      };

      const hookUi = () => {
        $("btnExpand").addEventListener("click", () => document.querySelectorAll("details").forEach(d => d.open = true));
        $("btnCollapse").addEventListener("click", () => document.querySelectorAll("details").forEach(d => d.open = false));
      };

      fetch("/api/session").then(r => r.json()).then(j => {
        payload = j;
        $("pillBucket").textContent = `bucket: ${payload.bucket}`;
        $("pillSession").textContent = `session: ${payload.session_id}`;
        setViewFromQuery();
        const norm = normalize();
        buildSidebar(norm);
        hookUi();
        render(norm);
      });
    </script>
  </body>
</html>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/" or self.path.startswith("/?"):
                b = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return

            if self.path == "/api/session":
                b = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
                return

            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # quiet
            return

    host = str(args.host)
    port = int(args.port)
    with socketserver.TCPServer((host, port), Handler) as httpd:
        print(f"Serving replay UI: http://{host}:{port}", file=sys.stderr)
        httpd.serve_forever()

    return 0

