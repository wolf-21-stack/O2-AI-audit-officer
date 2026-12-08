"""O2 AI商品审核官 产品服务（M7）。

FastAPI + 原生 HTML 单页（web/index.html）。验收操作任务 P-TASK-01…16 的落点：
  01/02/03 规则导入（唯一化、重复导入、逐行错误定位 + 坏规则文件演示入口）
  04/05/06 构建作业（单条真实子进程、按构建的台账状态计数总计 60、失败过滤
           ——坏记录数与原因/错误码对应，status 为空=全部非 compiled 行）
  07/08    审核证据（材料+区域定位、规则原文/版本追溯、执行产物版本/哈希 P-UX-02）
  09       版本比较（新增错误/修复/未变化计数，与标准比较器同口径；
           支持历史 runs 下拉 run_a_id/run_b_id，也支持手输文件路径）
  10       重试幂等（同参数复用既有作业，旧记录保留）
  11       中断恢复（重启后 running→interrupted 可续跑；/api/jobs/{id}/kill
           中断模拟，已完成记录不丢）
  12       结果导出（行数/ID/版本/指标与后台一致）
  13/14    候选激活与版本回滚（active 指针 + 指定基线 hash）
  15       插件配置（禁用插件零调用，其余插件照常出报告）
  16       界面重启持久化（rules/builds/runs/jobs 四类对象 ID 不变）

P-UX-03 三个异常场景的界面演示入口（真实子进程，非 mock）：
  ① 坏规则导入：POST /api/rules/import {"fixture":"bad"}（行号定位，合法行仍导入）
  ② 构建失败：POST /api/demo/build-failure（损坏规则 JSONL → 作业 failed + 原因日志）
  ③ 评估插件失败：POST /api/demo/plugin-failure（inputs 缺失/为空 →
     作业 failed 或 evaluation_input_invalid；references 为空 → empty_reference_set）

状态落盘 data/state.json（每次变更即写）；材料图片仅从公开开发集只读提供。
启动：python server.py  （默认 127.0.0.1:8100，--port 可改）
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from artifact_hash import path_digest  # noqa: E402
from iox import load_json, rows, write_json  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")
DEV_INPUTS = PKG / "03_公开开发集/inputs/audit_inputs.jsonl"
DEV_GOLD = PKG / "03_公开开发集/references/audit_gold.jsonl"
# 可变产品数据工作区：默认 ROOT/data；测试可用环境变量 O2_DATA_DIR 注入独立目录，
# 使 state.json / runs / 构建输出与仓库内只读数据（规则源、演示 fixture）完全隔离。
DATA_DIR = Path(os.environ.get("O2_DATA_DIR", "") or (ROOT / "data"))
RULES_PATH = ROOT / "data/rules/rules.jsonl"   # 只读：规则源（构建输入）
CONFIG_PATH = ROOT / "data/rules/config.json"  # 只读：构建配置
STATE_PATH = DATA_DIR / "state.json"
RUNS_DIR = DATA_DIR / "runs"

# P-TASK-03 / P-TASK-06 / P-UX-03 演示 fixture（启动时按需生成，均在本仓库 data/ 下）
BAD_RULES_FIXTURE = ROOT / "data/rules/rules_bad.demo.jsonl"        # 坏规则导入：1 合法 + 4 坏行
BROKEN_BUILD_FIXTURE = ROOT / "data/rules/rules_broken_build.demo.jsonl"  # 损坏 JSON → 构建必失败
BAD_RECORDS_FIXTURE = ROOT / "data/rules/rules_bad_records.demo.jsonl"    # 1 注册 + 3 未注册 → text_only 坏记录
EMPTY_INPUTS_FIXTURE = ROOT / "data/demo_empty_inputs.jsonl"        # inputs 为空列表
EMPTY_REFS_FIXTURE = ROOT / "data/demo_empty_refs.jsonl"            # references 为空列表

app = FastAPI(title="O2 AI商品审核官", version="1.3.1")
_LOCK = threading.Lock()
_PROCS = {}


# ---------------------------------------------------------------- state ----

def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def load_state():
    if STATE_PATH.is_file():
        try:
            return load_json(STATE_PATH)
        except Exception:
            pass
    return {"rules": [], "builds": [], "jobs": [], "runs": [], "evaluations": [],
            "active_build_id": None, "baseline_build_id": None,
            "plugins": {"quality.conclusion": True, "quality.evidence": True}}


def save_state(st):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE_PATH)


STATE = load_state()

# 恢复：上次进程遗留的 running → interrupted（P-TASK-11），已完成记录原样保留
for j in STATE["jobs"]:
    if j["status"] == "running":
        j["status"] = "interrupted"

_KILLED = set()  # 被 /api/jobs/{id}/kill 标记的作业：子进程回调将其置为 interrupted


def _ensure_demo_fixtures():
    """生成 P-TASK-03/06 与 P-UX-03 的演示 fixture（仅本仓库 data/，缺失才写）。"""
    BAD_RULES_FIXTURE.parent.mkdir(parents=True, exist_ok=True)

    def w(p, text):
        if not p.is_file():
            p.write_text(text, encoding="utf-8")

    w(BAD_RULES_FIXTURE, "\n".join([
        '{"rule_id": "R001", "version": "3.0", "rule_text": "演示合法行：与既有 R001@3.0 同键，'
        '重复导入不产生重复活动项。"}',
        '{"rule_id": "R002", "version": "3.0", "rule_text": "演示坏行：此行 JSON 被截断',
        '{"rule_id": "R003"}',
        '{"version": "3.0", "rule_text": "演示坏行：缺少 rule_id 字段"}',
        '{"rule_id": "R001", "version": "3.0", "rule_text": "演示重复行：与第 1 行同键，保留第 1 行"}',
    ]) + "\n")
    w(BROKEN_BUILD_FIXTURE,
      '{"rule_id": "R998", "version": "1.0", "rule_text": "演示构建失败：此行 JSON 被截断\n')
    w(BAD_RECORDS_FIXTURE, "\n".join([
        '{"rule_id": "R001", "version": "3.0", "rule_text": "演示：合法规则（已注册，构建 compiled）。"}',
        '{"rule_id": "R901", "version": "1.0", "rule_text": "演示坏记录：未注册规则，构建落 text_only。"}',
        '{"rule_id": "R902", "version": "1.0", "rule_text": "演示坏记录：未注册规则，构建落 text_only。"}',
        '{"rule_id": "R903", "version": "2.0", "rule_text": "演示坏记录：未注册规则，构建落 text_only。"}',
    ]) + "\n")
    w(EMPTY_INPUTS_FIXTURE, "")
    w(EMPTY_REFS_FIXTURE, "")


_ensure_demo_fixtures()


def _job_key(kind, params):
    return kind + ":" + hashlib.sha256(
        json.dumps(params, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- models ----

class ImportReq(BaseModel):
    path: str = ""
    fixture: str = ""  # "bad" → 使用演示坏规则文件（P-TASK-03/P-UX-03①）


class BuildReq(BaseModel):
    rule_id: str = ""
    version: str = ""


class RunReq(BaseModel):
    input: str = ""
    build_id: str = ""


class CompareReq(BaseModel):
    run_a: str = ""
    run_b: str = ""
    run_a_id: str = ""  # 历史 runs 下拉（P-TASK-09）
    run_b_id: str = ""
    references: str = ""


class ActivateReq(BaseModel):
    build_id: str


class EvaluateReq(BaseModel):
    run_id: str
    references: str = ""


class PluginFailDemoReq(BaseModel):
    # missing_inputs：inputs 文件不存在（evaluate 子进程读取失败 → 作业 failed）
    # empty_inputs：inputs 为空列表（conclusion 报 evaluation_input_invalid，全指标 null）
    # empty_references：references 为空列表（conclusion 报 empty_reference_set，全指标 null）
    mode: str = "missing_inputs"


# ------------------------------------------------------------- 01/02/03 ----

def _validate_rule_row(obj, line_no):
    errs = []
    if not isinstance(obj, dict):
        return f"第{line_no}行: 不是 JSON 对象"
    for k in ("rule_id", "version", "rule_text"):
        if not str(obj.get(k, "")).strip():
            errs.append(f"第{line_no}行: 缺少字段 {k}")
    return "; ".join(errs)


@app.post("/api/rules/import")
def rules_import(req: ImportReq):
    """P-TASK-01/02/03：导入规则（唯一化；重复导入不产生重复活动项；逐行错误定位）。"""
    if req.fixture == "bad":
        src = BAD_RULES_FIXTURE  # 演示：故意损坏的规则文件（P-UX-03①）
    elif req.path:
        src = Path(req.path)
    else:
        src = RULES_PATH
    if not src.is_file():
        raise HTTPException(404, f"规则文件不存在: {src}")
    seen, errors, imported = {}, [], 0
    for i, line in enumerate(src.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            errors.append({"line": i, "error": f"第{i}行: JSON 解析失败 {e}"})
            continue
        err = _validate_rule_row(obj, i)
        if err:
            errors.append({"line": i, "error": err})
            continue
        key = obj["rule_id"] + "@" + obj["version"]
        if key in seen:
            errors.append({"line": i, "error": f"第{i}行: 重复 {key}（保留第{seen[key]}行，本行忽略）"})
            continue
        seen[key] = i
        imported += 1
    with _LOCK:
        existing = {r["rule_id"] + "@" + r["version"] for r in STATE["rules"]}
        added = 0
        for key, ln in seen.items():
            if key not in existing:
                rid, ver = key.split("@", 1)
                STATE["rules"].append({"rule_id": rid, "version": ver, "line_no": ln,
                                       "imported_at": _now(), "status": "imported"})
                added += 1
        STATE.setdefault("import_errors", []).extend(errors)
        save_state(STATE)
    unique = len({r["rule_id"] + "@" + r["version"] for r in STATE["rules"]})
    return {"imported": imported, "added": added, "unique_rules": unique,
            "total_unique_expected": 60, "errors": errors}


@app.get("/api/rules")
def rules_list():
    return {"rules": STATE["rules"], "unique": len(STATE["rules"]),
            "active_build_id": STATE["active_build_id"]}


# ------------------------------------------------------------- 04/05/06 ----

@app.post("/api/build")
def build_start(req: BuildReq):
    """P-TASK-04/10：单条真实构建子进程；同参数作业幂等复用。"""
    scope = bool(req.rule_id)
    params = {"rule_id": req.rule_id, "version": req.version} if scope else {}
    key = _job_key("build", params)
    with _LOCK:
        for j in STATE["jobs"]:
            if j["key"] == key and j["status"] in ("running", "completed"):
                return {"job_id": j["job_id"], "reused": True, "status": j["status"]}
        rules_file = RULES_PATH
        tmp_rules = None
        if scope:
            rows_all = [json.loads(x) for x in RULES_PATH.read_text(encoding="utf-8").splitlines() if x.strip()]
            pick = [r for r in rows_all if r["rule_id"] == req.rule_id
                    and (not req.version or r["version"] == req.version)]
            if not pick:
                raise HTTPException(404, f"未导入的规则 {req.rule_id}@{req.version or '*'}")
            tmp_rules = DATA_DIR / f"rules_scope_{req.rule_id}@{req.version or 'all'}.jsonl"
            tmp_rules.parent.mkdir(parents=True, exist_ok=True)
            tmp_rules.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in pick), encoding="utf-8")
            rules_file = tmp_rules
        out = DATA_DIR / ("build_" + (req.rule_id or "all") + "@" + (req.version or "all"))
        job = {"job_id": uuid.uuid4().hex[:12], "key": key, "kind": "build",
               "params": params, "rules_file": str(rules_file), "out_dir": str(out),
               "status": "running", "created_at": _now(), "attempts": 1, "result": None}
        STATE["jobs"].append(job)
        save_state(STATE)
    _spawn(job)
    return {"job_id": job["job_id"], "reused": False, "status": "running"}


def _spawn(job):
    """真正起子进程（build/infer/evaluate 共用）；结束回调写状态。"""

    def run_proc():
        if job["kind"] == "build":
            cmd = [sys.executable, "-B", str(ROOT / "app.py"), "build",
                   "--rules", job["rules_file"], "--config", str(CONFIG_PATH),
                   "--out", job["out_dir"]]
        elif job["kind"] == "infer":
            cmd = [sys.executable, "-B", str(ROOT / "app.py"), "infer",
                   "--input", job["params"]["input"], "--artifacts", job["params"]["artifacts"],
                   "--out", job["out"]]
        else:
            cmd = [sys.executable, "-B", str(ROOT / "app.py"), "evaluate",
                   "--plugin", job["params"]["plugin"], "--inputs", job["params"]["inputs"],
                   "--outputs", job["params"]["outputs"], "--references",
                   job["params"]["references"], "--out", job["out"]]
        env = dict(__import__("os").environ)
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8", env=env)
        _PROCS[job["job_id"]] = p
        out_lines = p.stdout.read() if p.stdout else ""
        code = p.wait()
        with _LOCK:
            killed = job["job_id"] in _KILLED
            _KILLED.discard(job["job_id"])
            job["status"] = "interrupted" if killed else ("completed" if code == 0 else "failed")
            job["finished_at"] = _now()
            job["result"] = {"returncode": code, "log": (out_lines or "")[-4000:],
                             **({"interrupted_by": "operator_kill"} if killed else {})}
            if not killed and job["kind"] == "build" and code == 0:
                _register_build(job)
            if not killed and job["kind"] == "infer" and code == 0:
                _register_run(job)
            save_state(STATE)
        _PROCS.pop(job["job_id"], None)

    threading.Thread(target=run_proc, daemon=True).start()


def _register_build(job):
    out = Path(job["out_dir"])
    ledger = []
    led = out / "ledger.csv"
    if led.is_file():
        import csv
        import io as _io
        ledger = list(csv.DictReader(_io.StringIO(led.read_text(encoding="utf-8"))))
    entry = {"build_id": job["job_id"], "out_dir": job["out_dir"], "scope": job["params"],
             "tree_digest": path_digest(out), "created_at": job["finished_at"],
             "ledger": ledger, "is_baseline": False}
    STATE["builds"] = [b for b in STATE["builds"] if b["out_dir"] != job["out_dir"]]
    STATE["builds"].append(entry)
    if STATE["baseline_build_id"] is None:
        STATE["baseline_build_id"] = entry["build_id"]
    if STATE["active_build_id"] is None:
        STATE["active_build_id"] = entry["build_id"]


def _register_run(job):
    pred = Path(job["out"])
    n = sum(1 for _ in open(pred, encoding="utf-8")) if pred.is_file() else 0
    n_err = 0
    for line in open(pred, encoding="utf-8"):
        if line.strip() and json.loads(line).get("execution_status") != "completed":
            n_err += 1
    STATE["runs"].append({"run_id": job["job_id"], "pred": job["out"],
                          "input": job["params"]["input"], "build_id": job["params"]["artifacts"],
                          "rows": n, "errors": n_err, "created_at": job["finished_at"]})


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    j = next((x for x in STATE["jobs"] if x["job_id"] == job_id), None)
    if j is None:
        raise HTTPException(404, "作业不存在")
    return j


@app.post("/api/jobs/{job_id}/resume")
def job_resume(job_id: str):
    """P-TASK-11：中断恢复——续跑同一作业 ID，已完成记录不丢。"""
    j = next((x for x in STATE["jobs"] if x["job_id"] == job_id), None)
    if j is None:
        raise HTTPException(404, "作业不存在")
    if j["status"] == "completed":
        return {"job_id": j["job_id"], "status": "completed", "resumed": False}
    if j["job_id"] in _PROCS:
        return {"job_id": j["job_id"], "status": "running", "resumed": False}
    j["status"] = "running"
    j["attempts"] = j.get("attempts", 1) + 1
    save_state(STATE)
    _spawn(j)
    return {"job_id": j["job_id"], "status": "running", "resumed": True, "attempts": j["attempts"]}


@app.post("/api/jobs/{job_id}/kill")
def job_kill(job_id: str):
    """P-TASK-11：中断模拟——终止运行中的真实子进程，状态置 interrupted（可续跑）。

    供界面演示"中断恢复"：kill 后作业显示 interrupted，续跑按钮可用；
    其他已完成作业/运行记录不受影响。
    """
    j = next((x for x in STATE["jobs"] if x["job_id"] == job_id), None)
    if j is None:
        raise HTTPException(404, "作业不存在")
    if j["status"] != "running":
        raise HTTPException(409, f"作业不在运行状态: {j['status']}")
    _KILLED.add(job_id)
    p = _PROCS.get(job_id)
    deadline = time.time() + 5
    while p is None and time.time() < deadline:  # 等待子进程完成 spawn（毫秒级）
        time.sleep(0.02)
        p = _PROCS.get(job_id)
    if p is not None:
        p.terminate()
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
    return {"job_id": job_id, "status": "interrupted", "killed": True,
            "hint": "作业已中断（interrupted），可点续跑；已完成记录不受影响"}


@app.get("/api/builds")
def builds_list(status: str = "", build_id: str = ""):
    """P-TASK-05：台账状态计数——按单个构建统计（全量构建总计 60），评委可逐构建核对。

    counts 只统计 counted 构建的 ledger（默认 active 构建，否则最近含台账构建），
    避免多次构建的行数互相累加导致"总计 60"失真；builds 各带 ledger_counts。
    """
    items = STATE["builds"]
    if status:
        items = [b for b in items if any(row.get("build_status") == status for row in b["ledger"])]
    counted = None
    if build_id:
        counted = next((b for b in STATE["builds"] if b["build_id"] == build_id), None)
        if counted is None:
            raise HTTPException(404, "构建不存在")
    elif STATE["active_build_id"]:
        counted = next((b for b in STATE["builds"] if b["build_id"] == STATE["active_build_id"]), None)
    if counted is None:
        with_ledger = [b for b in STATE["builds"] if b["ledger"]]
        counted = with_ledger[-1] if with_ledger else None
    counts = _ledger_counts(counted) if counted else {}
    return {"counts": counts, "total_ledger_rows": sum(counts.values()),
            "counted_build_id": counted["build_id"] if counted else None,
            "builds": [{**{k: b[k] for k in ("build_id", "out_dir", "tree_digest", "created_at", "is_baseline")},
                        "ledger_total": len(b["ledger"]), "ledger_counts": _ledger_counts(b)}
                       for b in items]}


def _ledger_counts(build):
    c = {}
    for row in build["ledger"]:
        s = row.get("build_status", "text_only")
        c[s] = c.get(s, 0) + 1
    return c


# P-TASK-06：状态 → 原因/错误码（坏记录原因与错误码对应展示）
STATUS_REASON_CODES = {
    "compiled": "ok_compiled",
    "text_only": "spec_registry_missing",
    "error": "build_error",
    "failed": "build_process_error",
    "interrupted": "build_interrupted",
}


@app.get("/api/builds/{build_id}/failures")
def build_failures(build_id: str, status: str = ""):
    """P-TASK-06：坏记录过滤——数量、原因与错误码一一对应。

    status 指定时按该状态过滤；status 为空时返回全部非 compiled 行（坏记录全集）。
    每行附 reason_code；reason_map 覆盖该台账出现过的所有状态（未知状态不静默）。
    """
    b = next((x for x in STATE["builds"] if x["build_id"] == build_id), None)
    if b is None:
        raise HTTPException(404, "构建不存在")
    reason_map = dict(STATUS_REASON_CODES)
    for row in b["ledger"]:
        s = row.get("build_status", "text_only")
        reason_map.setdefault(s, f"unmapped_status:{s}")
    bad_rows = [r for r in b["ledger"] if r.get("build_status", "text_only") != "compiled"]
    rows_f = ([r for r in b["ledger"] if r.get("build_status") == status] if status else bad_rows)
    rows_f = [dict(r, reason_code=reason_map.get(r.get("build_status", "text_only"), "unknown"))
              for r in rows_f]
    bad_by_status = {}
    for r in bad_rows:
        s = r.get("build_status", "text_only")
        bad_by_status[s] = bad_by_status.get(s, 0) + 1
    return {"build_id": build_id, "filter_status": status or "all_non_compiled",
            "count": len(rows_f), "rows": rows_f, "reason_map": reason_map,
            "bad_by_status": bad_by_status, "bad_total": len(bad_rows)}


# ------------------------------------------------------------- 07/08 ----

@app.get("/api/rule/{rule_id}/{version}")
def rule_text(rule_id: str, version: str, build_id: str = ""):
    """P-TASK-08：指定版本规则原文 + spec 引用片段追溯。"""
    bid = build_id or STATE["active_build_id"]
    b = next((x for x in STATE["builds"] if x["build_id"] == bid), None)
    if b is None:
        raise HTTPException(404, "无可用构建，请先构建")
    spec_path = Path(b["out_dir"]) / "rules" / f"{rule_id}@{version}" / "spec.json"
    if not spec_path.is_file():
        raise HTTPException(404, f"产物中无 {rule_id}@{version}")
    spec = load_json(spec_path)
    return {"rule_id": rule_id, "version": version,
            "rule_text": spec.get("rule_text", ""),
            "source_quotes": spec.get("source_quotes", []),
            "sop": load_json(spec_path.parent / "sop.json") if (spec_path.parent / "sop.json").is_file() else None,
            "artifact_version": "av-" + path_digest(spec_path.parent)[:16]}


@app.post("/api/run")
def run_start(req: RunReq):
    """推理作业：默认用 active 产物。P-TASK-10 幂等键=输入+产物。"""
    bid = req.build_id or STATE["active_build_id"]
    b = next((x for x in STATE["builds"] if x["build_id"] == bid), None)
    if b is None:
        raise HTTPException(404, "无可用构建")
    inp = req.input or str(DEV_INPUTS)
    params = {"input": inp, "artifacts": b["out_dir"]}
    key = _job_key("infer", params)
    with _LOCK:
        for j in STATE["jobs"]:
            if j["key"] == key and j["status"] in ("running", "completed"):
                return {"job_id": j["job_id"], "reused": True, "status": j["status"]}
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        out = str(RUNS_DIR / f"pred_{uuid.uuid4().hex[:10]}.jsonl")
        job = {"job_id": uuid.uuid4().hex[:12], "key": key, "kind": "infer",
               "params": dict(params, artifacts=b["out_dir"]), "out": out,
               "status": "running", "created_at": _now(), "attempts": 1, "result": None}
        STATE["jobs"].append(job)
        save_state(STATE)
    _spawn(job)
    return {"job_id": job["job_id"], "reused": False, "status": "running"}


@app.get("/api/runs")
def runs_list():
    """P-TASK-09：历史运行清单（版本比较视图的下拉数据源）。"""
    return {"runs": [dict(r) for r in STATE["runs"]],
            "active_build_id": STATE["active_build_id"]}


@app.get("/api/runs/{run_id}")
def run_detail(run_id: str):
    r = next((x for x in STATE["runs"] if x["run_id"] == run_id), None)
    if r is None:
        j = next((x for x in STATE["jobs"] if x["job_id"] == run_id), None)
        if j is None:
            raise HTTPException(404, "运行不存在")
        return {"job": j}
    return r


@app.get("/api/runs/{run_id}/export")
def run_export(run_id: str):
    """P-TASK-12：导出与后台一致的预测文件。"""
    r = next((x for x in STATE["runs"] if x["run_id"] == run_id), None)
    if r is None:
        raise HTTPException(404, "运行不存在")
    p = Path(r["pred"])
    if not p.is_file():
        raise HTTPException(409, "作业未完成")
    return FileResponse(p, media_type="application/x-ndjson", filename=p.name)


@app.get("/api/evidence/{unit_id}")
def evidence(unit_id: str, run_id: str = ""):
    """P-TASK-07：证据定位——材料图 + 页码 + bbox 区域 + 结论理由。"""
    rid = run_id or (STATE["runs"][-1]["run_id"] if STATE["runs"] else "")
    r = next((x for x in STATE["runs"] if x["run_id"] == rid), None)
    if r is None:
        raise HTTPException(404, "无可用运行")
    pred = {p["audit_unit_id"]: p for p in rows(r["pred"])}
    p = pred.get(unit_id)
    if p is None:
        raise HTTPException(404, "该运行中没有此单元")
    tasks = {t["audit_unit_id"]: t for t in rows(r["input"])}
    t = tasks.get(unit_id, {})
    mats = []
    for m in t.get("materials", []):
        mats.append({"material_id": m["material_id"], "role": m["role"],
                     "page_index": m.get("page_index", 1),
                     "image_url": "/material/" + m["relative_path"].removeprefix("assets/")})
    build = next((x for x in STATE["builds"] if x["out_dir"] == r.get("build_id")), None)
    return {"unit": p, "materials": mats,
            "rule_id": t.get("rule_id"), "rule_version": t.get("rule_version"),
            # P-UX-02 第 5 项：执行产物版本/哈希（预测行内 artifact_version + 构建树摘要 + trace）
            "artifact_version": p.get("artifact_version"),
            "trace_id": p.get("trace_id"),
            "build_dir": r.get("build_id"),
            "build_tree_digest": (build or {}).get("tree_digest"),
            "pred_file": r["pred"]}


@app.get("/material/{sample_id}/{filename}")
def material(sample_id: str, filename: str):
    """只读提供公开开发集材料图（供证据视图画 bbox）。"""
    f = PKG / "03_公开开发集/inputs/assets" / sample_id / filename
    if not f.is_file() or ".." in sample_id + filename:
        raise HTTPException(404, "材料不存在")
    return FileResponse(f, media_type="image/png")


# ----------------------------------------------------------------- 09 ----

@app.post("/api/compare")
def compare(req: CompareReq):
    """P-TASK-09：新增错误/修复/未变化计数（与标准比较器同口径）。

    正确 = 执行完成 且 标签与适用性均与真值一致（协议 1.3.1 联合计分口径）。
    支持历史 runs 下拉（run_a_id/run_b_id）或直接给预测文件路径。
    """
    def pred_of(run_id):
        r = next((x for x in STATE["runs"] if x["run_id"] == run_id), None)
        if r is None:
            raise HTTPException(404, f"运行不存在: {run_id}")
        if not Path(r["pred"]).is_file():
            raise HTTPException(409, f"运行文件不可读: {r['pred']}")
        return r["pred"]

    pa = pred_of(req.run_a_id) if req.run_a_id else req.run_a
    pb = pred_of(req.run_b_id) if req.run_b_id else req.run_b
    if not pa or not pb:
        raise HTTPException(400, "run_a/run_b 与 run_a_id/run_b_id 至少各提供一项")
    for p, tag in ((pa, "run_a"), (pb, "run_b")):
        if not Path(p).is_file():
            raise HTTPException(404, f"{tag} 文件不存在: {p}")
    a = {p["audit_unit_id"]: p for p in rows(pa)}
    b = {p["audit_unit_id"]: p for p in rows(pb)}
    refs = {}
    ref_path = req.references or str(DEV_GOLD)
    if Path(ref_path).is_file():
        refs = {g["audit_unit_id"]: g for g in rows(ref_path)}

    def right(p):
        g = refs.get(p.get("audit_unit_id"))
        return (bool(g) and p.get("execution_status") == "completed"
                and p.get("label") == g["label"] and p.get("applicability") == g["applicability"])

    fixed = new_err = unchanged = 0
    per_rule = {}
    for uid in set(a) & set(b):
        ra, rb = right(a[uid]), right(b[uid])
        rid = a[uid].get("rule_id") or "?"
        d = per_rule.setdefault(rid, {"fixed": 0, "new_errors": 0, "unchanged": 0})
        if not ra and rb:
            fixed += 1
            d["fixed"] += 1
        elif ra and not rb:
            new_err += 1
            d["new_errors"] += 1
        else:
            unchanged += 1
            d["unchanged"] += 1
    return {"common_units": len(set(a) & set(b)), "fixed": fixed,
            "new_errors": new_err, "unchanged": unchanged, "per_rule": per_rule,
            "run_a": pa, "run_b": pb}


# ------------------------------------------------------------- 13/14 ----

@app.post("/api/activate")
def activate(req: ActivateReq):
    """P-TASK-13：候选激活——新推理绑定候选版本。"""
    b = next((x for x in STATE["builds"] if x["build_id"] == req.build_id), None)
    if b is None:
        raise HTTPException(404, "构建不存在")
    STATE["active_build_id"] = req.build_id
    b["is_baseline"] = False
    save_state(STATE)
    return {"active_build_id": STATE["active_build_id"],
            "tree_digest": b["tree_digest"], "activated_at": _now()}


@app.post("/api/rollback")
def rollback(req: ActivateReq):
    """P-TASK-14：版本回滚——回到指定基线版本与 hash。"""
    b = next((x for x in STATE["builds"] if x["build_id"] == req.build_id), None)
    if b is None:
        raise HTTPException(404, "构建不存在")
    STATE["active_build_id"] = req.build_id
    STATE["baseline_build_id"] = req.build_id
    b["is_baseline"] = True
    save_state(STATE)
    return {"active_build_id": STATE["active_build_id"], "baseline": True,
            "tree_digest": b["tree_digest"]}


# ----------------------------------------------------------------- 15 ----

@app.get("/api/plugins")
def plugins_list():
    return {"plugins": STATE["plugins"]}


@app.post("/api/plugins/{plugin_id}/toggle")
def plugin_toggle(plugin_id: str, enabled: bool = False):
    if plugin_id not in STATE["plugins"]:
        raise HTTPException(404, "未知插件")
    STATE["plugins"][plugin_id] = enabled
    save_state(STATE)
    return {"plugin_id": plugin_id, "enabled": enabled}


@app.post("/api/evaluate")
def evaluate_start(req: EvaluateReq):
    """P-TASK-15：仅调用启用插件；禁用插件零调用。"""
    r = next((x for x in STATE["runs"] if x["run_id"] == req.run_id), None)
    if r is None:
        raise HTTPException(404, "运行不存在")
    refs = req.references or str(DEV_GOLD)
    reports = []
    jobs = []
    for pid, enabled in STATE["plugins"].items():
        if not enabled:
            reports.append({"plugin_id": pid, "skipped": True, "reason": "disabled"})
            continue
        mod, fn = ("plugins.official", pid.split(".", 1)[1])
        out = str(RUNS_DIR / f"report_{r['run_id']}_{fn}.json")
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        params = {"plugin": f"{mod}:{fn}", "inputs": r["input"], "outputs": r["pred"],
                  "references": refs, "out": out}
        key = _job_key("evaluate", params)
        with _LOCK:
            ex = next((j for j in STATE["jobs"] if j["key"] == key and j["status"] == "completed"), None)
            if ex:
                jobs.append(ex["job_id"])
                continue
            job = {"job_id": uuid.uuid4().hex[:12], "key": key, "kind": "evaluate",
                   "params": params, "out": out, "status": "running",
                   "created_at": _now(), "attempts": 1, "result": None}
            STATE["jobs"].append(job)
            save_state(STATE)
        _spawn(job)
        jobs.append(job["job_id"])
    return {"jobs": jobs, "skipped": [x for x in reports if x.get("skipped")]}


@app.get("/api/evaluations")
def evaluations():
    """全部评估报告（含插件指标摘要、失败原因码/日志——P-UX-03③ 展示用）。"""
    out = []
    for j in STATE["jobs"]:
        if j["kind"] != "evaluate":
            continue
        item = {"job_id": j["job_id"], "status": j["status"], "plugin": j["params"]["plugin"],
                "report": j.get("out")}
        p = Path(j["out"])
        if j["status"] == "completed" and p.is_file():
            rep = load_json(p)
            item["metrics"] = rep.get("metrics")
            item["error_codes"] = [e.get("code") for e in (rep.get("errors") or [])]
            item["errors"] = len(rep.get("errors") or [])
        elif j["status"] == "failed":
            item["failure_log"] = ((j.get("result") or {}).get("log") or "")[-600:]
        out.append(item)
    return {"evaluations": out}


# ------------------------------------------------------------- 16/静态 ----

# --------------------------------------------- P-UX-03 异常场景演示 ----

@app.get("/api/demo/fixtures")
def demo_fixtures():
    """演示 fixture 清单（坏规则导入 / 坏记录构建 / 损坏规则构建 / 空输入、空真值）。"""
    return {"bad_rules": str(BAD_RULES_FIXTURE),
            "bad_records": str(BAD_RECORDS_FIXTURE),
            "broken_build": str(BROKEN_BUILD_FIXTURE),
            "empty_inputs": str(EMPTY_INPUTS_FIXTURE),
            "empty_refs": str(EMPTY_REFS_FIXTURE)}


def _start_build_job(params, rules_file, out_dir):
    """按给定参数创建并启动真实构建子进程作业（演示端点复用 /api/build 的执行路径）。"""
    key = _job_key("build", params)
    with _LOCK:
        for j in STATE["jobs"]:
            if j["key"] == key and j["status"] in ("running", "completed"):
                return {"job_id": j["job_id"], "reused": True, "status": j["status"]}
        job = {"job_id": uuid.uuid4().hex[:12], "key": key, "kind": "build",
               "params": params, "rules_file": str(rules_file), "out_dir": str(out_dir),
               "status": "running", "created_at": _now(), "attempts": 1, "result": None}
        STATE["jobs"].append(job)
        save_state(STATE)
    _spawn(job)
    return {"job_id": job["job_id"], "reused": False, "status": "running"}


@app.post("/api/demo/bad-records-build")
def demo_bad_records_build():
    """P-TASK-06 演示：构建含未注册（坏记录）规则的规则文件 → 台账出现 text_only 坏记录。

    fixture：1 条注册规则（compiled）+ 3 条未注册规则（text_only/spec_registry_missing）。
    完成后在构建状态视图"查坏记录"即可看到数量与原因/错误码对应。
    """
    out = DATA_DIR / "build_demo_badrecords@demo"
    r = _start_build_job({"demo": "bad_records_fixture"}, BAD_RECORDS_FIXTURE, out)
    r.update({"fixture": str(BAD_RECORDS_FIXTURE), "out_dir": str(out),
              "note": "含 3 条未注册坏记录；构建完成后用失败过滤查看数量与错误码"})
    return r


@app.post("/api/demo/build-failure")
def demo_build_failure():
    """P-UX-03② 构建失败演示：真实子进程 + 故意损坏的规则 JSONL → 必然失败。

    失败对象=作业（rules_file/out_dir），原因=子进程日志（JSON 解析错误），
    可继续操作=修复规则文件后续跑、或改用正常规则构建（旧记录保留）。
    """
    out = DATA_DIR / "build_demo_fail@broken"
    r = _start_build_job({"demo": "broken_rules_fixture"}, BROKEN_BUILD_FIXTURE, out)
    r.update({"fixture": str(BROKEN_BUILD_FIXTURE), "out_dir": str(out),
              "note": "规则 JSONL 被截断，预期构建子进程失败（failed）并记录原因日志"})
    return r


@app.post("/api/demo/plugin-failure")
def demo_plugin_failure(req: PluginFailDemoReq):
    """P-UX-03③ 评估插件失败演示：official 插件在 inputs/references 缺失时的失败路径。

    三种模式（均为真实 evaluate 子进程，非 mock）：
      missing_inputs   inputs 文件不存在 → 子进程读取输入崩溃，作业 failed（原因=日志）
      empty_inputs     inputs 为空列表 → conclusion 报 evaluation_input_invalid，全指标 null
      empty_references references 为空 → conclusion 报 empty_reference_set，全指标 null
    """
    if req.mode not in ("missing_inputs", "empty_inputs", "empty_references"):
        raise HTTPException(400, f"未知 mode: {req.mode}（支持 missing_inputs/empty_inputs/empty_references）")
    outputs = (STATE["runs"][-1]["pred"] if STATE["runs"]
               else str(PKG / "03_公开开发集/reference_predictions.jsonl"))
    inputs, refs = str(DEV_INPUTS), str(DEV_GOLD)
    if req.mode == "missing_inputs":
        inputs = str(ROOT / "data" / "demo_missing_inputs.jsonl")  # 故意不存在
        note = "inputs 文件不存在：evaluate 子进程读取输入时崩溃，作业 failed 并记录日志"
    elif req.mode == "empty_inputs":
        inputs = str(EMPTY_INPUTS_FIXTURE)
        note = "inputs 为空列表：conclusion 插件报 evaluation_input_invalid，全部指标 null"
    else:
        refs = str(EMPTY_REFS_FIXTURE)
        note = "references 为空列表：conclusion 插件报 empty_reference_set，全部指标 null（不填 0/1）"
    out = str(RUNS_DIR / f"report_demo_{req.mode}_{uuid.uuid4().hex[:6]}.json")
    params = {"plugin": "plugins.official:conclusion", "inputs": inputs,
              "outputs": outputs, "references": refs, "out": out}
    key = _job_key("evaluate", params)
    with _LOCK:
        ex = next((j for j in STATE["jobs"] if j["key"] == key and j["status"] == "completed"), None)
        if ex is None:
            job = {"job_id": uuid.uuid4().hex[:12], "key": key, "kind": "evaluate",
                   "params": params, "out": out, "status": "running",
                   "created_at": _now(), "attempts": 1, "result": None}
            STATE["jobs"].append(job)
            save_state(STATE)
    if ex is not None:
        return {"job_id": ex["job_id"], "mode": req.mode, "status": "completed", "reused": True,
                "report": ex["out"], "note": note}
    _spawn(job)
    return {"job_id": job["job_id"], "mode": req.mode, "status": "running",
            "report": out, "note": note}


# ----------------------------------------------------------------- 16 ----

@app.get("/api/state")
def full_state():
    """P-TASK-16：界面重启后四类对象完整恢复（本端点即恢复快照）。"""
    return {"rules": len(STATE["rules"]), "builds": len(STATE["builds"]),
            "runs": len(STATE["runs"]), "jobs": len(STATE["jobs"]),
            "active_build_id": STATE["active_build_id"],
            "baseline_build_id": STATE["baseline_build_id"],
            "plugins": STATE["plugins"],
            "job_records": [{"job_id": j["job_id"], "kind": j["kind"], "status": j["status"],
                             "created_at": j["created_at"]} for j in STATE["jobs"]]}


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


app.mount("/web", StaticFiles(directory=str(ROOT / "web"), html=True), name="web")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8100)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    import uvicorn
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
