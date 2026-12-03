# Shuttle-Aware Adaptive Packing：初步可行性报告

## 结论

**结论：CONDITIONAL GO，但仅建议继续验证受限的、编译器代价驱动的跨 Trap 映射；“原始支持范围内的跨 Trap 装箱能靠空间利用提升抵消运输成本”目前为 NO-GO。**

在 CircPack 原生可放入单 Trap 的 9 个基准电路和 19 个小队列中，跨 Trap 候选没有稳定的物理模型收益；队列中所有 D/E 跨 Trap 方案都慢于更强的 Trap-local 对照。相反，在原系统不能直接容纳的 13–18 qubit 扩展电路中，物理编译器评分的候选选择在 4 个 α 合法样本上均优于连续分割基线，降幅为 5.1%–21.9%。这是合法 MTS 事件模型上的正例，不是当前硬件实测，也不能证明增加空间利用率本身抵消了 Shuttle。

## 系统决策与试验范围

论文将每个 Trap 建模为独立矩形装箱实例，明确以牺牲一部分装箱效率换取电路不跨 Trap、从而避免额外 Shuttle；Algorithm 2 按宽度降序，在 Trap skyline 中选择使结束层最早的放置，并在累计 2Q 门达到 α 时切出新批次。[论文 §III-B、Algorithm 2](https://arxiv.org/html/2512.20554v2#S3.SS2)

本地实现对应 [schedulers.py](../../circpack/schedulers.py#L23)：按宽度排序，比较两个 Trap 内的所有连续 qubit 窗口，以 `(开始层, Trap 编号, Trap 内起点)` 打破并列；宽度超过 10 会被拒绝。其核心结构限制是“一个电路必须整体属于一个 Trap”，而不是一般的 qubit 数不够。该选择避免跨 Trap 门和搬运，但可能让 Trap 的门工作量不平衡。设备相关参数采用 2 个线性 Trap、每 Trap 容量 10、T0–J0–T1；MTS 编译入口显式 `comm_cap=0`，未让默认值额外扩容。MTS 的 FM 门、GateSwap、Split/Merge、Move 和 Junction 时间沿用本地适配配置（FM 10-ion Trap 下 100 μs、Split/Merge 80 μs、Move 5 μs、二度 Junction 5 μs）。这些是历史模拟器参数，不是当前设备校准值。[MTS-QCCD-Compiler](https://github.com/ashsaki/MTS-QCCD-Compiler)；[QCCDSim 架构论文](https://arxiv.org/abs/2004.04706)

适配器复用既有 CircPack CX 电路目录和 MTS 编译器，编译出 Gate/Split/Move/Merge 事件；同一事件调度器按事件依赖和 trap、gate zone、segment、junction 资源互斥安排起止时间。MTS 根据同一组每电路 CX 依赖重新排物理事件，没有强制每个门沿用 CircPack 矩形图中的起始层；所以这里测试的是“CircPack 映射交给同一物理编译/调度器后的可执行时间”，不是锁定 CircPack 时间放置的逐层回放。没有把逻辑层数折算成微秒，也没有人为添加 Shuttle。形式队列限定为 2Q 门总数低于 α=170 的单批任务；19 个队列实际总门数为 24–60，因此本轮没有触发 cutoff。Table 3 的单电路中 `multiplier_n15` 有 246 个 2Q 门，作为诊断保留但不纳入 α 合法比较。

## 候选方法与结果

下表队列结果来自同一批 19 个任务集合：3 个固定队列和 8 个预先固定种子（20554–20561）各生成 3、4 租户队列。随机采样取每个种子的第一个可行样本；电路宽度不超过 5、总宽度不超过 18、累计 2Q 门小于 170，且要求原始排程能形成单批、qubit 映射不重叠。结果因而适用于这组轻量负载，不能外推为任意队列分布。

| 方法 | 实际改变的决策 | 19 队列平均 MTS 模型 makespan | 相对结果 |
|---|---|---:|---|
| A Original CircPack | 原始 trap-local Skyline 放置 | 3189 μs | 基准；无 Move/Split/Merge |
| B Improved Trap-local | 穷举 2-bin 整电路分配，最小化每 Trap 的 2Q 工作量最大值 | 2353 μs | 相对 A 配对降低 24.48%；16 胜、3 平、0 负 |
| C Global | 忽略 Trap 边界轮转分配 qubit | 3636 μs | 比 B 平均差 54.33%；18 负、1 平 |
| D Limited Cross | 从一电路最多搬 2 个 qubit 至另一 Trap，优先低 cut | 3019 μs | 相比 B 在 19/19 队列更慢，平均差 29.29% |
| E Interaction-aware | 穷举交互图分割，先最小化 cut，再平衡门负载 | 3091 μs | 相比 B 在 19/19 队列更慢，平均差 32.92% |
| F Shuttle-cost-aware | 编译并重放 A–E 候选，选实际模型 makespan 最小者 | 2353 μs | 16 次选择 B、3 次选 A；没有选跨 Trap 候选 |
| G Local search | 对已胜过基线的跨 Trap 映射做至多 12 次两 qubit 映射交换 | 未对队列启动 | 队列中没有跨 Trap 正例，按预定规则不触发 |

F 的候选集中包含基线 A，因此它是“编译器测量后的候选集选择器”，可视作该小候选集的经验上界，不是独立泛化的在线启发式；它的 4/4 正例证明候选集中有更快的合法映射，不证明新任务上也会获得同等收益。

B 的改善来源不是跨 Trap，也不是 qubit-time 面积变大，而是原始 skyline 的 trap 分配可能产生较偏的 Trap 门负载；B 仍保持每个租户单 Trap，通过精确的小规模分配把 2Q 工作尽量均衡。B 的二分搜索平均 CPU 时间约 0.076 ms。F 的队列 CPU 包含所有候选 MTS 编译和重放；其均值 296 ms、中位数 53 ms，并有一个约 4.5 s 的首个候选离群值，不能等同于可部署的快速启发式。

单电路测试覆盖 Table 3 全部 14 个交互图。对于 CircPack 可支持的 9 个宽度不超过 10 电路，F 均选原始 Trap-local 放置；C 平均比本地基线慢 32.0%，D 慢 21.1%，E 慢 21.9%。即便 2Q 门图上的 exact cut 更小，额外 Split/Move/Merge 也可能压过收益。例如 `bv_n14` 的连续扩展基线为 2110 μs；交互图最小 cut 从 10 降到 4 的 E 方案却为 4160 μs，含 8 次 Move 和 2860 μs 的运输原语时长；最多迁移 2 个 qubit 的 D 方案 cut=8、Move=2，反而达到 1940 μs。`multiply_n13` 也出现 E 的 cut=7、5460 μs 高于连续基线 5270 μs，而 D 的 cut=11、5000 μs 更快。**Cut 数不能替代真实路由代价。**

宽度超过单 Trap 的电路是独立扩展域，原始 CircPack 不接受这些输入，故基线标为“连续跨 Trap 扩展映射”，没有冒称为原始 CircPack。以下 4 个样本均不超过 α：

| 电路（宽度，2Q 门） | 连续扩展基线 | F 选择（候选） | 模型 makespan 改善 | Move / Split / Merge | 运输原语时长 |
|---|---:|---:|---:|---:|---:|
| `multiply_n13`（13，40） | 5270 μs | 5000 μs（D） | 5.12% | 6/6/6 → 5/5/5 | 2220 → 1750 μs |
| `bv_n14`（14，13） | 2110 μs | 1940 μs（D） | 8.06% | 3/3/3 → 2/2/2 | 810 → 640 μs |
| `qec9xz_n17`（17，32） | 5540 μs | 4960 μs（E） | 10.47% | 9/9/9 → 9/9/9 | 4230 → 2430 μs |
| `bigadder_n18`（18，130） | 16920 μs | 13210 μs（E） | 21.93% | 10/10/10 → 3/3/3 | 4400 → 810 μs |

F 相对这 4 个连续扩展基线平均改善 11.39%（样本标准差 7.35%，4/4 获胜）。获胜不是统一来自降低门图 cut：`multiply_n13` 的 D cut 反而由 8 升到 11，收益来自 MTS 路由输出少一次 Move/Split/Merge。`bigadder_n18` 的 E 将 cut 74 降至 2，运输序列从 10 组降为 3 组，是最大的收益案例。受限 G 搜索对 `multiply_n13`、`qec9xz_n17` 分别再降 4.20%、3.63%，对另外两个打平；相对基线 4 个都胜，但 G/F 只在 2/4 电路继续改进，且每电路增加约 0.10–0.63 s 的候选编译和重放时间。交互图 cut 的随机最优并列分区也不稳定：`bv_n14` 的 5 个预先固定种子均劣于连续基线，`multiply_n13` 仅 1/5 胜。

因此，扩展域的正例应归因于 **跨 Trap 边界附近的候选映射经 MTS 实际运输序列评分后，减少了 MTS 中的运输操作/时长**，而不是逻辑 qubit-time 利用率提高。本轮各 mapping 的逻辑矩形面积和电路宽度并未变化，也未测得装箱空洞减少。`bigadder_n18` 的事件模型 Gate Zone 平均占用由 46.4% 增至 50.3%，Junction 占用由 0.59% 降至 0.23%；这些是模型内以事件时长/模型 makespan 归一化的诊断值，不是设备测量。

## 物理合法性与边界

独立重放接受 215 条 MTS 轨迹：14,711 个事件实例、11,843 个 CX 实例、956 个 Move。检查器逐轨迹验证：每租户输入/输出 CX 对多重集一致；所有依赖在起始前完成；资源无超容量重叠；门的两离子位于同 Trap；Split/Merge/Move 的位置变化合法；每个 segment 至多一离子；Trap 占用不超过 10；全程离子守恒。无编译失败记录。正式试验使用 2×10、`comm_cap=0`，不存在默认 `comm_cap=2` 导致的容量扩张。

这里的“Physical Makespan”指由 MTS 编译输出及事件合法化器使用历史 MTS 时长计算的模型 makespan，**不是实际设备计时**。事件模型只包含 CX、MTS 生成的 Split/Move/Merge 和 Split 内嵌 GateSwap；QASM 由 Table 3 的 CX 图构造，不含 1Q、测量、Reset、冷却和校准噪声。映射只包含任务离子，没有显式建模未分配的 spectator ions。本轮没有跨 Trap 条件下可信可对齐的保真度估计；没有把 Shuttle 数或事件时间代理为 Fidelity。拓扑和容量只测试论文主设置 2×10，未做其它 Trap 容量敏感性分析。

## 判断与下一步

1. **原始支持域内有稳定可优化空间，但证据支持的是 Trap-local 负载均衡，不是允许电路跨 Trap。** B 在 19 个样本中 16 胜、3 平，物理模型 makespan 配对降低 24.48%，且没有增加运输事件。
2. **原生单 Trap 电路跨 Trap 不值得默认启用。** 9 个单电路和 19 个队列的结果都显示跨 Trap 候选被本地映射支配；D/E 的 cut 或全局装箱目标没有反映运输路线代价。
3. **宽电路扩展域存在条件性优化信号。** 一个基于真实 MTS 输出的候选筛选在 4 个 α 合法扩展样本上 4/4 胜；收益可归因于具体的运输操作减少，但 F 是编译器成本选择/小规模上界，而不是廉价运行时策略。

据此建议 **CONDITIONAL GO**：仅继续实现“保持原映射作回退、限制跨 Trap qubit 数、按 MTS 路由成本接受候选”的窄范围研究，并先把结果扩到多种子、更大队列和不同负载密度。若下一轮要求验证“空间利用增加抵消运输成本”，必须让映射搜索实际改变矩形放置/可并行批次，配对保持相同 α 与完整逻辑时间约束；同时加入 spectator-ion 位置、目标硬件校准时延，以及可验证的 Gate 与 Shuttle/Junction 并发规则。现在没有足够证据宣称这种空间—运输权衡已经在原始 CircPack 工作负载上带来真实设备收益。

## 复现入口和结果文件

运行 `bash experiments/shuttle_aware_packing_pilot/reproduce.sh`。使用 `.venv-repro` 中的 Python 3.10.12、NetworkX 2.5、NumPy 1.25、SciPy 1.11，仅使用 CPU。核心产物为：`results/raw_results.csv`、`results/single_circuit_placements.csv`、`results/wide_partition_seed_sweep.csv`、`results/paired_comparisons.csv`、`results/independent_acceptance.json`；输入映射、合并 QASM、MTS 日志、事件和执行轨迹在 `results/traces/` 与 `results/single_circuit_traces_v2/`。

运行记录提交版本为 CircPack `5c3f3fa40b71bd30db800440959dd6d4b118956e`、QCCDSim `1723586765be896c51fdafc3332dc735e7fb7711`；外部 MTS checkout 无 Git 元数据，报告和 `results/metadata.json` 记录其关键源码 SHA-256。完整参数和种子保存在 `results/metadata.json`、`results/single_circuit_metadata.json`、`results/workloads.json`。
