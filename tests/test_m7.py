"""M7 产品界面接口级验证（fastapi TestClient，不起长驻服务器）。

逐条对照《验收项目与评分细则》P-TASK-01…16 与 P-UX-02/03：
  - 全部经真实 /api 端点访问产品（server.py），构建/推理/评估均为真实子进程；
  - P-TASK-03/06 与 P-UX-03 的异常场景使用 data/ 下的演示 fixture（坏规则、
    坏记录、损坏规则、空输入/空真值），不写任何凭据；
  - 材料图仅从公开开发集只读断言（/material/…）。
"""
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import server  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")


@pytest.fixture()
def c():
    return TestClient(server.app)


def wait_job(client, job_id, timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.15)
    raise AssertionError(f"作业超时未结束: {job_id}")


def wait_status(client, job_id, statuses, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = client.get(f"/api/jobs/{job_id}").json()
        if j["status"] in statuses:
            return j
        time.sleep(0.1)
    raise AssertionError(f"作业 {job_id} 未进入 {statuses}: {j['status']}")


def ensure_run(client):
    """保证至少一条完成的推理运行（fresh 状态时自动跑一次真实推理）。"""
    runs = client.get("/api/runs").json()["runs"]
    if runs:
        return runs[-1]
    r = client.post("/api/run", json={}).json()
    if not r.get("reused"):
        j = wait_job(client, r["job_id"])
        assert j["status"] == "completed"
    runs = client.get("/api/runs").json()["runs"]
    assert runs, "推理运行未注册"
    return runs[-1]


@pytest.fixture(scope="module", autouse=True)
def _bootstrap():
    """fresh 演示状态下先保证一次全量构建与一次推理（后续用例幂等复用）。"""
    client = TestClient(server.app)
    rr = client.post("/api/build", json={"rule_id": "", "version": ""}).json()
    if not rr.get("reused"):
        assert wait_job(client, rr["job_id"])["status"] == "completed"
    ensure_run(client)
    yield


# ------------------------------------------------------------ P-TASK-01/02

def test_ptask01_import_all_rules_visible(c):
    r = c.post("/api/rules/import", json={"path": ""}).json()
    assert r["unique_rules"] >= 60, r
    assert r["total_unique_expected"] == 60
    rl = c.get("/api/rules").json()
    ids = {x["rule_id"] for x in rl["rules"]}
    assert {f"R{i:03d}" for i in range(1, 61)} <= ids  # 60 个唯一规则 ID 可见
    versions = {(x["rule_id"], x["version"]) for x in rl["rules"]}
    assert all(("R%03d" % i, "3.0") in versions for i in range(1, 61))  # 正确版本可见


def test_ptask02_reimport_idempotent(c):
    before = c.get("/api/rules").json()["unique"]
    r = c.post("/api/rules/import", json={"path": ""}).json()
    assert r["added"] == 0, "重复导入不得产生重复活动项"
    assert r["unique_rules"] == before
    after = c.get("/api/rules").json()
    assert after["unique"] == before
    keys = [x["rule_id"] + "@" + x["version"] for x in after["rules"]]
    assert len(keys) == len(set(keys)), "活动规则必须唯一"


# --------------------------------------------------------------- P-TASK-03

def test_ptask03_bad_import_line_numbers_and_legal_visible(c):
    before = c.get("/api/rules").json()["unique"]
    r = c.post("/api/rules/import", json={"fixture": "bad"}).json()
    errs = r["errors"]
    assert len(errs) >= 3, errs
    assert all(isinstance(e["line"], int) and e["line"] > 0 for e in errs)  # 具体行号
    assert any("JSON 解析失败" in e["error"] for e in errs)   # 截断行
    assert any("缺少字段" in e["error"] for e in errs)        # 缺字段行
    assert any("重复" in e["error"] for e in errs)            # 文件内重复行
    assert r["imported"] >= 1                                  # 合法行仍被导入
    assert r["unique_rules"] == before                         # 坏行不影响唯一规则集合
    rl = c.get("/api/rules").json()                            # 合法结果仍可见
    assert rl["unique"] >= 60


# ------------------------------------------------------------ P-TASK-04/10

def test_ptask04_single_real_build_and_retry_idempotent(c):
    r = c.post("/api/build", json={"rule_id": "R022", "version": ""}).json()
    j = wait_job(c, r["job_id"])
    assert j["status"] == "completed"
    # 任务 ID 对应真正构建进程与产物：rules_file/out_dir 真实存在且有台账
    assert Path(j["rules_file"]).is_file()
    assert Path(j["out_dir"], "ledger.csv").is_file()
    led = Path(j["out_dir"], "ledger.csv").read_text(encoding="utf-8").strip().splitlines()
    assert any(line.startswith("R022,") for line in led)
    # P-TASK-10：同参数重试仅一个有效新任务（幂等复用），旧记录保留
    n_jobs_before = len(c.get("/api/state").json()["job_records"])
    r2 = c.post("/api/build", json={"rule_id": "R022", "version": ""}).json()
    assert r2["reused"] is True and r2["job_id"] == r["job_id"]
    assert len(c.get("/api/state").json()["job_records"]) == n_jobs_before  # 旧记录保留，无重复活动作业


# --------------------------------------------------------------- P-TASK-05

def test_ptask05_counts_per_build_total_60(c):
    r = c.post("/api/build", json={"rule_id": "", "version": ""}).json()
    if not r.get("reused"):
        assert wait_job(c, r["job_id"])["status"] == "completed"
    bl = c.get("/api/builds").json()
    target = next((b for b in bl["builds"] if b["build_id"] == r["job_id"]), None)
    assert target is not None, "全量构建必须注册为构建对象"
    assert target["ledger_total"] == 60, "全量构建台账总计 60（R001—R060）"
    # 按指定构建计数（评委逐构建核对）
    bl2 = c.get("/api/builds", params={"build_id": r["job_id"]}).json()
    assert bl2["counted_build_id"] == r["job_id"]
    assert bl2["total_ledger_rows"] == 60
    assert sum(bl2["counts"].values()) == 60
    # 每个构建的计数与自身台账一一对应，不跨构建累加
    for b in c.get("/api/builds").json()["builds"]:
        assert sum(b["ledger_counts"].values()) == b["ledger_total"]


# --------------------------------------------------------------- P-TASK-06

def test_ptask06_failure_filter_count_reason_codes(c):
    # 演示：构建含未注册（坏记录）规则的规则文件 → 台账 text_only 坏记录
    r = c.post("/api/demo/bad-records-build", json={}).json()
    j = wait_job(c, r["job_id"])
    assert j["status"] == "completed"
    bid = r["job_id"]
    # status 为空 → 全部非 compiled 坏记录
    f = c.get(f"/api/builds/{bid}/failures").json()
    assert f["bad_total"] == 3 and f["count"] == 3
    assert f["bad_by_status"] == {"text_only": 3}
    assert {row["rule_id"] for row in f["rows"]} == {"R901", "R902", "R903"}
    for row in f["rows"]:
        assert row["reason_code"] == "spec_registry_missing"  # 原因与错误码对应
    # 按状态过滤：数量一致
    f2 = c.get(f"/api/builds/{bid}/failures", params={"status": "text_only"}).json()
    assert f2["count"] == 3 and len(f2["rows"]) == 3
    f3 = c.get(f"/api/builds/{bid}/failures", params={"status": "compiled"}).json()
    assert f3["count"] == 1 and f3["rows"][0]["rule_id"] == "R001"
    assert f3["rows"][0]["reason_code"] == "ok_compiled"
    # 全量构建：坏记录计数与状态合计一致，不跨构建累加
    full = next(b for b in c.get("/api/builds").json()["builds"] if b["ledger_total"] == 60)
    ff = c.get(f"/api/builds/{full['build_id']}/failures").json()
    assert ff["count"] == ff["bad_total"] == sum(ff["bad_by_status"].values())


# ----------------------------------------------------- P-TASK-07/08 + P-UX-02

def test_ptask07_08_evidence_and_five_explanations(c):
    run = ensure_run(c)
    rid = run["run_id"]
    pred_rows = [json.loads(x) for x in Path(run["pred"]).read_text(encoding="utf-8").splitlines() if x.strip()]
    uid = pred_rows[0]["audit_unit_id"]
    ev = c.get(f"/api/evidence/{uid}", params={"run_id": rid}).json()

    # P-UX-02 五项解释信息（同一指定审核结果）：
    # ① 指定规则 ID/版本
    assert ev["rule_id"] and ev["rule_version"]
    # ③ 结论与具体理由
    assert ev["unit"]["label"] in ("pass", "reject", "ambiguous")
    assert ev["unit"].get("reason_code") and ev["unit"].get("reason")
    # ④ 材料/源页及区域定位（P-TASK-07：正确材料、无错页）
    assert ev["materials"], "必须展示证据材料"
    tasks = {t["audit_unit_id"]: t for t in server.rows(run["input"])}
    mat_ids = {(m["material_id"], m["page_index"]) for m in tasks[uid]["materials"]}
    for m in ev["materials"]:
        assert (m["material_id"], m["page_index"]) in mat_ids
        assert m["image_url"].startswith("/material/")
    for e in ev["unit"].get("evidence", []):
        assert (e["material_id"], e["page_index"]) in mat_ids, "证据不得引用错材料/错页"
    # 材料图可访问（公开开发集只读）
    assert c.get(ev["materials"][0]["image_url"]).status_code == 200
    # ⑤ 执行产物版本/哈希
    assert ev["artifact_version"] and ev["artifact_version"].startswith("av-")
    assert ev["build_tree_digest"] and len(ev["build_tree_digest"]) == 64
    assert ev["trace_id"]

    # ② 所用规则原文（P-TASK-08：指定版本 + 原文片段 + 规则产物版本）
    builds = c.get("/api/builds").json()["builds"]
    b = next(x for x in builds if x["out_dir"] == run["build_id"])
    rt = c.get(f"/api/rule/{ev['rule_id']}/{ev['rule_version']}",
               params={"build_id": b["build_id"]}).json()
    assert rt["rule_text"].strip()
    assert rt["artifact_version"] == ev["artifact_version"], "规则产物版本与执行所用必须一致"


# --------------------------------------------------------------- P-TASK-09

def test_ptask09_compare_via_run_ids(c):
    run = ensure_run(c)
    n = run["rows"]
    # 历史 runs 下拉选择：以 run_id 发起比较
    r = c.post("/api/compare", json={"run_a_id": run["run_id"], "run_b_id": run["run_id"]}).json()
    assert r["common_units"] == n
    assert r["fixed"] == 0 and r["new_errors"] == 0 and r["unchanged"] == n
    preds = [json.loads(x) for x in Path(run["pred"]).read_text(encoding="utf-8").splitlines() if x.strip()]
    assert set(r["per_rule"]) == {p["rule_id"] for p in preds}  # 按规则版本不混算
    # 手输文件路径模式仍可用
    r2 = c.post("/api/compare", json={"run_a": run["pred"], "run_b": run["pred"]}).json()
    assert r2["unchanged"] == n
    # 运行清单供下拉
    runs = c.get("/api/runs").json()["runs"]
    assert any(x["run_id"] == run["run_id"] for x in runs)
    # 不存在的 run_id 报 404，不静默
    assert c.post("/api/compare", json={"run_a_id": "nope", "run_b_id": "nope"}).status_code == 404


# -------------------------------------------------------------- P-TASK-11

def test_ptask11_kill_resume_completed_records_kept(c):
    ensure_run(c)  # 保证存在已完成记录（"已完成记录不丢"的对照物）
    done_before = {j["job_id"] for j in c.get("/api/state").json()["job_records"]
                   if j["status"] == "completed"}
    assert done_before, "应有已完成作业作为对照"
    # 中断模拟：起一个真实构建作业并立即 kill → interrupted
    killed = None
    for _ in range(3):  # 极小概率竞态（kill 晚于进程退出）则重试
        r = c.post("/api/demo/build-failure", json={}).json()
        k = c.post(f"/api/jobs/{r['job_id']}/kill")
        if k.status_code == 200:
            killed = r["job_id"]
            break
        wait_job(c, r["job_id"])  # 已结束，换下一个新作业重试
    assert killed, "中断模拟必须可演示"
    j = wait_status(c, killed, {"interrupted"})
    assert j["status"] == "interrupted"
    assert j["result"]["interrupted_by"] == "operator_kill"
    # 续跑：同一作业 ID，attempts+1
    rr = c.post(f"/api/jobs/{killed}/resume").json()
    assert rr["resumed"] is True and rr["attempts"] == j["attempts"] + 1
    j2 = wait_job(c, killed)
    assert j2["attempts"] == j["attempts"] + 1
    # 已完成记录不丢
    done_after = {x["job_id"] for x in c.get("/api/state").json()["job_records"]
                  if x["status"] == "completed"}
    assert done_before <= done_after
    # 对已完成作业 kill=409（不可中断）；resume 幂等返回不重复执行
    some_done = next(iter(done_after))
    assert c.post(f"/api/jobs/{some_done}/kill").status_code == 409
    assert c.post(f"/api/jobs/{some_done}/resume").json()["resumed"] is False


# --------------------------------------------------------------- P-TASK-12

def test_ptask12_export_matches_backend(c):
    run = ensure_run(c)
    resp = c.get(f"/api/runs/{run['run_id']}/export")
    assert resp.status_code == 200
    lines = [x for x in resp.text.splitlines() if x.strip()]
    assert len(lines) == run["rows"], "导出行数与后台一致"
    first = json.loads(lines[0])
    assert first["audit_unit_id"] and first["artifact_version"] and first["rule_id"]


# ------------------------------------------------------------- P-TASK-13/14

def test_ptask13_14_activate_and_rollback(c):
    st0 = c.get("/api/state").json()
    builds = c.get("/api/builds").json()["builds"]
    assert builds, "bootstrap 后必有构建"
    target = next((b for b in builds if b["ledger_total"] == 60), builds[-1])
    # 候选激活：新推理绑定候选版本
    a = c.post("/api/activate", json={"build_id": target["build_id"]}).json()
    assert a["active_build_id"] == target["build_id"] and a["tree_digest"]
    assert c.get("/api/state").json()["active_build_id"] == target["build_id"]
    # 版本回滚：回到指定基线版本和 hash
    rb = c.post("/api/rollback", json={"build_id": target["build_id"]}).json()
    assert rb["baseline"] is True and rb["tree_digest"] == target["tree_digest"]
    s = c.get("/api/state").json()
    assert s["active_build_id"] == target["build_id"]
    assert s["baseline_build_id"] == target["build_id"]
    # 恢复原演示状态（不影响断言正确性）
    if st0["baseline_build_id"] and st0["baseline_build_id"] != target["build_id"]:
        c.post("/api/rollback", json={"build_id": st0["baseline_build_id"]})
    assert c.post("/api/activate", json={"build_id": "nope"}).status_code == 404


# --------------------------------------------------------------- P-TASK-15

def test_ptask15_plugin_disabled_zero_calls(c):
    run = ensure_run(c)
    # 禁用 evidence 插件
    t = c.post("/api/plugins/quality.evidence/toggle", params={"enabled": "false"}).json()
    assert t["enabled"] is False
    r = c.post("/api/evaluate", json={"run_id": run["run_id"]}).json()
    skipped = {s["plugin_id"] for s in r.get("skipped", [])}
    assert "quality.evidence" in skipped, "禁用插件必须零调用（skipped）"
    # 启动的作业里不得出现被禁用插件（调用次数=0）
    for jid in r["jobs"]:
        jd = c.get(f"/api/jobs/{jid}").json()
        assert not jd["params"]["plugin"].endswith("evidence"), "禁用插件不得被调用"
    # 其他插件仍有报告（conclusion 完成且含指标）
    for jid in r["jobs"]:
        wait_job(c, jid)
    evs = c.get("/api/evaluations").json()["evaluations"]
    concl = [e for e in evs if e["plugin"].endswith("conclusion") and e["status"] == "completed"]
    assert concl and concl[-1]["metrics"], "健康插件照常出报告"
    # 恢复启用
    assert c.post("/api/plugins/quality.evidence/toggle", params={"enabled": "true"}).json()["enabled"] is True


# --------------------------------------------------------------- P-TASK-16

def test_ptask16_state_persistence_ids_stable(c):
    s1 = c.get("/api/state").json()
    s2 = c.get("/api/state").json()
    assert s1["job_records"] == s2["job_records"], "接口返回必须稳定"
    for key in ("rules", "builds", "runs", "jobs"):
        assert isinstance(s1[key], int) and s1[key] >= 0
    # 与落盘快照一致（重启后由 load_state 恢复，四类对象 ID 不变）
    disk = json.loads((ROOT / "data" / "state.json").read_text(encoding="utf-8"))
    assert s1["rules"] == len(disk["rules"])
    assert s1["builds"] == len(disk["builds"])
    assert s1["runs"] == len(disk["runs"])
    assert s1["jobs"] == len(disk["jobs"])
    assert [j["job_id"] for j in s1["job_records"]] == [j["job_id"] for j in disk["jobs"]]
    assert s1["active_build_id"] == disk["active_build_id"]


# ------------------------------------------------------------- P-UX-03②③

def test_pux03_build_failure_displays_object_reason_action(c):
    r = c.post("/api/demo/build-failure", json={}).json()
    j = wait_job(c, r["job_id"])
    assert j["status"] == "failed", "构建失败必须如实 failed，不伪装 built"
    assert j["result"]["returncode"] != 0
    assert j["result"]["log"].strip(), "必须记录失败原因（错误与步骤）"
    assert "JSONDecodeError" in j["result"]["log"]
    # 失败对象可定位：rules_file/out_dir 均在作业记录中
    assert Path(j["rules_file"]).is_file()
    assert j["out_dir"]
    # 可继续操作：续跑（重试）真实执行且旧记录保留（同 ID，attempts+1）
    rr = c.post(f"/api/jobs/{r['job_id']}/resume").json()
    assert rr["resumed"] is True
    j2 = wait_job(c, r["job_id"])
    assert j2["status"] == "failed" and j2["attempts"] == j["attempts"] + 1


def test_pux03_plugin_failure_three_paths(c):
    # ① inputs 文件不存在 → evaluate 子进程失败：作业 failed + 日志
    r = c.post("/api/demo/plugin-failure", json={"mode": "missing_inputs"}).json()
    j = wait_job(c, r["job_id"])
    assert j["status"] == "failed"
    assert "FileNotFoundError" in j["result"]["log"] or "No such file" in j["result"]["log"]

    # ② inputs 为空列表 → 插件契约失败路径：evaluation_input_invalid，全指标 null
    r = c.post("/api/demo/plugin-failure", json={"mode": "empty_inputs"}).json()
    j = wait_job(c, r["job_id"])
    assert j["status"] == "completed"
    rep = json.loads(Path(r["report"]).read_text(encoding="utf-8"))
    assert "evaluation_input_invalid" in [e["code"] for e in rep["errors"]]
    assert all(v is None for v in rep["metrics"].values())

    # ③ references 为空 → empty_reference_set，全指标 null（不填 0/1）
    r = c.post("/api/demo/plugin-failure", json={"mode": "empty_references"}).json()
    j = wait_job(c, r["job_id"])
    assert j["status"] == "completed"
    rep = json.loads(Path(r["report"]).read_text(encoding="utf-8"))
    assert [e["code"] for e in rep["errors"]] == ["empty_reference_set"]
    assert all(v is None for v in rep["metrics"].values())
    # 评估报告列表能展示失败原因码与失败日志（界面数据源）
    evs = c.get("/api/evaluations").json()["evaluations"]
    assert any("empty_reference_set" in (e.get("error_codes") or []) for e in evs)
    assert any(e["status"] == "failed" and e.get("failure_log") for e in evs)


# ------------------------------------------------------------ P-UX-01/04 数据源

def test_pux01_04_views_data_sources(c):
    """五视图数据源齐全：规则管理/构建状态/审核证据/版本比较/插件配置。"""
    assert c.get("/api/rules").status_code == 200
    b = c.get("/api/builds").json()
    assert {"counts", "total_ledger_rows", "counted_build_id", "builds"} <= set(b)
    assert c.get("/api/runs").status_code == 200
    pl = c.get("/api/plugins").json()["plugins"]
    assert {"quality.conclusion", "quality.evidence"} <= set(pl)
    assert c.get("/").status_code == 200 and "O2 AI商品审核官" in c.get("/").text
    # 演示 fixture 清单可见（P-UX-03 三异常入口数据源）
    fx = c.get("/api/demo/fixtures").json()
    assert Path(fx["bad_rules"]).is_file() and Path(fx["broken_build"]).is_file()
    assert Path(fx["bad_records"]).is_file() and Path(fx["empty_refs"]).is_file()
    assert Path(fx["empty_inputs"]).is_file()
