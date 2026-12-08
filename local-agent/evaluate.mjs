#!/usr/bin/env node
// 评估批次研判与工作性预测。默认样例来自规则生成的 SQLite 数据库。
import { spawnSync } from "node:child_process";
import { parseArgs } from "node:util";
import { fileURLToPath, pathToFileURL } from "node:url";
import path from "node:path";
import fs from "node:fs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = __dirname;
const DB_QUERY_SCRIPT = path.join(ROOT, "db", "query_case.py");

// 加载项目根 .env（若存在），让 evaluate 默认走 GLM 研判，与 server.mjs 行为一致。
// 也可临时用 GLM_API_KEY=xxx node evaluate.mjs 覆盖。
try {
  const { loadEnv } = await import(pathToFileURL(path.join(ROOT, "env.mjs")).href);
  loadEnv();
} catch {
  // env.mjs 缺失时忽略，走规则降级
}

// 6 类根因 + none（与 agent.mjs ROOT_CAUSE_CATEGORIES 对齐）
const ROOT_CATEGORIES = [
  "lump_tight",
  "segregation_loose",
  "mix_deviation",
  "material_abnormal",
  "current_abnormal",
  "drywet_abnormal",
  "data_insufficient",
  "none",
];

function runPythonJson(scriptPath, args = []) {
  const res = spawnSync(process.env.PYTHON || "python3", [scriptPath, ...args], {
    encoding: "utf-8",
    cwd: ROOT,
  });
  if (res.status !== 0) {
    throw new Error(`python3 ${scriptPath} ${args.join(" ")} failed: ${res.stderr}`);
  }
  return JSON.parse(res.stdout);
}

function listAllBatchIds() {
  const payload = runPythonJson(DB_QUERY_SCRIPT, ["--list"]);
  return payload.batches.map((b) => b.batchId);
}

function loadBatchById(batchId) {
  const payload = runPythonJson(DB_QUERY_SCRIPT, ["--batch-id", batchId]);
  return payload;
}

// ---------- 指标计算 ----------

function confusionMatrix(labels, yTrue, yPred) {
  const matrix = {};
  for (const t of labels) {
    matrix[t] = {};
    for (const p of labels) matrix[t][p] = 0;
  }
  for (let i = 0; i < yTrue.length; i++) {
    const t = yTrue[i] ?? "__missing__";
    const p = yPred[i] ?? "__missing__";
    if (!matrix[t]) matrix[t] = {};
    matrix[t][p] = (matrix[t][p] || 0) + 1;
  }
  return matrix;
}

function binaryMetrics(yTrue, yPred, positive) {
  let tp = 0, fp = 0, fn = 0, tn = 0;
  for (let i = 0; i < yTrue.length; i++) {
    const t = yTrue[i] === positive;
    const p = yPred[i] === positive;
    if (t && p) tp++;
    else if (!t && p) fp++;
    else if (t && !p) fn++;
    else tn++;
  }
  const accuracy = (tp + tn) / (yTrue.length || 1);
  const precision = tp / (tp + fp || 1);
  const recall = tp / (tp + fn || 1);
  const f1 = 2 * precision * recall / (precision + recall || 1);
  return { tp, fp, fn, tn, accuracy, precision, recall, f1 };
}

function macroF1(labels, yTrue, yPred) {
  let f1Sum = 0;
  let supported = 0;
  const perClass = [];
  for (const c of labels) {
    const support = yTrue.filter((t) => t === c).length;
    if (support === 0) continue; // 未出现在 ground truth 的类别不计入 macro
    supported++;
    let tp = 0, fp = 0, fn = 0;
    for (let i = 0; i < yTrue.length; i++) {
      if (yTrue[i] === c && yPred[i] === c) tp++;
      else if (yTrue[i] !== c && yPred[i] === c) fp++;
      else if (yTrue[i] === c && yPred[i] !== c) fn++;
    }
    const precision = tp / (tp + fp || 1);
    const recall = tp / (tp + fn || 1);
    const f1 = 2 * precision * recall / (precision + recall || 1);
    f1Sum += f1;
    perClass.push({ category: c, support, precision, recall, f1 });
  }
  return { macroF1: f1Sum / (supported || 1), perClass };
}

function regressionMetrics(yTrue, yPred) {
  const n = yTrue.length;
  if (n === 0) return { mae: null, rmse: null, r2: null, n: 0 };
  let sumAbs = 0, sumSq = 0;
  const meanTrue = yTrue.reduce((a, b) => a + b, 0) / n;
  let ssRes = 0, ssTot = 0;
  for (let i = 0; i < n; i++) {
    const err = yPred[i] - yTrue[i];
    sumAbs += Math.abs(err);
    sumSq += err * err;
    ssRes += err * err;
    ssTot += (yTrue[i] - meanTrue) ** 2;
  }
  return {
    mae: sumAbs / n,
    rmse: Math.sqrt(sumSq / n),
    r2: ssTot === 0 ? 0 : 1 - ssRes / ssTot,
    n,
  };
}

const MODES = ["rules", "glm", "glm-tools"];
const BINARY_LABELS = ["合格", "异常"];

function describeDemoBatch(batchId) {
  const payload = loadBatchById(batchId);
  const raw = payload.rawRows.productionBatch;
  return {
    batch: payload.batch,
    rules: payload.rules,
    dbMeta: { currentPoints: payload.currentPoints, dailyAvgA: payload.dailyAvgA },
    reference: {
      judgement: payload.caseType === "qualified" ? "合格" : "异常",
      rootCause: raw.root_cause_category || (payload.caseType === "qualified" ? "none" : "mix_deviation"),
      slump: raw.measured_slump,
      spread: raw.measured_spread
    }
  };
}

function loadIndependentDataset(filename) {
  const { provenance, batches } = JSON.parse(fs.readFileSync(filename, "utf8"));
  if (typeof provenance !== "string" || !provenance.trim() || !Array.isArray(batches) || !batches.length) {
    throw new Error("独立评估文件必须提供 provenance 和非空 batches");
  }
  const ids = new Set();
  for (const { batch, reference } of batches) {
    if (typeof batch?.batchId !== "string" || !batch.batchId.trim() || ids.has(batch.batchId)
        || !BINARY_LABELS.includes(reference?.judgement)
        || (reference.rootCause != null && !ROOT_CATEGORIES.includes(reference.rootCause))
        || (reference.slump != null && !Number.isFinite(reference.slump))
        || (reference.spread != null && !Number.isFinite(reference.spread))) {
      throw new Error("评估批次号必须唯一，判定、根因及实测字段须符合约定");
    }
    ids.add(batch.batchId);
  }
  return { source: "external-labelled", provenance, batches };
}

function summarize(records) {
  const yTrue = records.map(r => r.truthLabel);
  const yPred = records.map(r => r.predLabel);
  const roots = records.filter(r => r.truthRootCause);
  const measured = records.filter(r => Number.isFinite(r.measuredSlump) && Number.isFinite(r.predSlump));
  const glm = records.filter(r => r.engine === "glm").length;
  return {
    validBatches: records.length,
    engine: { glm, rule: records.length - glm, glmKeyConfigured: !!process.env.GLM_API_KEY },
    binary: { ...binaryMetrics(yTrue, yPred, "异常"), matrix: confusionMatrix(BINARY_LABELS, yTrue, yPred) },
    rootCause: {
      n: roots.length,
      ...macroF1(ROOT_CATEGORIES, roots.map(r => r.truthRootCause), roots.map(r => r.predRootCause)),
      matrix: confusionMatrix(ROOT_CATEGORIES, roots.map(r => r.truthRootCause), roots.map(r => r.predRootCause))
    },
    slumpRegression: regressionMetrics(measured.map(r => r.measuredSlump), measured.map(r => r.predSlump)),
    toolCalls: records.reduce((sum, r) => sum + r.toolCalls, 0),
    gateOverrides: records.filter(r => r.gateOverrodeDecision).length,
    meanLatencyMs: records.reduce((sum, r) => sum + r.latencyMs, 0) / Math.max(1, records.length),
    tokens: records.reduce((sum, r) => sum + r.tokens, 0)
  };
}

async function evaluateMode(samples, mode, runQualityAgent) {
  if (mode !== "rules" && !process.env.GLM_API_KEY) {
    return { mode, status: "skipped", reason: "GLM_API_KEY 未配置", totalBatches: samples.length };
  }
  const records = [];
  for (const { batch, reference, rules, dbMeta } of samples) {
    const result = await runQualityAgent(batch, { rules, dbMeta, decisionMode: mode, persistRunLogs: false, simulateLatency: false });
    const meta = result.decisionMeta;
    const estimateAvailable = result.predictions.estimateAvailable;
    records.push({
      batchId: batch.batchId,
      truthLabel: reference.judgement,
      predLabel: result.decision.qualityJudgement === "合格" ? "合格" : "异常",
      truthRootCause: reference.rootCause ?? null,
      predRootCause: result.decision.rootCauseCategory,
      measuredSlump: reference.slump ?? null,
      predSlump: estimateAvailable ? result.predictions.slump : null,
      measuredSpread: reference.spread ?? null,
      predSpread: estimateAvailable ? result.predictions.spread : null,
      engine: meta.decisionEngine,
      modelJudgement: meta.modelJudgement,
      model: meta.glmModel ?? null,
      gateOverrodeDecision: meta.reviewGateOverrodeDecision,
      fallbackReason: meta.decisionEngine === "rule-fallback" ? meta.reason : null,
      evidenceCount: result.decision.keyEvidence.length,
      toolCalls: meta.toolCalls.length,
      tokens: meta.tokenUsage?.total_tokens ?? 0,
      latencyMs: result.runMeta.totalDurationMs
    });
  }
  const metrics = summarize(records);
  const status = mode === "rules" || metrics.engine.glm === samples.length
    ? "completed" : metrics.engine.glm ? "partial" : "fallback-only";
  return { mode, status, totalBatches: samples.length, ...metrics, records };
}

async function main() {
  const { values } = parseArgs({ options: {
    compare: { type: "boolean" }, mode: { type: "string" }, limit: { type: "string" },
    dataset: { type: "string" }, json: { type: "string" }
  } });
  const mode = values.mode ?? "rules";
  if (!MODES.includes(mode) || (values.compare && values.mode)) {
    throw new Error("使用 --compare 或 --mode rules|glm|glm-tools");
  }
  const limit = values.limit === undefined ? undefined : Number(values.limit);
  if (limit !== undefined && (!Number.isInteger(limit) || limit < 1)) throw new Error("--limit 必须为正整数");

  const dataset = values.dataset
    ? loadIndependentDataset(values.dataset)
    : { source: "rule-derived", provenance: "SQLite 五档规则生成样例", batches: listAllBatchIds().slice(0, limit).map(describeDemoBatch) };
  const samples = dataset.batches.slice(0, limit);
  const { runQualityAgent } = await import(pathToFileURL(path.join(ROOT, "agent.mjs")).href);
  const modes = values.compare ? MODES : [mode];
  const results = {};
  for (const key of modes) results[key] = await evaluateMode(samples, key, runQualityAgent);
  const { source, provenance } = dataset;
  const metadata = { evaluatedAt: new Date().toISOString(), dataset: { source, provenance, sampleCount: samples.length } };
  let summary = { ...metadata, ...results[mode] };
  if (values.compare) {
    const idsWithoutTools = new Set(results.glm.records?.filter(r => r.engine === "glm").map(r => r.batchId));
    const paired = new Set((results["glm-tools"].records ?? [])
      .filter(r => r.engine === "glm" && idsWithoutTools.has(r.batchId)).map(r => r.batchId));
    summary = { ...metadata, groups: results, paired: { n: paired.size, metrics: paired.size
      ? Object.fromEntries(modes.map(key => [key, summarize(results[key].records.filter(r => paired.has(r.batchId)))]))
      : null } };
  }

  console.log(`评估数据：${provenance}（${source}，${samples.length} 批次）`);
  for (const [key, result] of Object.entries(results)) {
    if (result.status === "skipped") {
      console.log(`${key}: 未运行（${result.reason}）`);
    } else {
      console.log(`${key}: ${result.status} · F1 ${result.binary.f1.toFixed(3)} · GLM ${result.engine.glm}/${result.totalBatches} · 工具调用 ${result.toolCalls}`);
    }
  }
  if (values.compare) console.log(`两组 GLM 均完成且可配对的批次：${summary.paired.n}`);
  if (values.json) fs.writeFileSync(values.json, JSON.stringify(summary, null, 2) + "\n", "utf8");
}

main().catch(error => {
  console.error("评估失败:", error.message);
  process.exitCode = 1;
});
