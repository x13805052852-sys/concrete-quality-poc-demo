"""Package the A cockpit as a Vercel Build Output API v3 deployment."""
import importlib.util
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parents[1]
DATA = "local-agent/db/quality-agent-demo.sqlite"
STATIC_ASSETS = (
    "assets/review/side.mp4",
    "assets/review/PAIR-005/front_roi.jpg",
    "assets/review/PAIR-037/front_roi.jpg",
    "assets/review/PAIR-037/result.json",
    "assets/review/PAIR-056/front_roi.png",
    "assets/mixer-discharge.mp4",
    "assets/manual-monitor.mp4",
    "assets/poster-mixer-interior.png",
    "assets/poster-mixer-discharge.png",
    "assets/poster-manual-monitor.png",
    "local-agent/eval-result.json",
)
DATABASE_LABEL = "公开 SQLite 样例快照"


def json_file(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")


def tracked_source(relative):
    return subprocess.check_output(["git", "-C", str(SOURCE), "show", f"HEAD:{relative}"])


def public_snapshot():
    result = tracked_source(DATA)
    with tempfile.TemporaryDirectory(prefix="c30-snapshot-") as temp:
        seed = Path(temp) / "demo.sqlite"
        seed.write_bytes(result)
        spec = importlib.util.spec_from_file_location("query_case", SOURCE / "local-agent/db/query_case.py")
        queries = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(queries)
        queries.DB_PATH = DATABASE_LABEL
        connection = sqlite3.connect(seed.as_uri() + "?mode=ro", uri=True)
        connection.row_factory = queries.dict_row
        try:
            summary = queries.list_batches(connection)
            if summary["total"] != 300 or {batch["dataSource"] for batch in summary["batches"]} != {"RULE_DERIVED"}:
                raise ValueError("Vercel 演示需要仓库中提交的 300 条 C30 规则样例")
            for table in ("quality_ledger", "hitl_actions", "agent_run_logs"):
                if connection.execute(f"SELECT COUNT(*) AS total FROM {table}").fetchone()["total"]:
                    raise ValueError(f"样例库包含会话数据，无法发布：{table}")
            details = {
                item["batchId"]: queries.get_batch_by_id(connection, item["batchId"])
                for item in summary["batches"]
            }
            return {
                "batchList": summary,
                "batches": details,
                "rules": {"dbPath": DATABASE_LABEL, "rules": queries.get_rules(connection)},
            }
        finally:
            connection.close()


def build_handler():
    source = (SOURCE / "server.mjs").read_text()

    def replace(old, new):
        nonlocal source
        if source.count(old) != 1:
            raise RuntimeError(f"Unexpected A service source near {old[:90]!r}")
        source = source.replace(old, new, 1)

    def replace_range(first, after, new):
        nonlocal source
        start = source.index(first)
        end = source.index(after, start)
        source = source[:start] + new + source[end:]

    replace('import http from "node:http";\n', "")
    replace('import { spawnSync } from "node:child_process";', "")
    replace('import { loadEnv } from "./local-agent/env.mjs";\n', "")
    replace('import { reviewBatchFrame } from "./local-agent/vision-replay.mjs";\n', "")
    replace_range(
        '// 加载 .env',
        'const CASES = ',
        '''import { appendEvent, queryEvents, releaseStatuses, sessionChanges, withSession } from "./local-agent/db_client.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const snapshot = JSON.parse(fs.readFileSync(path.join(__dirname, "snapshot.json"), "utf8"));
const DB_PATH = snapshot.batchList.dbPath;
const GLM_API_KEY = "";
const GLM_MODEL = "glm-4";
const previewInput = Symbol("previewInput");

''',
    )
    replace_range("const MIME_TYPES = ", "function sendJson", "")
    replace(
        "  const body = JSON.stringify(payload, null, 2);",
        "  const body = JSON.stringify({ ...payload, previewSession: sessionChanges() });",
    )
    replace(
        '    "Content-Type": "application/json; charset=utf-8",\n    "Access-Control-Allow-Origin": "*",\n',
        '    "Content-Type": "application/json; charset=utf-8",\n    "Cache-Control": "no-store",\n    "X-Content-Type-Options": "nosniff",\n',
    )
    replace('function readBody(req) {\n', '''function readBody(req) {
  if (req[previewInput] !== undefined) return Promise.resolve(JSON.stringify(req[previewInput]));
  if (req.body !== undefined) {
    if (Buffer.isBuffer(req.body)) return Promise.resolve(req.body.toString("utf8"));
    return Promise.resolve(typeof req.body === "string" ? req.body : JSON.stringify(req.body));
  }
  req.setEncoding("utf8");
''')
    replace_range("function pushEvent", "function normalizeCaseType", '''function pushEvent(stage, message, details = {}) {
  return appendEvent(stage, message, details);
}

''')
    replace_range("function runPythonJson", "function getSample", '''function getRulesFromDatabase() {
  return snapshot.rules;
}

function getBatchListFromDatabase() {
  const statuses = releaseStatuses();
  const batches = snapshot.batchList.batches.map(batch => ({ ...batch, status: statuses.get(batch.batchId) || batch.status }));
  return { ...snapshot.batchList, batches };
}

function getBatchFromDatabase(caseType) {
  const normalized = normalizeCaseType(caseType);
  const item = snapshot.batchList.batches.find(batch => batch.caseType === normalized);
  return item ? getBatchByIdFromDatabase(item.batchId) : null;
}

function getBatchByIdFromDatabase(batchId) {
  if (!Object.hasOwn(snapshot.batches, batchId)) return null;
  const payload = structuredClone(snapshot.batches[batchId]);
  const { batch, ...dbMeta } = payload;
  return { sourceKind: "sqlite", normalizedCase: payload.caseType, sampleName: `db:${payload.batchId}`,
    samplePath: payload.dbPath, batch, dbMeta };
}

''')
    replace_range("function persistLatestResult", "function hasPlaybackAlert", "")
    replace("  const visualReview = await reviewBatchFrame(batch.batchId);", "  const visualReview = null;")
    replace("  const reportPath = persistLatestResult(normalizedCase, result);\n", "")
    replace('  pushEvent("OUTPUT", `写入最新结果 ${path.basename(reportPath)}`);', '  pushEvent("OUTPUT", "研判结果已返回到当前预览会话");')
    replace("    reportPath,\n", "    reportPath: null,\n")
    replace('batchId = body.batchId || batchId;\n    }\n  }', '''batchId = body.batchId || batchId;
    }
  }
  if (batchId && !Object.hasOwn(snapshot.batches, batchId)) {
    return sendJson(res, 404, { ok: false, error: "样例批次不存在" });
  }''')
    replace_range(
        "async function serveStatic",
        '  if (req.method === "OPTIONS")',
        '''export default async function previewHandler(req, res) {
  if (req.method !== "POST" || req.headers["x-c30-preview"] !== "browser") {
    return withSession(null, snapshot.rules.rules, () => dispatch(req, res));
  }
  let envelope;
  try {
    envelope = JSON.parse(await readBody(req));
    if (!envelope || typeof envelope !== "object") throw new Error("Invalid preview request");
  } catch {
    return sendJson(res, 400, { ok: false, error: "演示会话数据无效" });
  }
  req[previewInput] = envelope.input ?? {};
  return withSession(envelope.session, snapshot.rules.rules, () => dispatch(req, res));
}

async function dispatch(req, res) {
  const url = new URL(req.url, "http://localhost");
  if (url.pathname === "/api/demo" && url.searchParams.has("route")) {
    url.pathname = "/api/" + url.searchParams.get("route");
    url.searchParams.delete("route");
  }

''',
    )
    replace("          exists: fs.existsSync(DB_PATH),\n          path: DB_PATH,\n          queryScript: DB_QUERY_SCRIPT", """          exists: true,
          path: DB_PATH,
          source: "public-sqlite-snapshot",
          ledgerStorage: "browser-preview-session" """.rstrip())
    replace('        events: eventLog', '        events: queryEvents()')
    replace(
        '      const { batchId, ledgerId, actionType, operator, remark, readings } = JSON.parse(rawBody || "{}");',
        '      const { batchId, ledgerId, actionType, readings } = JSON.parse(rawBody || "{}");',
    )
    replace(
        '      const actor = typeof operator === "string" && operator.trim() ? operator.trim() : "质检员（演示）";',
        '      const actor = "质检员（演示）";',
    )
    replace('        remark: typeof remark === "string" ? remark : "",', '        remark: "",')
    replace("      const { batchId, action, magnitude, operator } = body;", '''      const { batchId, action } = body;
      const magnitude = Number(body.magnitude);
      const operator = "演示质检员";
      if (!Object.hasOwn(snapshot.batches, batchId) || !Number.isFinite(magnitude)) {
        return sendJson(res, 400, { ok: false, error: "演示批次或调整量无效" });
      }''')
    replace('\n    service: "quality-agent-local-server",', '\n    service: "quality-agent-local-server",\n    deployment: "vercel-demo",')
    replace('\n        service: "quality-agent-local-server",', '\n        service: "quality-agent-local-server",\n        deployment: "vercel-demo",')
    replace("    await serveStatic(req, res, url);", '    sendJson(res, 404, { ok: false, error: "接口不存在" });')
    return source[:source.index("\n});\n\nserver.listen")] + "\n}\n"


def copy_static(output):
    for relative in STATIC_ASSETS:
        target = output / relative
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(tracked_source(relative))

    banner = '<p style="background:#ecf6ff;color:#23496d;padding:6px 12px;font-size:12px">Vercel 演示 · 公开 C30 样例 · 台账和日志保存在当前浏览器</p>'
    for source_name, output_name in (("cockpit-a.html", "index.html"), ("backend-console.html", "backend-console.html")):
        html = (SOURCE / source_name).read_text()
        html = html.replace('<div class="app">', '<div class="app">' + banner, 1) if output_name == "index.html" else html.replace("<body>", "<body>" + banner, 1)
        html = html.replace("</head>", '<script src="/preview-session.js"></script>\n</head>', 1)
        (output / output_name).write_text(html)
    shutil.copyfile(ROOT / "preview-session.js", output / "preview-session.js")


def main():
    output = ROOT / ".vercel/output"
    static = output / "static"
    function = output / "functions/api/demo.func"
    static.mkdir(exist_ok=True, parents=True)
    function.mkdir(exist_ok=True, parents=True)
    copy_static(static)
    json_file(function / "snapshot.json", public_snapshot())
    session_key = function / "preview-session-key.txt"
    if not session_key.exists():
        session_key.write_text(secrets.token_hex(32))
        session_key.chmod(0o600)
    (function / "index.mjs").write_text(build_handler())
    destination = function / "local-agent"
    destination.mkdir(exist_ok=True)
    agent_files = ("agent.mjs", "agent-tools.mjs", "model-params.json", "adapters")
    for relative in agent_files:
        source = SOURCE / "local-agent" / relative
        if source.is_dir():
            shutil.copytree(source, destination / relative, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".*", "__pycache__"))
        else:
            shutil.copyfile(source, destination / relative)
    shutil.copytree(SOURCE / "local-agent/samples", destination / "samples", dirs_exist_ok=True, ignore=shutil.ignore_patterns(".*"))
    shutil.copyfile(ROOT / "session-store.mjs", destination / "db_client.mjs")
    json_file(function / ".vc-config.json", {"runtime": "nodejs24.x", "handler": "index.mjs", "launcherType": "Nodejs"})
    json_file(output / "config.json", {
        "version": 3,
        "routes": [
            {"src": ".*", "headers": {"X-Content-Type-Options": "nosniff"}, "continue": True},
            {"src": "^/$", "dest": "/index.html"},
            {"src": "^/cockpit-a\\.html$", "dest": "/index.html"},
            {"src": "^/api/((?!demo$)[a-z/-]+)$", "dest": "/api/demo?route=$1"},
            {"handle": "filesystem"},
        ],
    })


if __name__ == "__main__":
    main()
