# 系统架构

## 当前 A 版

沿用原技术架构的采集、适配、Agent、模型和处置分层。图中虚线标明产线规划接口及启用 GLM 后的工具调用。A 版使用 SQLite 样例进行研判，电流回放另外驱动驾驶舱的正面复核。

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
        COCKPIT["A 版驾驶舱<br/>侧面视频、正面画中画与批次研判"]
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

点击「开始监测」后，后端根据批次数据计算研判。前端在定时抽检或持续越界时调取正面标注，连同批次研判结果提供给质检员。人工确认通过接口更新台账。

## 原始架构设计

原项目架构图涵盖本地演示及计划接入的产线设备。

```mermaid
graph TD
    subgraph 数据采集层["数据采集层（产线物理设备）"]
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
        N1[1.输入节点<br/>assembleBatchFromAdapters<br/>6路数据源登记]
        N2[2.规则判断节点<br/>硬阈值+风险评分]
        N3[3.GLM质量研判节点<br/>ReAct多轮工具调用]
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
        MP[坍落度/扩展度/<br/>倒坍时间预测系数<br/>calibrate.py标定]
    end

    subgraph 输出["输出与闭环"]
        LEDGER[(quality_ledger 台账)]
        HITL[HITL人工确认]
        EXEC["/api/execute-action<br/>闭环调整+重跑研判"]
        COCKPIT[驾驶舱 cockpit]
    end

    PLC --> PLC_A
    ERP --> ERP_A
    CAM --> VIS_A
    ENV --> CTX_A
    PLC_A & ERP_A & VIS_A & CTX_A --> N1
    N2 --> MP
    MP --> N2
    N3 -.工具调用.-> T1 & T2 & T3 & T4
    N5 --> LEDGER
    N4 --> HITL
    HITL --> EXEC
    EXEC --> N3
    LEDGER --> COCKPIT

    classDef prod fill:#e1f5e1,stroke:#2e7d2e
    classDef poc fill:#fff3e0,stroke:#e65100
    class PLC_A,ERP_A,VIS_A,CTX_A poc
    class N3,T1,T2,T3,T4,EXEC prod
```
