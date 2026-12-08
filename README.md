# C30 混凝土质量监测

## 项目介绍

这个项目源于搅拌站出料前的一个质检问题：**发现搅拌状态异常后，质检员凭什么决定这批混凝土可以放行，还是应该复检？** 原方案梳理了两个具体问题。现场对料况的判断依赖经验，搅拌画面、电流时序、配比和计量数据又分散在不同环节，出了异常很难把判断依据串起来。项目从这个环节切入，做了一套 C30 批次质检原型。

[![场景一：混凝土生产质量监测方案架构](docs/demo/project-overview.png)](docs/demo/project-overview.png)

*原始方案图涵盖数据采集、特征提取、模型分析和决策输出。点击查看原图。*

出料前质检分四步进行。

1. **采集批次数据。** 将搅拌画面、电流时序、配比和计量等信息放到同一批次下查看。
2. **触发复核。** 正常批次按时抽检，电流持续越界时打开正面标注图，辅助核对偏干、偏湿和局部结团。
3. **生成研判。** Agent 结合电流特征、视觉样例和 C30 工况规则，给出工作性指标估计、质量判定和处置建议。
4. **人工确认。** 质检员核对依据后确认放行、授权模拟调整或转人工复检，系统将结果写入批次台账。

方案图中的强度风险预测属于后续扩展。当前 Demo 实现并验证的是 C30 搅拌观察、工作性研判和人工处置记录。

## 三个演示场景

| NORMAL · 正常抽检 | DRY · 偏干告警 | WET · 偏湿告警 |
| :--- | :--- | :--- |
| <a href="docs/demo/NORMAL.png"><img src="docs/demo/NORMAL.png" alt="正常批次的抽检画面与放行确认" width="400"></a> | <a href="docs/demo/DRY.png"><img src="docs/demo/DRY.png" alt="偏干批次的料团框与异常处置窗口" width="400"></a> | <a href="docs/demo/WET.png"><img src="docs/demo/WET.png" alt="偏湿批次的标注图与暂停放行提示" width="400"></a> |
| 电流稳定时，系统定时弹出正面标注图。批次研判通过后，质检员确认放行，台账记录为「已放行」。 | 电流持续偏高时，系统弹出偏干告警。点开正面图可核对 6 个疑似料团框的位置和尺寸，再决定是否转人工。 | 电流持续偏低时，系统弹出偏湿告警。正面图标出两个偏湿候选区，质检员可暂停放行并转人工复检。 |
| 演示批次 `C30-20260827-010` | 演示批次 `C30-20260827-009` | 演示批次 `C30-20260827-007` |

## 快速开始

需要 Node.js 22+ 和 Python 3。在项目根目录运行：

```bash
node server.mjs
```

服务启动后，在本机浏览器输入 `http://127.0.0.1:8787/`，在批次下拉框选择前三项之一，点击「开始监测」。

## 质检工作流

1. **查看批次。** 驾驶舱从 SQLite 样例库加载电流时序、视觉特征、配比、气象、运输和设备信息，同时播放侧面监控回放。
2. **触发复核。** 正常批次定时抽检。电流持续高于 60 A 或低于 55 A 时，触发异常处置。三个演示批次可打开相应正面图，查看候选框与检测分数。
3. **生成判定。** Agent 按 C30 工况规则估算坍落度、扩展度、倒坍时间和浆体富裕度，给出质量判定、风险等级与复检建议。
4. **人工处置。** 质检员确认正常批次放行，或将异常批次转人工复检。经过授权的调整可在本地模拟前后差异。操作、研判与运行日志按批次保存。

## 技术架构

沿用原技术架构的采集、适配、Agent、模型和处置分层。图中虚线标明产线规划接口及启用 GLM 后的工具调用。

```mermaid
graph TD
    subgraph 数据采集层["数据采集层（产线接入目标）"]
        PLC[PLC 搅拌机电流]
        ERP[ERP 配比/库存]
        CAM[搅拌机/卸料摄像头]
        ENV[气象/运距/设备]
    end

    subgraph 数据接入适配层["数据接入适配层 adapters/"]
        PLC_A[plc-adapter<br/>POC=sqlite<br/>目标接口=OPC UA/Modbus]
        ERP_A[erp-adapter<br/>POC=sqlite<br/>目标接口=REST/MES]
        VIS_A[vision-adapter<br/>POC=sqlite<br/>目标接口=RTSP+视觉模型]
        CTX_A[context-adapter<br/>POC=sqlite<br/>目标接口=天气API+调度]
    end

    subgraph Agent["Agent 主流程 agent.mjs（5节点 + ReAct循环）"]
        N1[1.输入节点<br/>assembleBatchFromAdapters<br/>登记批次数据来源]
        N2[2.规则判断节点<br/>C30 阈值、指标估算及风险评分]
        N3[3.质量研判节点<br/>默认规则 · 可选 GLM 工具调用]
        N4[4.分支与HITL节点<br/>合格/异常分支]
        N5[5.台账归档节点<br/>写quality_ledger]
        N1 --> N2 --> N3 --> N4 --> N5
    end

    subgraph 工具["Agent 工具（function calling）"]
        T1[query_history_batches]
        T2[check_material_inventory]
        T3[simulate_adjustment]
        T4[get_grade_rules]
    end

    subgraph 模型层["模型层 model-params.json"]
        MP["C30 工作性预测参数<br/>坍落度、扩展度、倒坍时间、浆体富裕度"]
    end

    subgraph 输出["输出与闭环"]
        LEDGER[(quality_ledger 台账)]
        HITL[HITL人工确认]
        EXEC["独立后端接口<br/>调整模拟与重新研判"]
        COCKPIT["驾驶舱<br/>侧面视频、正面画中画与批次研判"]
    end

    DB[("SQLite 样例批次与电流时序")]
    EVIDENCE["预存正面标注与侧面回放"]
    TRIGGER["电流回放<br/>正常定时抽检 · 持续越界告警"]
    FRONT["读取正面标注"]

    PLC -.规划接入.-> PLC_A
    ERP -.规划接入.-> ERP_A
    CAM -.规划接入.-> VIS_A
    ENV -.规划接入.-> CTX_A
    DB --> N1
    DB --> TRIGGER --> FRONT --> COCKPIT
    EVIDENCE --> FRONT
    EVIDENCE --> COCKPIT
    PLC_A & ERP_A & VIS_A & CTX_A --> N1
    N2 --> MP
    MP --> N2
    N3 -.启用 GLM 时调用.-> T1 & T2 & T3 & T4
    N5 --> LEDGER
    N4 --> COCKPIT --> HITL
    HITL --> LEDGER
    EXEC --> N2
    LEDGER --> COCKPIT

    classDef prod fill:#e1f5e1,stroke:#2e7d2e
    classDef poc fill:#fff3e0,stroke:#e65100
    class PLC_A,ERP_A,VIS_A,CTX_A poc
    class N3,T1,T2,T3,T4,EXEC prod
```

### 数据接入与批次组织

系统以 `batchId` 作为批次关联键。SQLite 分表保存批次主信息、电流测点、视觉特征、配比和环境上下文，质量规则按混凝土标号匹配。驾驶舱通过 `GET /api/batches` 选择批次，Node.js 服务调用 Python 的 `query_case.py` 读取 SQLite 并组装输入，台账和日志写入由 `mutate.py` 处理。电流、视觉、配比库存和环境四类适配器为输入登记来源，Agent 在 `dataSourceTrace` 中保留这些记录，后台可据此核对本次用了哪些样例数据。[数据库结构](local-agent/db/schema.sql) · [适配层](local-agent/adapters/)

### C30 规则预测与 Agent 研判

点击「开始监测」时，驾驶舱调用 `POST /api/run-agent`，传入当前批次号。后端结合批次电流和干湿、结团、离析等特征识别 C30 工况，再按规则区间分段插值，生成坍落度、扩展度、倒坍时间和浆体富裕度估计。规则节点将估计值和批次特征对照质量目标，给出风险等级。电流区间有重叠时，干湿与离析等特征帮助区分工况。

峰值电流缺失、为零或格式无效时，系统要求人工复核。视觉结团、材料状态异常和规则越界也会触发复核，GLM 的合格建议无法覆盖这道闸门。常规演示由本地规则给出质量结论和处置建议。配置 GLM 时，研判节点可以查询历史批次、库存和标号规则，或调用调整模拟工具。接口把预测、研判、研判引擎和节点耗时返回给驾驶舱。[Agent 实现](local-agent/agent.mjs) · [C30 参数](local-agent/model-params.json)

### 电流回放与正面复核

批次研判返回后，驾驶舱通过 `GET /api/current-stream?batchId=…` 取得该批次的完整电流样例，逐点绘制曲线。侧面视频在监测区继续播放。正常演示批次约在第 6 秒定时抽检。从回放第 3 秒起，当连续 10 个回放点向同一方向越过 55–60 A 区间，前端进入异常复核。

三个演示批次各自关联一张正面标注图。触发复核后，驾驶舱读取对应图片，在侧面视频右下角显示画中画。点击图片可查看局部候选框、尺寸和分数。YOLO 检测和纹理分类在离线实验中产生这些结果，本地演示使用已保存的输出作为复核依据。其他批次持续越界时，若无配对样本，页面提示转人工复检。[视觉训练与评测](docs/vision-model.md)

### 人工处置与可追溯记录

驾驶舱将批次研判和正面证据一起呈现给质检员。`POST /api/hitl-action` 接收批次号和当前研判的 `ledgerId`，在同一事务中更新台账并记录人工操作。正常批次可由质检员确认放行，异常批次先转人工，通过「录入复检」提交四项演示读数，后端按标号规则校验，通过后才进入待放行。台账保留初次研判和放行依据。

偏干场景可调用后端查看调整模拟结果。模拟结果供质检员参考，独立的演示复检记录作为放行依据。驾驶舱用于本地流程演示，人工身份和复检数据来自演示操作。

**以偏干批次 `C30-20260827-009` 为例**，Agent 先用 SQLite 批次特征给出「异常待确认」。回放电流持续高于 60 A 后，页面弹出偏干告警并展示 PAIR-037 的 6 个候选框。质检员选择转人工后，台账状态更新为「已转人工」。下方后台截图记录了同一批次的研判过程。

## Agent 研判与后台日志

驾驶舱展示批次结论，后台日志记录这条结论是怎么得出的。用同一个批次号可核对数据从哪来、每个节点做了什么、用了哪种研判引擎，以及结果是否写入质量台账。

[![异常批次 C30-20260827-009 的后台运行日志](docs/demo/agent-backend-log.png)](docs/demo/agent-backend-log.png)

*异常批次 C30-20260827-009 的实机记录。样例来自 SQLite，本次由本地规则完成研判，结论为「异常待确认」。点击查看大图。*

- **实时后端事件**按时间显示批次请求、SQLite 读取、研判节点的输出和台账归档结果。
- **Agent 运行日志**可按批次号查询输入、规则判断、质量研判、处置分支和归档各节点的记录与耗时。
- **批次研判详情**显示所用数据源、研判引擎、风险与处置建议。使用本地规则时显示 0 次工具调用。启用 GLM 后，可查看实际工具调用的名称、参数、耗时和返回结果。

在本地后台日志页点击「触发异常批次」，可复现截图中的查询流程。驾驶舱提交的放行确认、转人工等操作记录可通过台账和处置接口按批次核对。

## C30 样例规则

驾驶舱用 55–60 A 作为示例监测区间。下表列出 Agent 五档插值参数，电流落在重叠区间时还需要结合批次的干湿、结团和离析特征识别工况。

| 工况 | 电流（A） | 坍落度（mm） | 扩展度（mm） | 倒坍时间（s） |
| :--- | ---: | ---: | ---: | ---: |
| 正常 | 55–60 | 160–200 | 530–570 | 2.5–4.5 |
| 轻微偏干 | 60–70 | 150–160 | 500–520 | 4.6–5.5 |
| 严重偏干 | 70–80 | 120–140 | 450–490 | 5.6–7.0 |
| 轻微偏湿 | 45–55 | 200–210 | 580–610 | 1.8–2.4 |
| 严重偏湿 | 40–50 | 220–240 | 620–660 | 1.0–1.7 |

规则阈值用于这套 C30 演示，浆体富裕度目标为 ≥15%。区间和计算参数可查阅 [C30 模型参数](local-agent/model-params.json)。

## YOLO 模型工作台

**已核实至少 302 张去重原图参与训练。** 项目从单类料团检测与分割开始，逐步扩展到 NORMAL、DRY、WET 三类，再分别适配侧面和俯视机位。

| 代表性任务 | 模型 | 输入尺寸 · Batch | 训练轮次 |
| :--- | :--- | :--- | :--- |
| 早期三状态检测 · 100 张原图 | YOLO26n | 640 px · 2 | 120 轮 |
| 后续俯视料团检测 · 60 张原图 | YOLO26n | 640 px · 12 | 20 轮 |
| 俯视纹理分类 · 六区采样 | YOLO11n-cls | 224 px · 32 | 第 5 轮提前停止 |

[![后续 YOLO 检测和纹理分类的训练曲线](docs/workbench/training-curves.png)](docs/workbench/training-curves.png)

[早期训练曲线](docs/workbench/history/training-curves-100.png) · [训练迭代与原图统计](docs/vision-training-history.md) · [完整参数与逐轮记录](docs/vision-model.md)

### 训练曲线解读

上图是后续两轮实验的逐轮记录。20 轮俯视检测中，定位损失由 **1.83 降至 1.23**，分类损失由 **2.41 降至 1.27**。该任务在末轮记录的 mAP50 为 **0.725**，评估使用训练原图回看。纹理分类在第 5 轮提前停止，训练损失由 **0.355 降至 0.101**，验证裁片 Top-1 为 **92.6%–96.3%**。整张图的状态表现另见下方 45 张合成盲测。

[![早期 100 张三状态 YOLO26n 的 120 轮训练曲线](docs/workbench/history/training-curves-100.png)](docs/workbench/history/training-curves-100.png)

早期三状态任务的训练损失总体下降，验证 mAP 在中后段仍有波动。归档报告给出的 **20 张内部验证图**结果如下：

| mAP50 | mAP50–95 | Precision | Recall |
| :--- | :--- | :--- | :--- |
| 0.3530 | 0.2222 | 0.5052 | 0.3254 |

按这组验证的统计口径，约一半预测框能匹配参考标注，约三分之一的参考目标被找回。后续俯视实验使用了不同样本和划分，指标按各自任务理解。[早期混淆矩阵](docs/workbench/history/confusion-matrix-100.png) · [120 轮训练 CSV](docs/workbench/history/training-results-100.csv)

### 训练结果预览

| NORMAL · 正常 | DRY · 偏干 | WET · 偏湿 |
| :--- | :--- | :--- |
| <a href="docs/workbench/history/normal.jpg"><img width="400" src="docs/workbench/history/normal.jpg" alt="早期正常样本预测总览"></a> | <a href="docs/workbench/history/dry.jpg"><img width="400" src="docs/workbench/history/dry.jpg" alt="早期偏干样本预测总览"></a> | <a href="docs/workbench/history/wet.jpg"><img width="400" src="docs/workbench/history/wet.jpg" alt="早期偏湿样本预测总览"></a> |

三列来自同一轮早期三状态模型，按原图状态分组。置信度阈值 **0.15** 时，60 张回看图共输出 **626 个候选框**。点击图片可查看原尺寸预测框。

后续实验的完整图集可在本地服务启动后查看。

- **60 张料团检测回看**。在本机浏览器输入 `http://127.0.0.1:8787/docs/workbench/detection-review/index.html`，可按状态筛选并对照参考框、两版模型预测和纹理采样。
- **63 张整图分类对照**。在本机浏览器输入 `http://127.0.0.1:8787/docs/workbench/texture-review/index.html`，可逐张查看 45 张合成盲测图与 18 张留出的验证／测试图。

### 训练迭代

| 阶段 | 训练与数据调整 |
| :--- | :--- |
| 料团定位 | 先用单类 YOLO26n 做料团检测，再用 36 张图试验实例分割，探索怎样标出料团边界。 |
| 干湿三分类 | 从偏湿单类加到偏湿／正常双类，最后加入偏干。100 张三状态任务包含 49 张人工标注或复审图、51 张预标注图，共 622 个框。 |
| 标签复审与复训 | 复查料面边界和状态标签，保留 119 张 CPU 候选实验，以及 112 张、143 张的后续三态任务。早期归档共 15 条任务，13 条完成。 |
| 机位适配 | 侧面迭代固定 ROI 分类，俯视分别训练料团检测和整图纹理分类。 |

[查看训练任务逐项划分与 302 张原图统计](docs/vision-training-history.md)

### 完整训练参数

| 配置 | 早期三状态检测 | 后续俯视料团检测 | 俯视纹理分类 |
| :--- | :--- | :--- | :--- |
| 模型 | YOLO26n | YOLO26n | YOLO11n-cls |
| 数据 | 80 张训练 · 20 张验证 | 60 张原图参与训练回看，含裁片与重复采样共 176 条训练输入 | 42 张训练、9 张验证、9 张测试，另加入旧审核框，共 1,620 个训练裁片 |
| 输入尺寸 · Batch | 640 px · 2 | 640 px · 12 | 224 px · 32 |
| 配置轮次 · 实际轮次 | 120 · 120 | 20 · 20 | 12 · 5 |
| 设备 · 随机种子 | CPU · 0 | MPS · 42 | MPS · 42 |
| 优化器 · 初始学习率配置 | auto · 0.01 | AdamW · 0.0008 | AdamW · 0.0002 |
| 预热轮次 · 权重衰减 | 3 · 0.0005 | 3 · 0.0005 | 3 · 0.0005 |
| 冻结层 · 早停耐心值 | 无 · 100 | 6 · 0（关闭） | 8 · 4 |
| HSV 配置 · 水平翻转 | 0.015／0.7／0.4 · 0.5 | 0.015／0.7／0.4 · 0.5 | 0／0.06／0.12 · 0.5 |
| 平移 · 缩放 | 0.10 · 0.50 | 0.08 · 0.20 | 0.10 · 0.50 |

完整配置保留训练、验证及导出选项，归档中的本机路径已简化。[早期三状态检测 YAML](docs/workbench/history/training-args-100.yaml) · [俯视料团检测 YAML](docs/workbench/detection-args.yaml) · [纹理分类 YAML](docs/workbench/classification-args.yaml)

## 评估与验证

![45 张合成盲测图上的新旧纹理模型对比](docs/workbench/blind-test.png)

- **YOLO 局部检测**。第 22 批在训练原图回看中，DRY 命中 40 个参考框，同时有 45 个误报。这项结果用于检查漏框和误框。
- **整图干湿分类**。在 45 张合成盲测图上，新旧模型总一致数均为 29 张。复训后 NORMAL 从 6/15 提升到 13/15，WET 从 8/15 降到 1/15。偏湿误判主要集中在 DRY。
- **批次规则回测**。300 条 SQLite 规则样例上，合格／异常 F1 为 1.000，坍落度 MAE 为 3.66 mm。可运行 `node local-agent/evaluate.mjs` 复查规则与样例的一致性。[完整评估记录](local-agent/eval-result.json)
- **端到端演示**。在同一页面连续跑完 NORMAL、DRY、WET。正常确认放行，偏干和偏湿转人工，三条操作均在 SQLite 台账中核对通过。

三个场景共用侧面回放，正面展示各自的标注素材。电流、批次特征与台账由本地 SQLite 提供，Agent 默认使用 C30 规则生成研判和处置建议。[系统架构](docs/architecture.md)

## 接口与项目目录

| 用途 | 入口 |
| :--- | :--- |
| 服务与批次 | `GET /api/health`、`GET /api/batches` |
| 电流时序与批次研判 | `GET /api/current-stream?batchId=…`、`POST /api/run-agent` |
| 处置记录、台账与日志 | `POST /api/hitl-action`、`GET /api/ledger`、`GET /api/agent-run-logs?batchId=…` |
| 后端调整模拟 | `POST /api/execute-action`，返回调整前后指标和重新研判结果 |

- 驾驶舱与后台页由 [Node.js 服务](server.mjs)提供。
- [Agent 主流程](local-agent/agent.mjs)、[数据适配器](local-agent/adapters/)及 [SQLite 样例数据库](local-agent/db/quality-agent-demo.sqlite)位于 `local-agent/`。
- 三场景截图在 `docs/demo/`，训练曲线、逐轮 CSV 和完整图集在 `docs/workbench/`。

<details>
<summary>开发验证命令</summary>

```bash
node --test local-agent/test.mjs
node local-agent/chaos.mjs
node local-agent/evaluate.mjs
```

</details>

### Agent 三组对照

在同一批次样本上对照纯规则、规则加 GLM、规则加 GLM 和工具调用。报告区分真实模型响应、规则降级与跳过，并单列两组 GLM 均完成的配对批次。默认 SQLite 数据用于规则回归。评估真实效果时用 `--dataset` 提供独立标注集。

```sh
node local-agent/evaluate.mjs --compare --limit 10 --json agent-comparison.json
node local-agent/evaluate.mjs --compare --dataset /path/to/holdout.json --json agent-holdout.json
```

独立标注 JSON 包含 `provenance` 和 `batches`。每条记录包含 Agent 输入 `batch`、可选的标号规则 `rules`，以及独立标注 `reference`。`reference.judgement` 可填 `合格` 或 `异常`，可另填 `rootCause`、`slump` 和 `spread`。缺少 GLM 密钥时，报告将两组 GLM 标为未运行。工具组查询历史时排除当前批次以及研判时点之后的记录。

### 视觉原帧推理与独立评估

提供本地分类权重及原图清单后，后台可对同一批次的原始帧运行视觉分类。独立评测工具按批次检查数据划分，并报告各类召回率、偏湿错判偏干次数和低置信度复核数。[原帧推理与评测配置](docs/vision-model.md#本地原帧推理与独立验证)

## 本地部署

### 启动服务

准备 Node.js 22 或更新版本，以及带 `sqlite3` 模块的 Python 3。进入包含 `server.mjs` 的项目根目录，保留 `assets/` 与 `local-agent/`。发布包已附带包含 300 个 C30 演示批次的 SQLite 样例库，解压后即可启动。

```bash
node --version
python3 -c 'import sqlite3; print(sqlite3.sqlite_version)'
node server.mjs
```

| 页面 | 本地地址 |
| :--- | :--- |
| 质检驾驶舱 | `http://127.0.0.1:8787/` |
| 后台日志与质量台账 | `http://127.0.0.1:8787/backend-console.html` |

服务默认监听本机的 `127.0.0.1:8787`，仅通过静态路由提供公开页面、演示素材和已提交的样例报告。配置文件、源代码和 SQLite 数据库由后台在本机读取。端口被占用时，macOS 或 Linux 上可用 `PORT=8799 node server.mjs` 改用 8799，并在访问地址中替换端口。停止服务时按 `Ctrl+C`。

### 启动后自检

在另一个终端执行以下命令，先检查服务，再运行一个 NORMAL 批次。

```bash
curl -fsS http://127.0.0.1:8787/api/health

curl -fsS http://127.0.0.1:8787/api/run-agent \
  -H 'Content-Type: application/json' \
  -d '{"batchId":"C30-20260827-010"}'
```

健康检查中确认 `ok` 和 `database.exists` 均为 `true`。默认规则模式下，示例批次从 SQLite 读取，研判返回「合格」。随后可到后台页按批次号查看研判日志和台账记录。最新的合格、异常研判结果分别写入 `local-agent/reports/latest-qualified-result.json` 和 `local-agent/reports/latest-abnormal-result.json`。

### 可选配置

默认启动使用 C30 规则研判。要启用 GLM，在项目根目录的 `.env` 写入以下配置，替换密钥后重启服务。

```dotenv
GLM_API_KEY=your_api_key
GLM_MODEL=glm-4
```

通过 `/api/health` 的 `glm.configured` 检查密钥是否已加载，再从研判响应的 `result.decisionMeta.decisionEngine` 确认该次运行采用的引擎。
