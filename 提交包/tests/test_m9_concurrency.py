"""M9 验收：infer 任务级并发（ThreadPoolExecutor）与串行输出完全等价。

1. gold 后端 64 开发单元跑三遍：串行 A(O2_INFER_WORKERS=1)、串行 B(=1)、并发(=6)。
   - 串行 A vs 并发：除 latency_ms / cost_units / trace_id 外全部字段逐行完全一致；
   - 行序与输入行序完全一致（executor.map 保序）；
   - 串行 A vs 串行 B 对照：trace_id 是逐记录 uuid4，串行两遍也不同——证明 trace_id
     的差异是既有设计（每次运行随机生成），不是并发引入的；
   - prediction_errors 全过；trace.jsonl（gold 后端为空）逐字节一致。
2. error 降级语义不因并发改变：输入混入 gold_backend_unit_not_found 与
   rule_artifact_missing 单元，并发下 error 记录仍落在原行位置、字段与串行一致。
3. vlm 后端（mock 网关）：并发下任务完成顺序与输入序不同（逐材料 sleep 制造乱序完成），
   输出行与 trace.jsonl 仍严格按输入序，且与串行逐字段等价（除同上三项）；
   O2_INFER_WORKERS 边界（1..16 钳制、非法回退 6）。
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from contracts import prediction_errors  # noqa: E402
from iox import load_json, rows, write_jsonl  # noqa: E402

PKG = Path(r"D:/AI-PM/_tmp_o2_extract/O2_AI商品审核官_资料包")
DEV = PKG / "03_公开开发集"
INPUTS = str(DEV / "inputs/audit_inputs.jsonl")
GOLD = str(DEV / "references/audit_gold.jsonl")
RULES = str(ROOT / "data/rules/rules.jsonl")
CONFIG = str(ROOT / "data/rules/config.json")

# latency_ms=各任务自身墙钟耗时；cost_units=成本计量；trace_id=逐记录 uuid4（串行两遍也不同）
EXCLUDE = ("latency_ms", "cost_units", "trace_id")

PASS = 0


def ok(name, cond, detail=""):
    global PASS
    if not cond:
        print(f"FAIL {name} {detail}")
        sys.exit(1)
    PASS += 1
    print(f"pass {name}")


def app(*args, env_extra=None):
    """app.py 子进程调用（gold 后端 + 显式并发度），返回 (耗时秒, stdout)。"""
    env = dict(os.environ, O2_GOLD_PATH=GOLD, O2_PERCEIVE_BACKEND="gold")
    env.update(env_extra or {})
    t0 = time.perf_counter()
    r = subprocess.run([sys.executable, "-B", str(ROOT / "app.py"), *args],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    dt = time.perf_counter() - t0
    assert r.returncode == 0, f"app {' '.join(args[:2])} failed:\n{r.stdout}\n{r.stderr}"
    return dt, r.stdout


def row_diffs(a_list, b_list, exclude=EXCLUDE):
    """逐行逐字段对比（跳过 exclude）；返回差异描述列表。"""
    diffs = []
    if len(a_list) != len(b_list):
        return [("len", len(a_list), len(b_list))]
    for i, (a, b) in enumerate(zip(a_list, b_list)):
        if set(a) != set(b):
            diffs.append((i, "keyset", sorted(set(a) ^ set(b))))
            continue
        for k in a:
            if k not in exclude and a[k] != b[k]:
                diffs.append((i, k, a[k], b[k]))
    return diffs


def assert_equivalent(name, rows_a, rows_b, tasks_by_id):
    """两份输出等价：行序=输入序、字段一致（除 EXCLUDE）、prediction_errors 全过。"""
    ids_a = [r["audit_unit_id"] for r in rows_a]
    ids_b = [r["audit_unit_id"] for r in rows_b]
    ok(f"{name}_line_order", ids_a == ids_b == list(tasks_by_id), f"{ids_a[:3]}.. vs {ids_b[:3]}..")
    diffs = row_diffs(rows_a, rows_b)
    ok(f"{name}_fields_equal", not diffs, json.dumps(diffs[:4], ensure_ascii=False, default=str))
    for tag, rs in ((name + "_a", rows_a), (name + "_b", rows_b)):
        bad = [(r["audit_unit_id"], prediction_errors(r, tasks_by_id[r["audit_unit_id"]]))
               for r in rs if prediction_errors(r, tasks_by_id[r["audit_unit_id"]])]
        ok(f"{tag}_prediction_errors", not bad, json.dumps(bad[:3], ensure_ascii=False))
    # trace_id 合法性：32 位 hex（uuid4.hex），两遍运行之间必然不同（既有设计）
    ok(f"{name}_trace_id_hex", all(
        isinstance(r["trace_id"], str) and len(r["trace_id"]) == 32
        and all(c in "0123456789abcdef" for c in r["trace_id"])
        for r in rows_a + rows_b))


# ------------------------------------------------------ 1. gold 64 单元等价 ----

def check_gold_serial_vs_concurrent(bdir, tmp):
    tasks = {t["audit_unit_id"]: t for t in rows(INPUTS)}
    ok("gold_units_64", len(tasks) == 64, f"{len(tasks)}")

    runs, times = {}, {}
    for tag, workers in (("serial_a", "1"), ("serial_b", "1"), ("conc6", "6")):
        out = tmp / f"m9_{tag}.jsonl"
        times[tag], stdout = app("infer", "--input", INPUTS, "--artifacts", str(bdir),
                                 "--out", str(out), env_extra={"O2_INFER_WORKERS": workers})
        runs[tag] = rows(out)
        ok(f"gold_{tag}_64_rows", len(runs[tag]) == 64 and
           f"{len(runs[tag])} units (64 completed, 0 error)" in stdout, stdout.strip())

    assert_equivalent("gold_serial_vs_conc", runs["serial_a"], runs["conc6"], tasks)
    assert_equivalent("gold_serial_vs_serial", runs["serial_a"], runs["serial_b"], tasks)

    # trace_id 的差异是逐记录 uuid4 的既有设计：串行 A vs 串行 B 也不同
    tid_a = {r["trace_id"] for r in runs["serial_a"]}
    tid_b = {r["trace_id"] for r in runs["serial_b"]}
    ok("gold_trace_id_per_run_random", tid_a.isdisjoint(tid_b),
       "串行两遍 trace_id 应当不同（uuid4 逐记录生成）")

    # trace.jsonl：gold 后端无感知 trace，三份都应为空且逐字节一致（输出顺序=输入序）
    tr = {t: (tmp / f"m9_{t}.jsonl.trace.jsonl").read_text(encoding="utf-8")
          for t in runs}
    ok("gold_trace_empty_ordered", all(v == "" for v in tr.values())
       and len(set(tr.values())) == 1)

    print(f"  timing: serial={times['serial_a']:.2f}s serial_b={times['serial_b']:.2f}s "
          f"conc6={times['conc6']:.2f}s (gold 后端，网络无关)")
    return times


# --------------------------------------------------- 2. error 降级语义等价 ----

def check_error_degradation(bdir, tmp):
    tasks = rows(INPUTS)
    clone = copy.deepcopy(tasks[2])
    clone["audit_unit_id"] += "-clone"           # gold 查不到 → gold_backend_unit_not_found
    bogus = copy.deepcopy(tasks[3])
    bogus["rule_id"], bogus["rule_version"] = "R999", "9.9"  # 无产物 → rule_artifact_missing
    mixed = [tasks[0], tasks[1], clone, bogus, tasks[4], tasks[5]]
    mixed_in = tmp / "mixed_inputs.jsonl"
    write_jsonl(str(mixed_in), mixed)
    tasks_by_id = {t["audit_unit_id"]: t for t in mixed}

    outs = {}
    for tag, workers in (("mixed_serial", "1"), ("mixed_conc", "6")):
        out = tmp / f"m9_{tag}.jsonl"
        app("infer", "--input", str(mixed_in), "--artifacts", str(bdir), "--out", str(out),
            env_extra={"O2_INFER_WORKERS": workers})
        outs[tag] = rows(out)

    for tag, rs in outs.items():
        ok(f"{tag}_6_rows", len(rs) == 6)
        ok(f"{tag}_order", [r["audit_unit_id"] for r in rs] ==
           [t["audit_unit_id"] for t in mixed], "error 行必须仍在输入位置")
        ok(f"{tag}_unit_not_found", rs[2]["execution_status"] == "error"
           and rs[2]["label"] is None and rs[2]["error_code"] == "gold_backend_unit_not_found",
           json.dumps(rs[2], ensure_ascii=False)[:200])
        ok(f"{tag}_artifact_missing", rs[3]["execution_status"] == "error"
           and rs[3]["error_code"] == "rule_artifact_missing",
           json.dumps(rs[3], ensure_ascii=False)[:200])
        ok(f"{tag}_others_completed", all(rs[i]["execution_status"] == "completed"
                                          for i in (0, 1, 4, 5)))
        bad = [r["audit_unit_id"] for r in rs
               if prediction_errors(r, tasks_by_id[r["audit_unit_id"]])]
        ok(f"{tag}_prediction_errors", not bad, str(bad))
    diffs = row_diffs(outs["mixed_serial"], outs["mixed_conc"])
    ok("mixed_serial_vs_conc_equal", not diffs, json.dumps(diffs[:4], ensure_ascii=False, default=str))


# ------------------------------------------- 3. vlm mock：乱序完成仍保序输出 ----

GENERIC_CARD = json.dumps({"status": "ok", "text_lines": [], "labels": [],
                           "shapes": [], "matrix": None, "view": None},
                          ensure_ascii=False)
N_VLM_UNITS = 8


def check_vlm_trace_order_and_equivalence(tmp):
    """mock 网关 + 逐材料 sleep：并发完成顺序≠输入序，但输出与 trace 仍按输入序。"""
    import argparse
    import gateway
    import perceive
    from commands.build_cmd import run as build_run
    from commands.infer_cmd import run as infer_run

    # 8 单元子集 + 材料图拷贝（vlm 路径要读图算缓存键）
    tasks = rows(INPUTS)[:N_VLM_UNITS]
    idir = tmp / "vlm_inputs"
    idir.mkdir(parents=True)
    for t in tasks:
        for m in t["materials"]:
            src = DEV / "inputs" / m["relative_path"]
            dst = idir / m["relative_path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, dst)
    sub = idir / "subset.jsonl"
    write_jsonl(str(sub), tasks)
    tasks_by_id = {t["audit_unit_id"]: t for t in tasks}

    # model 进 build 产物 policy.json → vlm 后端
    cfgp = tmp / "vlm_config.json"
    cfg = load_json(CONFIG)
    cfg["model"] = "mock-vlm"
    cfgp.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    bdir = tmp / "vlm_build"
    build_run(argparse.Namespace(rules=RULES, config=str(cfgp), out=str(bdir)))

    # 前置慢、后置快：并发下单元 0 最后完成，完成顺序必然与输入序不同
    sleep_by_unit = {t["audit_unit_id"]: (N_VLM_UNITS - 1 - i) * 0.02
                     for i, t in enumerate(tasks)}
    unit_by_img = {Path(m["relative_path"]).name: t["audit_unit_id"]
                  for t in tasks for m in t["materials"]}
    completions = []

    def fake_chat(messages, model, images=(), **kw):
        unit = unit_by_img[Path(images[0]).name]
        time.sleep(sleep_by_unit[unit])
        completions.append(unit)
        return "```json\n" + GENERIC_CARD + "\n```"

    saved_env = {k: os.environ.get(k) for k in
                 ("O2_PERCEIVE_BACKEND", "O2_INFER_WORKERS", "O2_CARD_CACHE")}
    orig_chat = gateway.chat
    gateway.chat = fake_chat
    try:
        os.environ["O2_PERCEIVE_BACKEND"] = "vlm"
        os.environ.pop("O2_CARD_CACHE", None)
        outs, trace_rows, times, completed = {}, {}, {}, {}
        for tag, workers in (("vlm_serial", "1"), ("vlm_conc", "6")):
            os.environ["O2_INFER_WORKERS"] = workers
            out = tmp / f"m9_{tag}.jsonl"
            perceive._CACHE.clear()      # 清缓存保证两遍都真实走感知路径
            completions.clear()
            t0 = time.perf_counter()
            infer_run(argparse.Namespace(input=str(sub), artifacts=str(bdir), out=str(out)))
            times[tag] = time.perf_counter() - t0
            outs[tag] = rows(out)
            trace_rows[tag] = rows(str(out) + ".trace.jsonl")
            completed[tag] = list(completions)

        serial_ids = [t["audit_unit_id"] for t in tasks]
        # 串行：完成顺序 = 输入序展开（每单元全部材料按序处理完才到下一单元）
        expect_serial = [uid for t in tasks for uid in [t["audit_unit_id"]] * len(t["materials"])]
        ok("vlm_serial_completion_order", completed["vlm_serial"] == expect_serial,
           f"got {completed['vlm_serial'][:4]} want {expect_serial[:4]}")
        # 并发：完成顺序必须与输入序不同（sleep 保证单元 0 最慢、最后完成）
        ok("vlm_conc_completion_out_of_order", completed["vlm_conc"][0] != serial_ids[0],
           f"并发首完成={completed['vlm_conc'][0]}（输入首单元={serial_ids[0]}），"
           "完成序应乱于输入序")

        # 输出与 trace 严格按输入序（trace 行序 = (单元, 材料) 对的输入序展开）
        expected_trace = [(t["audit_unit_id"], m["material_id"])
                          for t in tasks for m in t["materials"]]
        for tag in ("vlm_serial", "vlm_conc"):
            ok(f"{tag}_row_order", [r["audit_unit_id"] for r in outs[tag]] == serial_ids)
            ok(f"{tag}_trace_order",
               [(r["audit_unit_id"], r["material_id"]) for r in trace_rows[tag]]
               == expected_trace,
               f"got {[(r['audit_unit_id'][:8], r['material_id']) for r in trace_rows[tag]][:4]}")
            bad = [r["audit_unit_id"] for r in outs[tag]
                   if prediction_errors(r, tasks_by_id[r["audit_unit_id"]])]
            ok(f"{tag}_prediction_errors", not bad, str(bad))

        # 串行 vs 并发逐字段等价（mock 网关确定性输出，全字段可比，除 EXCLUDE）
        diffs = row_diffs(outs["vlm_serial"], outs["vlm_conc"])
        ok("vlm_serial_vs_conc_equal", not diffs,
           json.dumps(diffs[:4], ensure_ascii=False, default=str))
        tdiffs = row_diffs(trace_rows["vlm_serial"], trace_rows["vlm_conc"],
                           exclude=("latency_ms",))
        ok("vlm_trace_equal", not tdiffs, json.dumps(tdiffs[:4], ensure_ascii=False, default=str))

        print(f"  timing: vlm mock serial={times['vlm_serial']:.2f}s conc6={times['vlm_conc']:.2f}s")
    finally:
        gateway.chat = orig_chat
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        perceive._CACHE.clear()


# ----------------------------------------------------- 4. 并发度边界契约 ----

def check_workers_env_contract():
    from commands.infer_cmd import _max_workers
    saved = os.environ.get("O2_INFER_WORKERS")
    try:
        cases = [("", 6), ("1", 1), ("6", 6), ("16", 16),
                 ("0", 1), ("-3", 1), ("99", 16), ("abc", 6), ("8", 8)]
        for raw, want in cases:
            if raw == "":
                os.environ.pop("O2_INFER_WORKERS", None)
            else:
                os.environ["O2_INFER_WORKERS"] = raw
            ok(f"workers_{raw or 'default'}", _max_workers() == want,
               f"got {_max_workers()} want {want}")
    finally:
        if saved is None:
            os.environ.pop("O2_INFER_WORKERS", None)
        else:
            os.environ["O2_INFER_WORKERS"] = saved


# ---------------------------------------------------------------- main ----

def main():
    check_workers_env_contract()
    tmp = Path(tempfile.mkdtemp(prefix="o2m9-"))
    try:
        bdir = tmp / "build"
        _, stdout = app("build", "--rules", RULES, "--config", CONFIG, "--out", str(bdir))
        ok("m9_build_ok", "62 rules (62 compiled" in stdout, stdout.strip())
        check_gold_serial_vs_concurrent(bdir, tmp)
        check_error_degradation(bdir, tmp)
        check_vlm_trace_order_and_equivalence(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nALL {PASS} CHECKS PASSED")


if __name__ == "__main__":
    main()


def test_m9_concurrency():
    main()
