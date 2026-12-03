# ServicePack 2.0：三维时空资源调度探索报告

**结论：PIVOT。** 时间与物理资源是有意义的第三维，但它只在真实搬运和共享资源进入执行路径后才带来信息。对 CircPack/F 当前支持的 Trap-local CX 模型，门依赖时序不能进一步缩短执行时间；在合法 MTS 运输轨迹中，相同宽度、深度和 CX 数确实会产生不同物理成本。不过，本轮尚未证明一个新调度器能在原始 CircPack 支持的工作负载上稳定胜过 Fast-F，也没有证据支持把当前原型直接包装成顶会级算法。

## 冻结与复现状态

本轮开始时保存了 `servicepack_v2`、`servicepack_fast`、`servicepack_fidelity` 和 `circpack_paper_alignment` 的只读快照。快照记录仓库 HEAD `5c3f3fa40b71bd30db800440959dd6d4b118956e`，含逐文件 SHA-256 清单。复现脚本重新校验清单，并将快照复制到临时目录逐文件比较：四个目录分别核对 1,043、176、4,510、78 个文件，均可恢复且与当前原目录一致。原实验源码和结果没有改动。

复现入口为 [`reproduce.sh`](reproduce.sh)。主要结果位于 `results/reproduction/`：42 条合法列表调度记录、14 个固定路线精确/认证下界结果、原始 MTS QASM/日志/事件、映射候选表、图表和测试日志。实际环境为 Python 3.10.12、SciPy 1.11.1、NumPy 1.25.0；硬件模型配置是 2 个 Trap、每 Trap 容量 10、`comm_cap=0`、FM Gate、`SerialTrapOps=1`、GateSwap。QCCDSim 本地 HEAD 为 `1723586765be896c51fdafc3332dc735e7fb7711`；本地 MTS 目录没有 Git 元数据，故清单保存了关键源文件哈希。

实际 benchmark 的 MTS 输入来自现有编译适配器和 Table III 电路的 CX 投影；另有明确标记的最小手写 QASM 控制组。事件包括真实生成的 Gate、Split、Move、Merge 和 MTS 持续时间。模型仍是 legacy FM，不含 1Q、测量、Reset、Cooling、校准噪声或设备级保真度。Trap 容量、事件依赖、门所在 Trap、离子守恒、段占用及 Junction/Segment/Trap 资源互斥由独立时间戳重放器检查。14/14 精确结果、42/42 列表结果均通过合法性检查；4 组自动化测试通过。

本轮这些队列的总 CX 数均低于 `α=170`，没有触发 cutoff；因此不声称优化了多批次选择或 α 语义。R3D 原型搜索的是有限映射/输入顺序候选，批次组成仍固定为每个 probe 的既定租户集合。

## 用一个例子解释新模型

Circuit A 和 B 都有 4 个量子比特、CX 深度 2、3 个 CX。把 `q0,q2` 放在 Trap 0，把 `q1,q3` 放在 Trap 1：

- A：`CX(0,2); CX(1,3); CX(0,1)`，先在两个 Trap 各做一个本地门，再做跨 Trap 门。
- B：`CX(0,1); CX(0,2); CX(1,3)`，先做跨 Trap 门，再做两个本地门。

这两种有效 QASM 的宽度、依赖深度和 CX 数相同。MTS 对两个 A 租户生成 2 个 Move，固定路线精确 Makespan 为 1.15 ms；对两个 B 租户生成 4 个 Move，精确 Makespan 为 1.88 ms。两组输入的 CX 服务总量都是 600 μs，差异来自真实生成的 GateSwap、Split/Move/Merge 路线和依赖。这里的 A/B 是为隔离因果而构造的最小控制电路，不是论文 benchmark。

但跨 Trap 并非自动有益：同一 A+B 工作负载按原 CircPack 的 trap-local 放置为 0.60 ms；Fast-F 将两个完整电路分置两 Trap 后为 0.30 ms，且没有运输操作。跨 Trap 两 A 的 1.15 ms 说明“依赖时序可区分物理成本”，却不说明它优于原有合法放置。

```mermaid
flowchart LR
  A[租户电路与依赖 DAG] --> B[候选批次与 Trap 映射]
  B --> C[MTS 编译实际 Gate / Split / Move / Merge]
  C --> D[Gate Zone、Trap、Segment、Junction 资源时间图]
  D --> E[列表调度或固定路线精确调度]
  E --> F[选取合法且 Makespan 最短的候选]
```

![依赖模式和 QEC 路线候选的 MTS 结果](results/reproduction/figures/dependency_and_route_sensitivity.png)

## 模型与算法

### CX-only 模型的精确边界

令 `G_t` 是批次中 Trap `t` 上的 CX 数。在两个 Trap 各有一个串行 Gate Zone、每个 CX 都为 100 μs、所有电路 Trap-local、没有跨 Trap 依赖或其他物理操作时：

\[
T_{\mathrm{batch}}^* = 100\,\mu s\;\max_t G_t.
\]

下界来自最繁忙 Gate Zone 的工作量。有限 DAG 在未完成时总有至少一个就绪门；由于同一 Trap 的门只竞争同一个一元资源，工作守恒调度可持续执行到该 Trap 的工作完成。因此，固定 Trap 分配后，门依赖图不能进一步降低这个下界。宽度、逻辑深度和门序列可以影响**装箱是否可行**，但不会在此纯 CX 执行模型中创造超过 `max(G_t)` 的门级并行收益。

这也解释了为何 Fast-F 的静态服务估计有时已经是最优：对实际 Table III 小电路 `4gt13_92`（5 qubits、30 CX）和 `mod5mils_65`（5 qubits、16 CX），原 CircPack Skyline 将两者放入 Trap 0，46 个 CX 在一个 Gate Zone 上需 4.60 ms。Fast-F 和 Gate-count LPT 将两电路分开，两个 Trap 的服务为 3,000 μs 与 1,600 μs，MTS Makespan 为 3.00 ms，正好达到 `100 μs × max(30,16)`。对这组同一输入，Fast-F 的收益是 Trap 分配，不是门级排序。

### 资源时间模型

一条 MTS 路线给出事件集合 `V`。每个事件 `v` 有持续时间 `p_v`、先决事件 `Pred(v)`、离子集合和占用资源集合 `R_v`。目标是最小化 `T`，满足：

\[
s_v \ge s_u+p_u\quad (u\in Pred(v)), \qquad
T\ge s_v+p_v,
\]

且任意两个占用同一一元资源的事件不得重叠。模型资源来自 MTS 实际事件：Gate/GateSwap 使用 Trap 与 Gate Zone；Split/Merge 使用 Trap 与 Segment；Move 使用源/目的 Segment 和经过的 Junction；离子依赖和路由状态约束由 MTS 依赖与重放检查器保留。每个 Trap 仍不能超过 10 个离子。

若把这项工作扩展成完整的多租户问题，还需显式选择租户批次 `b_i`、离子到 Trap 的映射 `x_{i,q,t}` 和路线事件；每个离子只能属于一个起始 Trap，任一 Trap 的占用不超过容量，门只能在两离子同处 Gate Zone 时执行，搬运必须遵守离子守恒与路线邻接。非末批沿用 CircPack 的不可拆电路越线语义：批次在累积 CX 达到或越过 `α` 后关闭。全局目标可写为 `min Σ_b (T_b + H_b)`，其中 `H_b` 是有来源的批次重置/冷却时间；本地模型没有该时间，故主实验只比较 `Σ_b T_b`。本轮算法没有实现这些全局变量，只在给定候选映射/租户集上评分。

原型先枚举有限映射/输入顺序候选，再调用原始 MTS 生成物理路线；随后对**该固定路线**运行工作守恒列表调度或 SciPy MILP 精确安排起始时刻和资源次序，最后用真实路线状态做物理重放。MILP 使用每个一元资源上不可由先后依赖确定顺序的事件对作为析取变量，最坏变量量级为 `O(Σ_r n_r²)`。它只证明“给定这条 MTS 路线的最短执行时间”，不证明映射、路线或批次的全局最优。纯 Trap-local CX 子问题由每 Trap 服务下界直接认证，避免为显而易见的精确解建立数百个 MILP 二元变量。

具体的 R3D 原型只测试五个 QEC-17 候选：默认分区、17-qubit 交互图的均衡最小/最大切边分区，以及两种独立租户的 QASM 线性序列；每个候选都由 MTS 重编译。MILP/贪心评估后选择合法 Makespan 最短者。最小/最大切边候选由枚举 `C(17,9)=24,310` 个平衡分区得到，但只把两个极值送给 MTS；因此它是有限候选搜索，不是全局映射求解。实际 qec 队列中，资源就绪 Greedy 已与精确调度一致，说明 MILP 可以作为小实例 oracle，而不是当前生产算法的必要部件。

## 实验结果

### 原始支持域：CircPack、Fast-F 与 LPT

| 放置 | Trap 0 / Trap 1 的 CX 服务 | Move | MTS Makespan | 固定放置最优性 |
|---|---:|---:|---:|---|
| 原始 CircPack Skyline | 46 / 0 | 0 | 4.60 ms | 精确达到每 Trap 工作量下界 |
| Fast-F | 16 / 30 | 0 | 3.00 ms | 精确达到下界 |
| Gate-count LPT | 30 / 16 | 0 | 3.00 ms | 精确达到下界 |

相对 CircPack，Fast-F/LPT 在该配对输入上减少 34.8%。加入 MTS 合法但跨 Trap 的映射后，精确 Makespan 为 5.59 ms，含 9 个 Move、9 个 Split 和 9 个 Merge；它比 Fast-F trap-local 方案慢 86.3%。固定路线 MILP 可将 MTS 输入顺序优先调度器的 5.68 ms 降 90 μs（1.6%），但没有改变跨 Trap 放置本身不划算的结论。

### 同一工作量下，时间/资源签名不同

| 两租户模式 | 每租户宽度/深度/CX | Move 数 | 列表调度 Makespan | 固定路线精确值 |
|---|---|---:|---:|---:|
| A+A，跨 Trap | 4 / 2 / 3 | 2 | 1.16 ms | 1.15 ms |
| A+B，跨 Trap | 4 / 2 / 3 | 3 | 1.61 ms | 1.51 ms |
| B+B，跨 Trap | 4 / 2 / 3 | 4 | 1.88 ms | 1.88 ms |
| A+B，CircPack trap-local | 4 / 2 / 3 | 0 | 0.60 ms | 0.60 ms（下界认证）|
| A+B，Fast-F trap-local | 4 / 2 / 3 | 0 | 0.30 ms | 0.30 ms（下界认证）|

相同逻辑指标并不能预测跨 Trap 路线工作量：A+A 与 B+B 的 Gate Zone 总忙碌量相同，差异在于 B 的依赖顺序导致 MTS 必须多生成 2 轮搬运，B+B 比 A+A 慢 63.5%。固定路线精确调度只分别将 A+A 降 10 μs、A+B 降 100 μs、B+B 不变；真正的大头是路线事件数量，而不是一个新的门级抢占策略。列表调度的 `cross_tenant_ready_stall_exposure_us` 是就绪事件等待暴露量，多个操作可在同一时段同时计入，不能把它当成独占墙钟时间或加到 Makespan。

### 真实 benchmark CX 投影：QEC-17 + Grover-2

该案例是本地 benchmark 的实际 CX 投影，合计 34 个逻辑 CX；但 QEC 电路宽度为 17，超出 CircPack 每 Trap 10 qubits 的整电路放置范围。因此它只能说明 MTS 路线/资源候选有影响，不能用作 CircPack 与 ServicePack 的公平对比。

| 映射/输入序列 | QEC 交互图切边数 | Move | MTS 事件数 | Greedy / 固定路线最优 Makespan |
|---|---:|---:|---:|---:|
| 默认分区，QEC first | 24 | 18 | 88 | 10.16 ms |
| 最小切边 6，QEC first | 6 | 15 | 79 | 8.07 ms |
| 最小切边 6，Grover first | 6 | 9 | 61 | 5.63 ms |
| 最大切边 26，QEC first | 26 | 18 | 88 | 10.56 ms |
| 最大切边 26，Grover first | 26 | 16 | 82 | 10.32 ms |

五个候选都由相同 MTS 配置编译且通过物理重放。最小切边、Grover first 候选相对默认路线减少 44.6% Makespan 和 50% Move 数；同一最小切边映射只改变无依赖租户在合并 QASM 中的序列顺序，路线从 15 次 Move 降至 9 次，Makespan 从 8.07 ms 到 5.63 ms。说明 MTS 启发式对候选映射与输入顺序敏感。另一方面，资源就绪 Greedy 已达到所有这五个路线各自的固定路线最优值，MILP 没有在最佳候选上再获得门级执行收益。

分区枚举、五次 MTS 编译与五次固定路线精确评估总 CPU 时间为 0.341 s。相对默认模型执行时间节省 4.53 ms，若每次重复都能复用相同映射/路线且批次重置成本相同，约需 75 次重复才能摊平这笔离线搜索 CPU 时间。此估算不含未建模的 Reset/Cooling，不能解释为云端端到端延迟或设备执行收益。

## 新瓶颈与已有工作的边界

本轮确认的瓶颈不是“CX 总量不足以预测任何 QCCD 执行”，而是：**在允许离子跨 Trap、且存在 GateSwap/Split/Move/Merge/共享 Junction 路径时，宽度、深度、CX 数不足以预测 MTS 的物理路线工作量。** QEC-17 分区和租户序列对照提供了真实 CX 投影证据；最小 A/B 电路则把依赖顺序效应隔离出来。反过来，在所有电路 Trap-local 且仅有 CX 的既定模型里，门数下界已经足够。

与之最接近的工作已经覆盖大量单程序硬件时序机制：CircPack 把 QCCD 多租户排程表达为带 Trap 约束的静态二维装箱 [论文](https://arxiv.org/abs/2512.20554)；MQT IonShuttler 将 qubit 分区、依赖图门选择和多区域 shuttling 编排结合 [论文](https://arxiv.org/abs/2505.07928)；TrapSIMD 对 Gate Zone 本地性、全局 Junction 运输同步、拓扑和运输冲突进行建模并调度 [论文](https://arxiv.org/abs/2504.17886)。因此“加 DAG”“加 Junction 资源”或“用 RCPSP/MILP 排事件”本身不是可主张的新贡献。可继续查证的区别只能是把**多租户 co-tenant/批次选择、α 语义、多个租户的映射和跨租户共享运输资源**联合进同一 QCCD 决策过程；本轮五候选原型还不足以证明这种机制新颖或优于强编译器。

相关来源：CircPack 最新 arXiv v2 与[IEEE TQE 期刊 DOI](https://doi.org/10.1109/TQE.2025.3632540)；MQT IonShuttler 与 TrapSIMD 如上；[QCCDSim/ISCA 2020](https://arxiv.org/abs/2004.04706)。这些近邻足以说明研究空间拥挤；本轮检索不是穷尽式新颖性证明。

实现对应关系：原始 Trap-local Skyline 在 [`circpack/schedulers.py`](../../circpack/schedulers.py)；Fast-F 两 Trap 服务搜索在 [`experiments/servicepack_fast/fast_scheduler.py`](../servicepack_fast/fast_scheduler.py)；MTS QASM 与路线适配在 [`experiments/pccs_gonogo/compiler.py`](../pccs_gonogo/compiler.py)；资源列表调度和物理重放在 [`experiments/pccs_gonogo/engine.py`](../pccs_gonogo/engine.py)；本轮固定路线 MILP 在 [`event_scheduler.py`](event_scheduler.py)，最小输入生成与候选搜索在 [`probe_workloads.py`](probe_workloads.py)。MTS 的源代码显示 FM Gate 在容量 10 时为 100 μs、Split/Merge 为 80 μs、Segment Move 为 5 μs、二度 Junction 穿越为 5 μs；GateSwap 可把 3 个 Gate 时间并入 Split，故实验中出现 380 μs Split。这些是历史模拟器参数，不是当前实验硬件的校准值。相应本地位置为 `/root/projects/external/QCCDSim/machine.py:80-99` 和 `/root/projects/external/MTS-QCCD-Compiler/mts/run.py:32-42`、`mts/ejf_schedule.py:152-223`。

## 研究判断与下一步

Fast-F 不需要在其 Trap-local CX 子问题上增加“时间第三维”调度；已证明的最优策略仍是按服务负载平衡 Trap。第三维的物理意义在多 Trap 路线中成立，但现有案例的优化机会主要来自**分区及 MTS 路线选择**，而不是比资源就绪 Greedy 更强的门级时间调度。基于这一点，本轮判断为 **PIVOT**：先把问题改写成“多租户批次、qubit partition 和共享运输路线的联合选择”，不要继续扩展单纯相位互补打分器。

如果继续投入，优先做三项实验：

1. 构造有公开 QASM 和明确硬件容量的多租户队列，包含可跨区与必须跨区的电路；至少多种子比较 CircPack/F（适用时）、MTS 默认编译器、资源就绪 Greedy、路由候选搜索，保留宽度超限单列结果。
2. 对 2–4 个租户的小实例联合枚举 batch、整电路 Trap 放置、qubit partition 与 MTS 路线，建立真正的 global exact oracle；验证启发式增益是否超越单程序 min-cut、固定路线调度和 MTS 编译器自身。
3. 在同一已校准拓扑上获取 Gate Zone 并发、控制器、Junction/路径占用、Reset/Cooling 时延和错误参数，再评估跨租户等待、吞吐和保真度；没有这些数据时只报告 legacy 模型结果。

只有当上述基准显示可重复的跨租户净收益，并且新机制相对现有多区域 DAG/transport 编译器提供额外收益，才适合把这条主线提升为系统论文方向。
