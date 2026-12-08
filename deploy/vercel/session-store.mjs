import { AsyncLocalStorage } from "node:async_hooks";
import { createHmac, timingSafeEqual } from "node:crypto";
import { readFileSync } from "node:fs";

const activeSession = new AsyncLocalStorage();
const sessionKey = readFileSync(new URL("../preview-session-key.txt", import.meta.url));
const maxRecords = 200;

function sign(data) {
  return createHmac("sha256", sessionKey).update(JSON.stringify(data)).digest();
}

export function withSession(capsule, rules, handler) {
  const session = { data: { events: [], ledger: [], actions: [], logs: [] }, rules, changed: false };
  if (capsule?.data && typeof capsule.signature === "string" && /^[a-f0-9]{64}$/.test(capsule.signature)) {
    if (timingSafeEqual(sign(capsule.data), Buffer.from(capsule.signature, "hex"))) session.data = capsule.data;
  }
  return activeSession.run(session, handler);
}

export function sessionChanges() {
  const session = activeSession.getStore();
  if (!session?.changed) return undefined;
  return { data: session.data, signature: sign(session.data).toString("hex") };
}

function rows(table) {
  return activeSession.getStore().data[table];
}

function append(table, fields) {
  activeSession.getStore().changed = true;
  const list = rows(table);
  const row = { id: (list.at(-1)?.id ?? 0) + 1, ...fields };
  list.push(row);
  if (list.length > maxRecords) list.shift();
  return row;
}

export function appendEvent(stage, message, details) {
  return append("events", { stage, message, details, at: new Date().toISOString() });
}

export function queryEvents() {
  return rows("events");
}

export function insertLedgerRecord(record) {
  const previous = rows("ledger").findLast(row => row.batch_id === record.batchId);
  if (previous?.release_status === "已放行") {
    return { ok: true, ledgerId: previous.id, batchId: record.batchId, runAt: previous.run_at,
      status: previous.release_status, releaseTime: previous.release_time };
  }
  const runAt = new Date().toISOString();
  const fields = Object.fromEntries(
    Object.entries(record).map(([key, value]) => [
      key.replace(/[A-Z]/g, letter => "_" + letter.toLowerCase()), value
    ])
  );
  const status = record.releaseEligible ? "待放行" : "待复检";
  const row = append("ledger", { ...fields, run_at: runAt, release_status: status, release_time: null });
  return { ok: true, ledgerId: row.id, batchId: record.batchId, runAt, status };
}

function evaluateRetest(grade, readings) {
  const metrics = ["slump", "spread", "slumpTime", "pasteRichness"];
  if (!readings || metrics.some(metric => !Number.isFinite(readings[metric]) || readings[metric] < 0)) return null;
  const rules = activeSession.getStore().rules.filter(rule => rule.concreteGrade === grade);
  const failedMetrics = metrics.filter(metric => {
    const rule = rules.find(candidate => candidate.metric === metric);
    if (!rule || (rule.minValue == null && rule.maxValue == null)) return true;
    const value = readings[metric];
    return (rule.minValue != null && value < rule.minValue) || (rule.maxValue != null && value > rule.maxValue);
  });
  return { readings: Object.fromEntries(metrics.map(metric => [metric, readings[metric]])), failedMetrics };
}

export function applyHitlAction({ batchId, ledgerId, actionType, operator, remark, readings }) {
  const row = rows("ledger").findLast(record => record.batch_id === batchId);
  if (!row || row.id !== ledgerId) {
    return { ok: false, statusCode: 409, error: "当前批次研判已变更或尚未归档，请重新监测" };
  }
  const prior = row.release_status;
  const update = { batchId, ledgerId, status: prior, releaseTime: row.release_time };
  if (prior === "已放行") {
    if (actionType === "release") return { ok: true, releaseUpdate: update, alreadyRecorded: true };
    return { ok: false, statusCode: 409, error: "本批次已放行" };
  }

  const evidence = { ledgerId };
  let status;
  if (actionType === "release") {
    const initialPass = prior === "待放行" && row.final_judgement === "合格" && row.risk_level === "低";
    if (!initialPass && prior !== "复检合格待放行") {
      return { ok: false, statusCode: 409, error: "当前批次缺少有效合格记录，需完成复检后放行" };
    }
    evidence.basis = initialPass ? "初检合格" : "复检合格";
    status = "已放行";
  } else if (actionType === "manual") {
    if (prior === "已转人工") return { ok: true, releaseUpdate: update, alreadyRecorded: true };
    status = "已转人工";
  } else if (actionType === "retest") {
    if (!["已转人工", "复检合格待放行"].includes(prior)) {
      return { ok: false, statusCode: 409, error: "请先将批次转人工处理" };
    }
    const retest = evaluateRetest(row.concrete_grade, readings);
    if (!retest) return { ok: false, statusCode: 400, error: "请提供四项有效复检读数" };
    Object.assign(evidence, retest, { source: "演示环境人工录入" });
    status = retest.failedMetrics.length ? "已转人工" : "复检合格待放行";
  } else {
    return { ok: false, statusCode: 400, error: "不支持的人工操作" };
  }

  const createdAt = new Date().toISOString();
  const releaseTime = actionType === "release" ? createdAt : null;
  row.release_time = releaseTime;
  row.release_status = status;
  row.released_by = releaseTime ? operator : null;
  row.release_basis = evidence.basis ?? null;
  const recorded = append("actions", { batch_id: batchId, action_type: actionType, operator, remark,
    evidence, created_at: createdAt });
  return { ok: true, releaseUpdate: { ...update, status, releaseTime },
    action: { actionId: recorded.id, batchId, createdAt, evidence } };
}

export function releaseStatuses() {
  return new Map(rows("ledger").map(row => [row.batch_id, row.release_status]));
}

export function queryLedger(limit = 20) {
  const ledger = rows("ledger").slice().reverse().slice(0, Math.min(maxRecords, limit));
  return { ok: true, total: ledger.length, ledger };
}

export function insertHitlAction({ batchId, actionType, operator, remark }) {
  const createdAt = new Date().toISOString();
  const row = append("actions", { batch_id: batchId, action_type: actionType, operator, remark, created_at: createdAt });
  return { ok: true, actionId: row.id, batchId, createdAt };
}

export function queryHitlActions(batchId) {
  return { ok: true, batchId, actions: rows("actions").filter(row => row.batch_id === batchId) };
}

export function insertRunLog({ batchId, node, message, payloadJson }) {
  const row = append("logs", {
    batch_id: batchId, node, message, payload: JSON.parse(payloadJson || "{}"), run_at: new Date().toISOString()
  });
  return { ok: true, logId: row.id, batchId, runAt: row.run_at };
}

export function queryRunLogs(batchId, limit = 50) {
  const logs = rows("logs").filter(row => row.batch_id === batchId).slice(-Math.min(maxRecords, limit));
  return { ok: true, batchId, total: logs.length, logs };
}
