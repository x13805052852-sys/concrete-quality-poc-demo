import assert from "node:assert/strict";
import { once } from "node:events";
import { execFileSync, spawn } from "node:child_process";
import { cp, mkdir, mkdtemp, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

test("放行只使用当前有效质检，调整模拟和失败复检均不会放行", { timeout: 25_000 }, async (t) => {
  const work = await mkdtemp(join(tmpdir(), "concrete-workflow-"));
  let server;
  t.after(async () => {
    if (server && server.exitCode === null && server.signalCode === null) {
      const closed = once(server, "close");
      server.kill();
      await closed;
    }
    await rm(work, { recursive: true, force: true });
  });
  await cp(new URL("../server.mjs", import.meta.url), join(work, "server.mjs"));
  await cp(new URL("../cockpit-a.html", import.meta.url), join(work, "cockpit-a.html"));
  await cp(new URL(".", import.meta.url), join(work, "local-agent"), { recursive: true });
  await cp(new URL("../data/c30-rule-dataset.json", import.meta.url), join(work, "data", "c30-rule-dataset.json"));
  await writeFile(join(work, ".env"), "TEST_PRIVATE_VALUE=fixture-only\n");
  await mkdir(join(work, "assets"));
  await writeFile(join(work, "assets", "fixture.png"), "public fixture");
  await symlink(join(work, ".env"), join(work, "assets", "redirect.png"));
  execFileSync(process.env.PYTHON || "python3", ["local-agent/db/seed_demo_db.py"], { cwd: work });

  server = spawn(process.execPath, ["server.mjs"], {
    cwd: work,
    env: { ...process.env, GLM_API_KEY: "", PORT: "0" },
    stdio: ["ignore", "pipe", "pipe"]
  });
  const address = await new Promise((resolve, reject) => {
    let output = "";
    server.on("error", reject);
    server.on("exit", code => reject(new Error(`服务提前退出 (${code})\n${output}`)));
    server.stderr.on("data", chunk => { output += chunk; });
    server.stdout.on("data", chunk => {
      output += chunk;
      const address = output.match(/Quality Agent cockpit running at (http:\/\/127\.0\.0\.1:\d+)/)?.[1];
      if (address) resolve(address);
    });
  });

  for (const entry of ["/", "/assets/fixture.png", "/local-agent/eval-result.json"]) {
    const response = await fetch(address + entry, { method: "HEAD" });
    assert.equal(response.status, 200, entry);
    assert.equal(response.headers.get("x-content-type-options"), "nosniff");
  }
  for (const entry of ["/.env", "/server.mjs", "/local-agent/agent.mjs", "/local-agent/db/quality-agent-demo.sqlite", "/assets/redirect.png"]) {
    const response = await fetch(address + entry);
    assert.equal(response.status, 404, entry);
    assert.deepEqual(await response.json(), { ok: false, error: "Not found" });
  }

  async function request(path, body, expectedStatus = 200) {
    const options = { signal: AbortSignal.timeout(6_000) };
    if (body) Object.assign(options, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    });
    const response = await fetch(address + path, options);
    const data = await response.json();
    assert.equal(response.status, expectedStatus, data.error);
    return data;
  }

  const normalId = "C30-20260827-010";
  const dryId = "C30-20260827-009";
  const wetId = "C30-20260827-007";
  const run = async batchId => (await request("/api/run-agent", { batchId })).ledger;
  const act = (ledger, actionType, status, readings) => request("/api/hitl-action", {
    batchId: ledger.batchId, ledgerId: ledger.ledgerId, actionType, readings
  }, status);
  const history = async batchId => (await request(`/api/hitl-actions?batchId=${batchId}`)).actions;
  const status = async batchId => (await request("/api/batches")).batches.find(batch => batch.batchId === batchId).status;

  assert.equal(await status(normalId), "待检");
  const normal = await run(normalId);
  assert.equal(normal.status, "待放行");
  const superseding = await run(normalId);
  await act(normal, "release", 409);
  assert.equal((await history(normalId)).length, 0);
  const results = await Promise.all([act(superseding, "release"), act(superseding, "release")]);
  assert.ok(results.every(result => result.releaseUpdate.status === "已放行"));
  assert.equal((await history(normalId)).filter(action => action.action_type === "release").length, 1);
  assert.equal((await run(normalId)).ledgerId, superseding.ledgerId);
  assert.equal(await status(normalId), "已放行");

  const wet = await run(wetId);
  assert.equal(wet.status, "待复检");
  await act(wet, "release", 409);
  assert.equal((await act(wet, "manual")).releaseUpdate.status, "已转人工");
  await act(wet, "release", 409);

  const dry = await run(dryId);
  assert.equal(dry.status, "待复检");
  await act(dry, "release", 409);
  await request("/api/execute-action", { batchId: dryId, action: "extend_mixing", magnitude: 30 });
  assert.equal(await status(dryId), "待复检");
  await act(dry, "release", 409);
  const readings = { slump: 180, spread: 550, slumpTime: 3.5, pasteRichness: 16 };
  await act(dry, "retest", 409, readings);
  await act(dry, "manual");
  await act(dry, "retest", 400, { ...readings, spread: null });
  const failed = await act(dry, "retest", 200, { ...readings, spread: 445 });
  assert.deepEqual(failed.action.evidence.failedMetrics, ["spread"]);
  assert.equal(failed.releaseUpdate.status, "已转人工");
  await act(dry, "release", 409);
  const passed = await act(dry, "retest", 200, readings);
  assert.equal(passed.releaseUpdate.status, "复检合格待放行");
  assert.equal((await act(dry, "release")).action.evidence.basis, "复检合格");
  const final = (await request("/api/ledger")).ledger.find(row => row.id === dry.ledgerId);
  assert.equal(final.final_judgement, "异常待确认");
  assert.equal(final.release_status, "已放行");
  assert.equal(final.release_basis, "复检合格");
  assert.deepEqual((await history(dryId)).map(action => action.action_type), [
    "simulate:extend_mixing", "manual", "retest", "retest", "release"
  ]);
});
