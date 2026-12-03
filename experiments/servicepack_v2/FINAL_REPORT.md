# ServicePack v2：面向双 Trap 门服务负载的联合装箱

**结论：CONDITIONAL GO。** 在同一电路队列、2×10 Trap、`comm_cap=0`、α=170 和 MTS 每个 Trap-local CX 100 μs 的模型下，ServicePack F 在 360 个独立队列上平均比本地 CircPack 少用时 **10.04%**，302 胜、58 平、0 负。它把平均 Trap 服务不均衡从约 14–18% 降到 2–4%，Gate Zone 利用率提高到 97–99%。优势在均匀和异质队列中稳定，在同质队列上主要是不退化。

这说明原始 Skyline 的 qubit-width × depth 几何目标会忽略 Trap Gate Zone 的服务负载，联合选择租户、批次和 Trap 有实际收益。现有结果仍是 CX-only 模拟器事件模型：没有复位、冷却、1Q、测量和经校准的噪声；本地 CircPack 也未能逐项重现论文 Table IV。因此它足以支持继续做 QCCD 多租户调度研究，尚不能作为真实设备端到端提速或最终论文主张。

## 1. 方法与实现

原始 CircPack 把电路按宽度优先放入二维 Skyline，按几何可用层和 Trap 位置作局部决策；非末批在一个不可拆分的电路使累计 2Q 门数达到或越过 α 后关闭。ServicePack F 保留相同的 Trap-local 容量和整电路 cutoff 语义，改为在有界窗口里联合选租户与 Trap：按 `max(T_trap0,T_trap1)` 估算 Gate Zone 服务时间，结合 α 剩余量、几何可行性和后续队列成本选择批次；剩余租户不超过 8 个时转入精确联合求解；最后最多接受一次相邻批次 relocation/swap。

关键实现分别位于 [scheduler.py](scheduler.py#L118) 的本地 CircPack 基线、[batch_cost_p2](scheduler.py#L337)、[batch_local_search](scheduler.py#L532)、[exact_joint](scheduler.py#L577) 和独立约束重放 [validate_schedule](scheduler.py#L750)。F 不以减少 batch 数为主要来源：N=200 时平均批次数从 20.77 增至 20.99，而 Trap 服务不均衡从 15.45% 降到 3.74%。改善来自每批把 2Q 工作更均匀地分给两处独占 Gate Zone。

所有主实验电路来自论文定义的 8 个 small benchmark 池，宽度均不超过 5；每个电路完整位于一个 Trap，没有人为添加 Shuttle。实验门时长取本地 MTS FM 模型在该配置下的 100 μs。F 的评分不是完整硬件模型：它依据每个电路的 native CX 服务量作决策，MTS 编译只用于代表性批次的物理事件验收。

## 2. 与本地 CircPack 的配对结果

主验证集使用种子 70001–70030、N=20/50/100/200、uniform/homogeneous/heterogeneous 三类负载，每个 N 有 90 个同输入配对队列。成本是独立 CX DAG 重放得到的两 Trap Gate service Makespan；单位 μs。括号内为 F 相对本地 CircPack 的配对改善 95% CI。F 对本地 CircPack 的总体胜/平/负为 **302/58/0**；对 Gate-count LPT 为 **231/128/1**。

| N | CircPack (μs) | ServicePack F (μs) | F vs. CircPack | F vs. LPT | F 调度 CPU | F Gate Zone 利用率 | F Trap 负载不均衡 |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 20 | 22,420 | 20,229 | 10.21% [8.58, 11.84] | 3.61% | 13.8 ms | 97.35% | 3.64% |
| 50 | 47,373 | 41,892 | 10.52% [9.14, 11.90] | 4.31% | 49.8 ms | 98.55% | 2.06% |
| 100 | 86,417 | 76,656 | 9.80% [8.45, 11.15] | 4.35% | 138.5 ms | 98.38% | 2.99% |
| 200 | 224,083 | 205,033 | 9.62% [8.30, 10.94] | 4.41% | 341.3 ms | 97.02% | 3.74% |

改善不是各类负载一致。相对 CircPack，uniform 队列平均改善约 14.6–15.9%，heterogeneous 约 8.7–9.1%，homogeneous 约 4.3–7.8%；相对 LPT，homogeneous 基本持平。整个 360 队列集合中，LPT 本身比 CircPack 平均快 6.05%，说明简单负载均衡已取得一部分收益；F 再比 LPT 快 4.17%，比上一版 P2 平均再快 0.73%（203 胜、157 平、0 负）。因此论文贡献应聚焦于 α 约束下的 Trap Gate Service 联合分配及其稳健的小队列处理，而不是把 LPT 改名为新算法。

F 的 Gate Zone 利用率约 97–99%，CircPack 约 87–89%；代价是主要 paper-pool 队列中的逻辑层 makespan 平均增加约 4–5%，qubit-time 利用率降低约 3–4 个百分点。优化目标是物理 Gate service，而非同时最小化几何深度。

![ServicePack F 相对本地 CircPack 与 LPT 的配对改善](results/figures/circpack_speedup_by_scale.png)

## 3. 论文 benchmark 对齐程度

### 3.1 原生门编译

14 个 benchmark 已用隔离 Python 3.10 / pytket 1.33.1 重新编译到 MTS/QCCDSim 可接受的 `TK1,CX,Measure,Reset,Barrier` 集合。宽度和 2Q 门数均与论文表格一致；10 个编译深度不同，合计深度从论文列值减少 634 层。论文没有公开 native gate set 和 pytket pass，因此这里采用可复现的 `DecomposeBoxes`、`DecomposeMultiQubitsCX`、`AutoRebase` 管线；它是有依据的兼容替代，不是作者 pass 的逐项复现。逐电路原始数据在仓库已有的 `results/native_compilation/compiled_metrics.csv`。

| Benchmark | Width 论文/本地 | Depth 论文/本地 | 2Q gates 论文/本地 |
|---|---:|---:|---:|
| grover_n2 | 2/2 | 16/12 | 2/2 |
| fredkin_n3 | 3/3 | 19/12 | 8/8 |
| toffoli_n3 | 3/3 | 18/13 | 6/6 |
| 3_17_13 | 3/3 | 23/23 | 17/17 |
| adder_n4 | 4/4 | 23/12 | 10/10 |
| 4mod5-v1_22 | 5/5 | 13/13 | 11/11 |
| 4gt13_92 | 5/5 | 39/39 | 30/30 |
| mod5mils_65 | 5/5 | 22/22 | 16/16 |
| adder_n10 | 10/10 | 142/100 | 65/65 |
| multiply_n13 | 13/13 | 98/43 | 40/40 |
| bv_n14 | 14/14 | 41/17 | 13/13 |
| multiplier_n15 | 15/15 | 574/256 | 246/246 |
| qec9xz_n17 | 17/17 | 53/16 | 32/32 |
| bigadder_n18 | 18/18 | 284/153 | 130/130 |

### 3.2 论文队列规模

另从论文指定的 8 个 small benchmark 以固定种子、有放回均匀采样，生成 N=20/100/150/200 的 30 组配对队列，共 120 个队列；论文没有公开其随机队列种子，所以这些输入是可重现的配对重建，不冒充原始抽样。下表将论文公开的单组统计与本地 30 种子均值并列。论文 `Makespan` 为逻辑层；本地 Gate service 为 MTS-CX 模型的 μs，两种单位不可相减或视为同一结果。

| N | 论文 Makespan / Cutoffs / Shuttle / Util. | 本地 CircPack 逻辑层 / Cutoffs / Util. | 本地 F 逻辑层 / Cutoffs / Util. | 本地 A→F Gate service (μs) |
|---:|---:|---:|---:|---:|
| 20 | 97 / 0 / 0 / 87.99% | 107.3 / 0.97 / 79.21% | 111.9 / 0.97 / 75.68% | 13,673 → 12,523 (−8.42%) |
| 100 | 405 / 4 / 1 / 88.75% | 521.8 / 6.67 / 80.89% | 541.3 / 6.67 / 77.95% | 68,270 → 62,950 (−7.71%) |
| 150 | 575 / 5 / 3 / 88.85% | 779.2 / 10.03 / 81.78% | 808.9 / 10.00 / 78.73% | 102,607 → 94,607 (−7.76%) |
| 200 | 852 / 8 / 2 / 89.35% | 1,030.8 / 13.57 / 81.23% | 1,070.0 / 13.47 / 78.22% | 134,607 → 124,170 (−7.73%) |

本地 A 的层数、cutoff 和利用率没有精确匹配论文公开数值。这不能归结为单一原因：原始队列样本和作者实现都不可用，且编译 pass 与深度列存在差异。所有 ServicePack 收益因此只报告在同一个本地 A 与同一个本地队列上的配对结果。论文原结果见 [arXiv v2](https://arxiv.org/abs/2512.20554v2) 与 [IEEE TQE DOI](https://doi.org/10.1109/TQE.2025.3632540)。

![论文 small benchmark 池上的本地配对重建队列](results/figures/paper_benchmark_pool_gain.png)

## 4. α、批次开销、容量与精确参考

原始 cutoff 语义与 strict cap 分开实现和统计。原始语义允许最后一个整电路使非末批累计 CX 数越过 α，不拆电路；strict cap 则要求每批总数不超过 α。本实验 small pool 中单电路 CX 数不超过 α=80，因此 strict 组均可行。

| 语义 | α=80 | α=170 | α=250 |
|---|---:|---:|---:|
| 原始整电路越线：F 相对 CircPack 平均改善 | 9.79% | 10.04% | 5.26% |
| Strict cap：F 相对 CircPack 平均改善 | 14.81% | 8.67% | 9.63% |

每个值来自 360 个配对队列。原始语义下 α=170 有 302 胜、58 平、0 负；strict cap 的 α=80 方差更大，有 35 个退化案例，且 F 平均多 8.06 个批次，不能与论文原始 cutoff 结果混用。

批次切换开销是敏感性情景，不是校准硬件参数。30 种子 × uniform/heterogeneous × N=20/100/200 共 180 个队列，在每个开销值下配对比较：

| 每批假设开销 | N=20 F vs A | N=100 F vs A | N=200 F vs A |
|---:|---:|---:|---:|
| 0 μs | 12.45% | 12.04% | 12.28% |
| 1,000 μs | 11.41% | 10.97% | 11.16% |
| 5,000 μs | 8.76% | 8.07% | 8.22% |
| 10,000 μs | 7.09% | 6.08% | 6.17% |

F 在该敏感性集合的每个 N/开销组合上均为 60/60 胜 CircPack。结果说明即使为每批加上较大惩罚，service balancing 的收益仍覆盖该情景中的开销；它不代表设备实际 reset/cooling 时间。

![不同批次开销情景下的配对收益](results/figures/batch_overhead_vs_circpack.png)

2×8 合法容量实验使用 30 种子、四种 N 和三类 profile，共 360 队列。F 相对本地 CircPack 的平均收益分别为 N=20/50/100/200 的 **6.28/6.13/5.75/5.34%**，每个 N 90 个配对样本。当前打包器与事件检查器固定为双 Trap，因此未声称其他 Trap 数量的结果。

N=8 联合 Exact Oracle 同时枚举 batch partition 与两个 Trap 的门服务分配，目标为 `Σ_batch(max(T_trap0,T_trap1)+H)`。在 α=170、H=0 的 90 个原始语义实例中，CircPack 平均距最优 12.48%，LPT 1.57%，P2 0.67%，F 为 0%；strict cap 下 CircPack 11.73%、LPT 2.31%、P2 1.76%、F 0%。F 对剩余不超过 8 个租户会调用精确求解，因此零差距是该分支按设计产生，不能外推为大队列启发式的最优性。独立审计用另一套显式 2-bin 分配枚举和集合划分 DP，对两种 cutoff 语义下 180 个实例重算，全部与 Oracle 成本一致；数据写入 `joint_exact_independent_audit.csv`。

![N=8 联合精确最优差距](results/figures/joint_exact_gap.png)

## 5. MTS 事件验收与模型边界

论文 small pool 的四个 N、种子 90001 上，对 CircPack 与 F 代表队列实际生成合并 QASM，调用未修改的 MTS 编译器并重放：8 条方法记录全部通过 Trap 容量、CX 数完整性和事件依赖检查，Gate/Split/Move/Merge trace 中 Gate 数等于原始 CX 数，资源与时间依赖重放合法，观测到的 Split/Move/Merge 均为 0。A→F 的 MTS 模型 makespan 分别为：N=20 `15.7→13.1 ms`，N=100 `61.9→55.7 ms`，N=150 `95.6→88.2 ms`，N=200 `130.5→116.1 ms`。这是一组有真实 MTS 编译输出的代表性样本，不是对 120 个队列全部逐批编译。

主验证集还实际 MTS 编译并验收了 27 条代表策略记录；2×8 另外验证了 A/F 等 6 种策略。最终独立检查器读取了 **369 个 MTS 物理事件 trace**，复核容量、离子占用、CX 完整性、事件依赖、Trap/Gate Zone 互斥和总 makespan。完整调度重放检查通过 4,287 个主/历史排程、8,640 个 α 排程、1,620 条 Exact 轨迹、1,440 个 2×8 排程和 120 个 paper-pool 队列。

MTS 当前轨迹覆盖 Gate、Split、Move、Merge；本轮合法 placement 没有产生运输事件。它没有可信的 batch reset/cooling、1Q、measurement 持续时间；本地 QCCDSim fidelity analyzer 的缺省噪声率不是设备校准值，故没有输出 Fidelity。100 μs CX makespan 是模拟器参数下的 event-model 时间，不是量子设备实测运行时间。严格说，本轮证明的是**Trap-local CX 服务模型下的调度收益**，并未验证运输密集或复位成本主导场景。

## 6. 复杂度、相关工作与研究判断

F 平均调度 CPU 时间从 N=20 的 13.8 ms 增至 N=200 的 341.3 ms；相较于 LPT 的亚毫秒时间较高，但对批次离线构造仍属可用范围。完整 portfolio H 的平均收益仅略高于 F，却需要约 2.8 倍 CPU；有限窗口加一次相邻批次调整是更有性价比的机制。相对 P2 的额外收益约 0.73%，所以论文应同时展示其主要来源（相对 CircPack 的服务负载均衡）和有限的增量收益，避免夸大局部搜索贡献。

最近邻工作已经覆盖了量子多程序分区与共同执行：QuMC 用兼容区域和串扰信息执行 multi-programming；HyperQ 以硬件特定 qVM 进行时空复用；QOS 联合兼容性、保真度和 QPU 等待调度；Bhoumik 等人对多电路硬件布局与分批调度给出 ILP/贪心方案。ServicePack 与这些系统的区别是把**每批整电路的 2Q 服务需求映射到多个 Trap-local Gate Zone，并在 α 窗口内联合选择租户和 Trap**；现有对照中的最有价值贡献是实测到逻辑几何与 Gate service 排序不同。文献检索未发现完全相同的 α-bounded QCCD 服务负载联合决策，但这只是初步差异判断，不等同于已证明“首创”。

- QuMC, Niu & Todri-Sanial, *Quantum* 7, 925 (2023), [DOI](https://doi.org/10.22331/q-2023-02-16-925)。
- HyperQ, Tao et al., “Quantum Virtual Machines,” OSDI 2025, [论文](https://www.usenix.org/conference/osdi25/presentation/tao)。
- QOS, Giortamis et al., “QOS: Quantum Operating System,” OSDI 2025, [论文](https://www.usenix.org/conference/osdi25/presentation/giortamis)。
- Bhoumik et al., “Resource-aware scheduling of multiple quantum circuits on a hardware device,” 2024, [arXiv:2407.08930](https://arxiv.org/abs/2407.08930)。

**最终建议：CONDITIONAL GO，保留 F 作为 ServicePack 原型继续研究。** 当前结果有稳定、可重复且机制可解释的模拟器服务时间收益；下一阶段的发表门槛是拿到可校准的批次复位/冷却与非 CX 门时延，并在可追溯的作者输入或新公开队列上运行完整 MTS/QCCDSim 物理重放。若加入可信批次成本后 F 的优势不再成立，应停止把该机制作为系统贡献；目前的零成本至 10 ms 敏感性扫描仍为正，但不能代替硬件校准。

## 复现实验

CPU Python 3.10 环境：`.venv-repro/`；Table III native compilation 使用 `.venv-tket/` 的 pytket 1.33.1。2×10 参数为 `comm_cap=0, α=170, local CX=100 μs`；随机队列种子、配置、完整命令与源码版本见 `results/metadata.json`、`remaining_metadata.json`、`paper_queue_metadata.json`。一键入口为 [reproduce.sh](reproduce.sh)，执行记录及最终独立验收结果保存在 `results/`。验收摘要为：4,287 个主排程、8,640 个 cutoff 排程、1,620 条 Oracle 轨迹和 369 个 MTS 事件 trace 全部合法；单元测试 9/9 通过。
