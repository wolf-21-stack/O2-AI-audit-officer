# O2 AI商品审核官 · 参赛系统

把 62 条规则（B001 3.0/3.1 + R001–R060）编译成可执行审核产物，五类命令完成
构建 / 推理 / 标注 / 迭代 / 评估，附可操作产品界面。

## 架构：确定性引擎 + LLM 仅感知

**LLM 只做一件事：把材料图变成结构化事实卡**（字段/值/bbox/可读三态/标签边界/
载体/矩阵格/视图，见 `docs/fact_card.md`）。**裁决全部由确定性引擎按总则顺序执行**：
适用性 → 规则内冲突/例外 → 已证实违规 → 影响结论的未知 → 全部满足。
对照（布局变化/版本变化/变体）组要求结论稳定——纯 prompt 裁决在这类组结构性吃亏，
同输入同输出的引擎则天然稳定、可复现、可回查。

感知后端二选一（`engine/policy.json` 的 `model` 字段决定）：

| 后端 | 用途 | 行为 |
|---|---|---|
| `gold`（默认，无 model） | 开发/自测/离线 | 从官方开发集 gold visible_facts 确定性构造事实卡；隐藏集单元查不到 gold → 落 error，不伪装 |
| `vlm`（config.json 加 `"model"`） | 正式推理 | OpenAI 兼容网关逐材料抽取；校验层强制封闭枚举、`value=null ⇔ readable=false`、bbox 归一化、矩阵补格；格式非法回灌重试 1 次 |

## 快速开始

```sh
# 1. 安装依赖（Python 3.11+）
pip install -r requirements.txt

# 2. 自测（10 组测试，含 64 单元端到端 quality=1.0、官方标注样例、iterate 裁决）
python -m pytest tests/ -q

# 3. 五命令（与官方签名一致）
python app.py build    --rules data/rules/rules.jsonl --config data/rules/config.json --out BUILD_DIR
python app.py infer    --input INPUT_JSONL --artifacts BUILD_DIR --out PRED_JSONL
python app.py annotate --input INPUT_JSONL --targets TARGETS_JSONL --artifacts BUILD_DIR --out ANNO_JSONL
python app.py iterate  --base BUILD_DIR --feedback FEEDBACK_JSON --input REPAIR_JSONL --out CANDIDATE_DIR
python app.py evaluate --plugin plugins.official:conclusion --inputs IN --outputs PRED --references REF --out REPORT

# 4. 产品界面（导入/构建/证据/比较/插件，P-TASK-01…16）
python server.py --port 8100     # 浏览器打开 http://127.0.0.1:8100/
```

## 模型配置（不进发布包）

```jsonc
// data/rules/config.json 末尾加一个键：
{ "general": "…", "supplement": "…", "model": "glm-4.5v" }
```

```sh
export OPENAI_BASE_URL=https://你的网关/v1
export OPENAI_API_KEY=sk-...
# 可选：O2_PERCEIVE_BACKEND=gold|vlm 强制后端；O2_CARD_CACHE=DIR 事实卡磁盘缓存
```

凭据只从环境变量读取，代码与产物目录不落任何密钥。

## 目录

```
app.py               五命令入口（官方签名）
server.py + web/     产品界面（FastAPI + 原生 HTML，状态落盘 data/state.json）
src/
  contracts.py quality.py artifact_hash.py normalization.py   官方契约（原样复用，禁改）
  gateway.py          vlm 网关 + extract_card（prompt/解析/校验/缓存/重试）
  perceive.py         感知层（gold/vlm 双后端 + 事实卡契约）
  engine/             确定性裁决引擎（evaluator + applicability + 9 规则族 + caps 能力库）
  specs/              规则 spec 注册表（62 条全部 compiled）
  annotator.py        标注目标填充（label=整单元结论；invalid_value 需证据引用本字段）
  sop_gen.py          spec → SOP 产物（三者一致同源）
  plugins/            官方双插件（结论质量 + 证据核验）+ 隔离运行器
data/rules/           规则文本 + 配置（含总则/补充说明）
tests/                M0–M5 验收测试（pytest 直跑）
```

## 关键设计决策

- **三态铁律**：缺失（完整清晰范围内确认）≠ 不可读（→ambiguous）≠ 未提交（→按规则）
  ≠ 下载失败（→error）。`execution_status=error + label=null` 只给真故障，不用
  ambiguous 掩盖，也不伪装结论。
- **iterate 离线确定性裁决**：组织方环境无网关。裁决表=引用原文 NFKC 子串核验
  （不实→reject）→ 新参数核验（创设阈值→reject，引总则§5）→ R059/R060 语义缺口
  （→defer）→ 与 baseline 复核结论对比（一致→reject no-op；冲突→defer 待澄清）。
  保证"错误建议不进活动策略"，baseline 永不被覆盖。
- **证据定位**：标注 42 目标按 值+status+label+材料+页码+IoU≥0.5 联合判分；bbox
  全程 normalized_xyxy，不可读区域框遮挡块。
- **产物确定性**：同输入 → 同 tree digest；`artifact_version = av-<摘要前16位>`；
  版本绑定写进每条预测记录（`infer_version_binding` 测试项）。

## 测试基线（2026-12-08）

- 64 开发单元端到端 **quality = 1.0**——**gold 与真实 vlm（deepseek-flash）双后端均 64/64**
- 官方标注样例 3 目标联合正确（7/7×3，vlm 后端亦 3/3，IoU 0.57-0.66）
- L-FUNC-02 全 ambiguous 指标逐项精确相等（quality=0.13125）
- 产品 16 项操作端点全通，界面证据 bbox 定位实测截图通过
- **感知卡变异审计**（`tools/card_mutation_audit.py`，64 单元 × 7 变异族 = 448 次裁决）：
  引擎对"另一个合格感知器"的结构差异（字段落点迁移/{MASK}占位/噪声翻转/bbox 缺失/
  标签拆分/三态 null）稳健；真缺陷类（关键句语料、证书跨盒字段、配对行迁移）已修复
  并由 `tests/test_mutation_findings.py` 回归钉死；剩余翻转均为良性
  （语义真实改变或诚实降级 ambiguous）
- 推理并发化：`O2_INFER_WORKERS`（默认 6），串行/并发输出逐字段等价（test_m9）
