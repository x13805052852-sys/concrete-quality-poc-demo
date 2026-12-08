#!/usr/bin/env python3
"""数据库写操作和台账查询脚本。"""
import argparse
import json
import math
import sqlite3
from datetime import datetime, timedelta


def dict_row(cursor, row):
    return {cursor.description[idx][0]: value for idx, value in enumerate(row)}


def connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = dict_row
    return conn


def now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def insert_ledger(args):
    conn = connect(args.db)
    conn.execute("BEGIN IMMEDIATE")
    released = conn.execute(
        "SELECT id, run_at, release_time FROM quality_ledger WHERE batch_id = ? AND release_status = '已放行' ORDER BY id DESC LIMIT 1",
        (args.batch_id,),
    ).fetchone()
    if released:
        conn.close()
        return {"ok": True, "ledgerId": released["id"], "batchId": args.batch_id,
                "runAt": released["run_at"], "status": "已放行", "releaseTime": released["release_time"]}

    run_at = now_iso()
    status = "待放行" if args.release_eligible else "待复检"
    cur = conn.execute(
        """
        INSERT INTO quality_ledger
          (batch_id, plant, line, concrete_grade, production_time,
           visual_conclusion, current_conclusion, mix_conclusion,
           slump, spread, slump_time, paste_richness,
           current_avg_a, water_cement_ratio, paste_aggregate_ratio, root_cause_category,
           risk_level, final_judgement, action_suggestion,
           decision_engine, glm_model, glm_latency_ms, total_duration_ms,
           run_at, release_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (args.batch_id, args.plant, args.line, args.grade, args.production_time,
         args.visual, args.current, args.mix,
         float(args.slump), float(args.spread), float(args.slump_time), float(args.paste_rich),
         float(args.current_avg) if args.current_avg else None,
         float(args.water_cement) if args.water_cement else None,
         float(args.paste_agg) if args.paste_agg else None,
         args.root_cause_category or None,
         args.risk, args.judgement, args.action,
         args.engine, args.glm_model or None,
         int(args.glm_latency) if args.glm_latency else None,
         int(args.total_duration) if args.total_duration else None,
         run_at, status),
    )
    conn.commit()
    ledger_id = cur.lastrowid
    conn.close()
    return {"ok": True, "ledgerId": ledger_id, "batchId": args.batch_id, "runAt": run_at, "status": status}


def insert_hitl(args):
    conn = connect(args.db)
    created_at = now_iso()
    cur = conn.execute(
        """
        INSERT INTO hitl_actions (batch_id, action_type, operator, remark, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (args.batch_id, args.action_type, args.operator, args.remark, created_at),
    )
    conn.commit()
    action_id = cur.lastrowid
    conn.close()
    return {"ok": True, "actionId": action_id, "batchId": args.batch_id, "createdAt": created_at}


def evaluate_retest(conn, grade, readings):
    metrics = ("slump", "spread", "slumpTime", "pasteRichness")
    if not isinstance(readings, dict) or any(
        type(readings.get(metric)) not in (float, int) or not math.isfinite(readings[metric])
        or readings[metric] < 0 for metric in metrics
    ):
        return None
    rules = {
        row["metric"]: row for row in conn.execute(
            "SELECT metric, min_value, max_value FROM quality_rules WHERE concrete_grade = ?",
            (grade,),
        )
    }
    failed = []
    for metric in metrics:
        bounds = rules.get(metric)
        if not bounds or all(value is None for value in (bounds["min_value"], bounds["max_value"])):
            failed.append(metric)
            continue
        value = readings[metric]
        if ((bounds["min_value"] is not None and value < bounds["min_value"])
                or (bounds["max_value"] is not None and value > bounds["max_value"])):
            failed.append(metric)
    return {"readings": {metric: readings[metric] for metric in metrics}, "failedMetrics": failed}


def apply_hitl(args):
    data = json.loads(args.payload)
    batch_id = data["batchId"]
    ledger_id = data["ledgerId"]
    action = data["actionType"]
    operator = data["operator"]
    with connect(args.db) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """SELECT id, concrete_grade, final_judgement, risk_level, release_status, release_time
               FROM quality_ledger WHERE batch_id = ? ORDER BY id DESC LIMIT 1""",
            (batch_id,),
        ).fetchone()
        if not row or row["id"] != ledger_id:
            return {"ok": False, "statusCode": 409, "error": "当前批次研判已变更或尚未归档，请重新监测"}

        previous = row["release_status"]
        update = {"batchId": batch_id, "ledgerId": ledger_id, "status": previous, "releaseTime": row["release_time"]}
        if previous == "已放行":
            if action == "release":
                return {"ok": True, "releaseUpdate": update, "alreadyRecorded": True}
            return {"ok": False, "statusCode": 409, "error": "本批次已放行"}

        evidence = {"ledgerId": ledger_id}
        recorded_at = now_iso()
        if action == "release":
            initial_pass = previous == "待放行" and row["final_judgement"] == "合格" and row["risk_level"] == "低"
            if not initial_pass and previous != "复检合格待放行":
                return {"ok": False, "statusCode": 409, "error": "当前批次缺少有效合格记录，需完成复检后放行"}
            evidence["basis"] = "复检合格" if previous == "复检合格待放行" else "初检合格"
            status = "已放行"
        elif action == "manual":
            if previous == "已转人工":
                return {"ok": True, "releaseUpdate": update, "alreadyRecorded": True}
            status = "已转人工"
        elif action == "retest":
            if previous not in ("已转人工", "复检合格待放行"):
                return {"ok": False, "statusCode": 409, "error": "请先将批次转人工处理"}
            retest = evaluate_retest(conn, row["concrete_grade"], data.get("readings"))
            if retest is None:
                return {"ok": False, "statusCode": 400, "error": "请提供四项有效复检读数"}
            evidence.update(retest, source="演示环境人工录入")
            status = "已转人工" if retest["failedMetrics"] else "复检合格待放行"
        else:
            return {"ok": False, "statusCode": 400, "error": "不支持的人工操作"}

        release_time = recorded_at if action == "release" else None
        conn.execute(
            "UPDATE quality_ledger SET release_status = ?, release_time = ?, released_by = ? WHERE id = ?",
            (status, release_time, operator if release_time else None, ledger_id),
        )
        cursor = conn.execute(
            """INSERT INTO hitl_actions (batch_id, action_type, operator, remark, extra_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (batch_id, action, operator, data["remark"], json.dumps(evidence, ensure_ascii=False), recorded_at),
        )
        update.update(status=status, releaseTime=release_time)
        return {"ok": True, "releaseUpdate": update,
                "action": {"actionId": cursor.lastrowid, "batchId": batch_id,
                           "createdAt": recorded_at, "evidence": evidence}}


def query_ledger(args):
    conn = connect(args.db)
    rows = conn.execute(
        """
        SELECT id, batch_id, plant, line, concrete_grade, production_time,
               slump, spread, slump_time, paste_richness,
               current_avg_a, water_cement_ratio, paste_aggregate_ratio, root_cause_category,
               risk_level, final_judgement, decision_engine,
               run_at, release_status, release_time, released_by,
               (SELECT json_extract(h.extra_json, '$.basis') FROM hitl_actions h
                WHERE h.batch_id = q.batch_id AND h.action_type = 'release'
                  AND json_extract(CASE WHEN json_valid(h.extra_json) THEN h.extra_json END, '$.ledgerId') = q.id
                ORDER BY h.id DESC LIMIT 1) AS release_basis
        FROM quality_ledger q
        ORDER BY id DESC
        LIMIT ?
        """,
        (args.limit,),
    ).fetchall()
    conn.close()
    return {"ok": True, "total": len(rows), "ledger": rows}


def query_hitl(args):
    conn = connect(args.db)
    rows = conn.execute(
        """
        SELECT id, batch_id, action_type, operator, remark, extra_json, created_at
        FROM hitl_actions
        WHERE batch_id = ?
        ORDER BY id ASC
        """,
        (args.batch_id,),
    ).fetchall()
    conn.close()
    for row in rows:
        try:
            row["evidence"] = json.loads(row.pop("extra_json") or "{}")
        except ValueError:
            row["evidence"] = {}
    return {"ok": True, "batchId": args.batch_id, "actions": rows}


def insert_run_log(args):
    """写入 Agent 运行日志（节点耗时、工具调用、推理轮次等）"""
    conn = connect(args.db)
    run_at = now_iso()
    cur = conn.execute(
        """
        INSERT INTO agent_run_logs (batch_id, run_at, node, message, payload_json)
        VALUES (?, ?, ?, ?, ?)
        """,
        (args.batch_id, run_at, args.node, args.message, args.payload),
    )
    conn.commit()
    log_id = cur.lastrowid
    conn.close()
    return {"ok": True, "logId": log_id, "batchId": args.batch_id, "runAt": run_at}


def query_run_logs(args):
    conn = connect(args.db)
    rows = conn.execute(
        """
        SELECT id, batch_id, run_at, node, message, payload_json
        FROM agent_run_logs
        WHERE batch_id = ?
        ORDER BY id ASC
        LIMIT ?
        """,
        (args.batch_id, args.limit),
    ).fetchall()
    conn.close()
    # 解析 payload_json 便于前端使用
    for r in rows:
        try:
            r["payload"] = json.loads(r.pop("payload_json", "{}") or "{}")
        except Exception:
            r["payload"] = {}
    return {"ok": True, "batchId": args.batch_id, "total": len(rows), "logs": rows}


def purge_run_logs(args):
    """清理 agent_run_logs 旧日志，保留最近 N 天或最近 N 条。
    生产环境建议配合 cron 定时执行，或接入 ELK 后停用本命令。
    """
    conn = sqlite3.connect(args.db)
    conn.row_factory = dict_row
    before = conn.execute("SELECT COUNT(*) AS n FROM agent_run_logs").fetchone()["n"]

    if args.days is not None:
        # 按天数清理：保留最近 N 天
        cutoff = (datetime.now() - timedelta(days=args.days)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute("DELETE FROM agent_run_logs WHERE run_at < ?", (cutoff,))
        criterion = f"run_at < {cutoff} (保留最近{args.days}天)"
    elif args.keep is not None:
        # 按条数清理：保留最近 N 条（按 id 倒序）
        conn.execute(
            "DELETE FROM agent_run_logs WHERE id NOT IN (SELECT id FROM agent_run_logs ORDER BY id DESC LIMIT ?)",
            (args.keep,),
        )
        criterion = f"保留最近{args.keep}条"
    else:
        # 全清（仅 POC 调试用）
        conn.execute("DELETE FROM agent_run_logs")
        criterion = "全清"

    conn.commit()
    after = conn.execute("SELECT COUNT(*) AS n FROM agent_run_logs").fetchone()["n"]
    # 回收磁盘空间（SQLite DELETE 不自动压缩）
    if args.vacuum:
        conn.execute("VACUUM")
    conn.close()
    return {
        "ok": True,
        "before": before,
        "after": after,
        "purged": before - after,
        "criterion": criterion,
        "vacuumed": bool(args.vacuum),
    }


def stats_run_logs(args):
    """统计 agent_run_logs 表的条数、按批次/节点分布，供清理决策参考。"""
    conn = sqlite3.connect(args.db)
    conn.row_factory = dict_row
    total = conn.execute("SELECT COUNT(*) AS n FROM agent_run_logs").fetchone()["n"]
    by_batch = conn.execute(
        "SELECT batch_id, COUNT(*) AS n FROM agent_run_logs GROUP BY batch_id ORDER BY n DESC LIMIT 10"
    ).fetchall()
    by_node = conn.execute(
        "SELECT node, COUNT(*) AS n FROM agent_run_logs GROUP BY node ORDER BY n DESC"
    ).fetchall()
    oldest = conn.execute("SELECT MIN(run_at) AS oldest FROM agent_run_logs").fetchone()
    newest = conn.execute("SELECT MAX(run_at) AS newest FROM agent_run_logs").fetchone()
    conn.close()
    return {
        "ok": True,
        "total": total,
        "oldest": oldest["oldest"] if oldest else None,
        "newest": newest["newest"] if newest else None,
        "topBatches": by_batch,
        "byNode": by_node,
    }


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("insert-ledger")
    p1.add_argument("--db", required=True)
    p1.add_argument("--batch-id", required=True)
    p1.add_argument("--plant", required=True)
    p1.add_argument("--line", required=True)
    p1.add_argument("--grade", required=True)
    p1.add_argument("--production-time", required=True)
    p1.add_argument("--visual", required=True)
    p1.add_argument("--current", required=True)
    p1.add_argument("--mix", required=True)
    p1.add_argument("--slump", required=True)
    p1.add_argument("--spread", required=True)
    p1.add_argument("--slump-time", required=True)
    p1.add_argument("--paste-rich", required=True)
    p1.add_argument("--current-avg", default="")
    p1.add_argument("--water-cement", default="")
    p1.add_argument("--paste-agg", default="")
    p1.add_argument("--root-cause-category", default="")
    p1.add_argument("--risk", required=True)
    p1.add_argument("--judgement", required=True)
    p1.add_argument("--action", required=True)
    p1.add_argument("--engine", required=True)
    p1.add_argument("--glm-model", default="")
    p1.add_argument("--glm-latency", default="")
    p1.add_argument("--total-duration", default="")
    p1.add_argument("--release-eligible", action="store_true")

    p2 = sub.add_parser("insert-hitl")
    p2.add_argument("--db", required=True)
    p2.add_argument("--batch-id", required=True)
    p2.add_argument("--action-type", required=True)
    p2.add_argument("--operator", default="质检员")
    p2.add_argument("--remark", default="")

    p3 = sub.add_parser("apply-hitl")
    p3.add_argument("--db", required=True)
    p3.add_argument("--payload", required=True)

    p4 = sub.add_parser("query-ledger")
    p4.add_argument("--db", required=True)
    p4.add_argument("--limit", type=int, default=20)

    p5 = sub.add_parser("query-hitl")
    p5.add_argument("--db", required=True)
    p5.add_argument("--batch-id", required=True)

    p6 = sub.add_parser("insert-run-log")
    p6.add_argument("--db", required=True)
    p6.add_argument("--batch-id", required=True)
    p6.add_argument("--node", required=True)
    p6.add_argument("--message", required=True)
    p6.add_argument("--payload", default="{}")

    p7 = sub.add_parser("query-run-logs")
    p7.add_argument("--db", required=True)
    p7.add_argument("--batch-id", required=True)
    p7.add_argument("--limit", type=int, default=50)

    p8 = sub.add_parser("purge-run-logs", help="清理 agent_run_logs 旧日志")
    p8.add_argument("--db", required=True)
    p8.add_argument("--days", type=int, default=None, help="保留最近 N 天（与 --keep 二选一）")
    p8.add_argument("--keep", type=int, default=None, help="保留最近 N 条（与 --days 二选一）")
    p8.add_argument("--vacuum", action="store_true", help="清理后执行 VACUUM 回收磁盘空间")

    p9 = sub.add_parser("stats-run-logs", help="统计 agent_run_logs 分布")
    p9.add_argument("--db", required=True)

    args = parser.parse_args()
    handlers = {
        "insert-ledger": insert_ledger,
        "insert-hitl": insert_hitl,
        "apply-hitl": apply_hitl,
        "query-ledger": query_ledger,
        "query-hitl": query_hitl,
        "insert-run-log": insert_run_log,
        "query-run-logs": query_run_logs,
        "purge-run-logs": purge_run_logs,
        "stats-run-logs": stats_run_logs,
    }
    result = handlers[args.cmd](args)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
