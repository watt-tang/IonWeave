# CircPack 原论文与本地实现差异溯源

## 结论

Table IV 的差异不能归结为一个原因。控制实验确认了四项彼此独立的影响：Table III 的“Depth”对不同 benchmark 使用了可观测到的不同数值口径；ServicePack v2 曾把一个重排后的 Skyline 包装器当成本地 CircPack；论文未公开随机队列明细，无法重建表中对应工作负载；Algorithm 2 与约束公式在 cutoff 语义及若干伪代码行上不一致。

最重要的定量结果是：在 120 个固定配对队列上，仅将 Table III 深度替换成本地 pytket 的并行 DAG 深度，实际本地 CircPack worker 的 N=200 平均 makespan 就从 **1067.0 降至 931.3 层**，cutoff 仍为 **13.57**；说明编译深度口径影响 makespan，却解释不了 cutoff。更直接地，Table III 中 10 个深度值等于编译后非测量指令总数，另 4 个等于原始 QASM DAG 深度加终态读出层。这是公开数据中的强烈口径不一致证据。

Cutoff 的 8 与 13.57 差异无法在作者未公开的队列上最终归因。在均匀有放回抽取 Table III 八个小电路的模型下，N=200 若只有 8 次整电路越线 cutoff，则总 CX 必须不超过 1761；精确整数卷积给出的概率上界为 **7.16×10⁻¹³**。本地 30 个 N=200 队列总 CX 为 2242–2746，cutoff 为 12–15。论文没有公布随机种子、抽样权重或队列明细，因此“普通随机种子波动”不符合该均匀模型，但仍不能排除论文使用了不同队列或不同 cutoff 计数。

修正比较基线后，ServicePack F 在原有 360 个队列上的 CX 服务模型收益仍为 **10.04%**（302 胜、58 平、0 负），与真实本地 `_circpack_worker` 配对的结果相同；在论文小电路池的 120 个固定重建队列上平均收益为 **7.90%**（119 胜、1 平、0 负）。一条 N=200 代表性队列经 MTS 编译重放后，实际模型 makespan 从 **130.5 ms 降至 116.1 ms（11.03%）**，两边 CX 操作完整且 shuttle 均为零。该结论限于本地的 Trap-local CX 事件模型，不代表作者原始输入或真实设备端到端性能。

| 差异 | 控制实验观测 | 归因与证据等级 |
|---|---|---|
| Table III 编译深度 | 10 项的论文深度等于 `TK1+CX` 指令数；4 项等于源 QASM 深度加一层终态读出 | **已确认口径不统一**；造成差异的作者代码路径未知 |
| 本地 Skyline 基线 | ServicePack 包装器在 240 个深度/规模配对中的 205 个改变了 root `_circpack_worker` 的逻辑 makespan | **已确认本地比较基线实现偏差**；已在本目录改用 root worker 重算 |
| α=170 cutoff | 同一 Table III 小电路池的 30 种子 N=200 均为 12–15 次；论文报 8 | **全局整电路越线语义下，均匀抽样不支持论文数值**；实际抽样和作者计数器未知 |
| N=200 makespan | root worker Table III 输入均值 1067.0；本地 DAG 深度均值 931.3；论文报告值 852 | 深度口径解释大部分差额；剩余差额受未公开队列/实现影响，不能唯一分解 |
| N=200 utilization | root worker 78.45%；改用本地 DAG 深度为 78.02%；论文 89.35% | **不能由深度修复解释**；队列、统计实现或实现细节未公开 |
| Shuttle | root worker 代表队列 2318 个 CX，经 MTS 重放为 0 个 Split/Move/Merge；论文表中为 2 | Trap-local 算法设计支持零跨 Trap 运输，但 MTS 的“Shuttles”计数范围和原始映射未知；**未能定因** |

## 1. 论文版本、源码与复现边界

最新可读的完整论文正文是 [arXiv v2](https://arxiv.org/html/2512.20554v2)，页面记录其于 2025-12-24 修订；论文已发表于 IEEE Transactions on Quantum Engineering 第 7 卷，文章序号 2500215（[IEEE Xplore/DOI](https://doi.org/10.1109/TQE.2025.3632540)）。本文按 arXiv v2 的章节、公式和表格审计；IEEE 页面提供发表元数据，未能取得可独立逐页比对的另一份全文。论文正文给出的 CircPack 环境为 Python 3.12.9、pytket 1.33.1（§V-C.1）；它没有列出 native gate set、完整 pytket pass 序列、随机队列种子或 Table IV 队列明细。

本地仓库没有作者 CircPack 源码快照。可运行的基线是本仓库的解释性复现 [circpack/schedulers.py](../../circpack/schedulers.py)，不是作者程序；`/root/projects/external/PartIIProject` 是另一套 QCCD 工具，不是 CircPack。此次不修改该基线或外部仓库，所有修正和新比较代码放在本目录。公开检索未定位到作者发布的 CircPack 源码，因此论文伪代码缺陷不能直接归因于作者实现。

输入 provenance 见 [SOURCES.md](../../data/benchmarks/SOURCES.md) 和 [SHA256SUMS](../../data/benchmarks/SHA256SUMS)。QASMBench 中型电路的来源 commit 已记录；部分小电路从公开镜像下载，原论文没有给 benchmark commit 或源文件哈希。因此本地 SHA 能固定本次输入，却无法证明作者使用的是完全相同的文件版本。三个 RevLib 镜像文件声明 16 条线，但实际只使用 3 或 5 条；本地通过删除空 wire 后得到 Table III 的活动宽度。

## 2. Table III 深度差异：操作总数与并行层深混用

论文 §III-A 把矩形时间轴定义为 circuit depth/layers；§V-B Table III 给出 14 个 Width、Depth、2Q Gate Count。论文 §V-C.1 只公开 pytket 1.33.1 版本。为查明深度数值，本次用源文件 SHA 固定的 14 个 QASM，在 pytket 1.33.1 中复跑本地可重现管线：`DecomposeBoxes → DecomposeMultiQubitsCX → AutoRebase(TK1,CX,Measure,Reset,Barrier)`；无终态测量的电路先补 terminal readout。该管线是 MTS 兼容的可验证替代，不声称是作者 pass。

| Benchmark | 论文 Depth | 本地编译 DAG Depth | 编译后非测量指令数 TK1+CX | 观察到的匹配 |
|---|---:|---:|---:|---|
| grover_n2 | 16 | 12 | 16 | 指令数 |
| fredkin_n3 | 19 | 12 | 19 | 指令数 |
| toffoli_n3 | 18 | 13 | 18 | 指令数 |
| 3_17_13 | 23 | 23 | 36 | 原始 DAG 深度 22 + terminal measurement layer |
| adder_n4 | 23 | 12 | 23 | 指令数 |
| 4mod5-v1_22 | 13 | 13 | 21 | 原始 DAG 深度 12 + terminal measurement layer |
| 4gt13_92 | 39 | 39 | 66 | 原始 DAG 深度 38 + terminal measurement layer |
| mod5mils_65 | 22 | 22 | 35 | 原始 DAG 深度 21 + terminal measurement layer |
| adder_n10 | 142 | 100 | 142 | 指令数 |
| multiply_n13 | 98 | 43 | 98 | 指令数 |
| bv_n14 | 41 | 17 | 41 | 指令数 |
| multiplier_n15 | 574 | 256 | 574 | 指令数 |
| qec9xz_n17 | 53 | 16 | 53 | 指令数 |
| bigadder_n18 | 284 | 153 | 284 | 指令数 |

Width 与 2Q Gate Count 在 14 项上全部匹配 Table III；Depth 则呈现上述两种不同精确匹配。这不是随机种子或 Skyline 的结果。最可能的解释是 Table III 的数据处理混用了 compiled instruction count 与 circuit DAG depth；由于作者代码和 pass 未公开，不能断定具体是哪一段代码导致。论文将这些值统一称为 depth/layers，因此至少存在指标定义与可复现统计之间的不一致。

控制实验使用完全相同的 120 个队列（种子 90001–90030，N=20/100/150/200），只替换每电路的深度，其余宽度、CX 数、顺序、α、设备和调度器不变。下表的 Makespan 是逻辑层数，论文 Table IV 对每种规模只给一个报告值、未说明是否重复采样或取均值；本地列是 30 种子均值，不能作同样本精确差值。

| N | Table IV 论文报告值 | root CircPack，Table III 深度均值±SD [范围] | root CircPack，本地 DAG 深度均值±SD [范围] | depth 替换平均变化 | root cutoff 均值 | root 利用率（Table III 深度） |
|---:|---:|---:|---:|---:|---:|---:|
| 20 | 97 | 109.5±15.6 [76,142] | 95.1±15.2 [57,125] | −13.2% | 0.97 | 77.63% |
| 100 | 405 | 541.6±34.8 [467,635] | 472.8±36.5 [401,574] | −12.7% | 6.67 | 77.95% |
| 150 | 575 | 807.9±43.3 [732,891] | 708.5±37.5 [651,788] | −12.3% | 10.03 | 78.82% |
| 200 | 852 | 1067.0±50.2 [980,1193] | 931.3±56.5 [830,1064] | −12.7% | 13.57 | 78.45% |

N=200 上，将深度替换成本地 DAG 深度减少 135.8 层；它解释本地 Table-III-profile 均值与论文报告值差距的一部分，但不是完整解释。Table IV 的 852 落在本地 DAG-depth 30 种子范围内、但不在 Table-III-depth 30 种子范围内；这是支持“深度口径和队列抽样都重要”的观测，不是证明论文实际用过 DAG-depth 的证据。N=150 的 575 低于两组本地 30 种子范围，说明至少还存在队列/实现差异。

## 3. Algorithm 2、批次和本地基线

论文 §IV-B 说明先按 qubit width 降序排序，然后对每个 trap 做 `minimax` 放置，α 达到后重置 Skyline。root 代码 [`_circpack_worker`](../../circpack/schedulers.py#L23) 逐项对应：候选按 `(start_layer, trap_id, qlocal)` 排序，所以最早层优先，平局时选较小 Trap 和 qubit 起点；每个电路完整位于一个 10-qubit Trap。批次深度相加，见 [cutoff 与累计](../../circpack/schedulers.py#L43)。Algorithm 1 的面积 LPT 分配只用于多 worker 场景；Table IV 是单 worker packing，因此 Algorithm 1 不会造成 Table IV 的差异（论文 §IV-A、§V-C.1）。

Algorithm 2 的公开伪代码存在可直接复核的问题：

1. 第 11 行把最小候选层初始化为 0；第 15 行用非负 `min_cur < min_i` 更新。空 Skyline 的候选层是 0，所以字面执行不会选中任何 Trap。手算单个宽 2 电路即可复现。
2. 第 19 行把 `min_i`（时间坐标）用于 `G[Tr_i][min_i:...]` 的 qubit 切片；应使用第 18 行的 `qs_i`。这混用了时间轴与 qubit 轴。
3. 第 26 行清空 G 后，第 27 行才取 `T_w=max(G)`，字面流程会丢弃刚结束批次的深度；还需要累计此前批次深度。
4. 第 28 行分母写作当前 `q_i`，与式 (4) 的设备 qubit 容量 `Q_total` 不一致。

本地 root 复现按正文意图使用最小非负候选、qubit 起点索引、逐批累计 makespan、按设备总 qubit-time 计算利用率。最小手算反例和伪代码歧义记录在 [algorithm2_pseudocode_cases.json](results/algorithm2_pseudocode_cases.json)。这证明公开伪代码至少有表达错误，不证明未公开作者程序照字面实现。

此次还定位到 ServicePack v2 过去用于“Original CircPack”的包装器偏差：[ServicePack original_circpack](../servicepack_v2/scheduler.py#L118) 先按 width 计算 Trap 选择，再由 `_pack` 按 `(-width,-depth,circuit_id)` 对批内电路重新放置；真正本地基线 [root `_circpack_worker`](../../circpack/schedulers.py#L23) 仅按 width 稳定排序并直接保留其放置。两个实现对 Table III 深度队列的 240 个规模/深度配置中有 **205 个逻辑 makespan 不同**。N=200、Table III 深度时，wrapper 为 1030.8 层，root 实现为 1067.0 层；过去将 1030.8 标作本地 CircPack 不够准确。

新比较不改写历史结果，而是由 [alignment_experiments.py](alignment_experiments.py) 直接调用真实本地 worker，并用 [ServicePack v2 的独立 CX DAG replay](../servicepack_v2/scheduler.py#L750) 检查 root 输出。随后对 360 个 holdout 队列重新运行 root worker，逐项与原始 F 结果配对；360 个 root 计划和其 F 对照均通过排程重放检查。

## 4. Cutoff：门数总量、边界语义与论文表格

论文 §III-G.3 公式 (7) 写的是每个 worker/packed circuit 的 2Q Gate 总数 `≤ α`；但 §IV-B Algorithm 2 第 21–26 行先把当前整电路的 `C_i` 加入 `CNOT`，再在 `CNOT ≥ α` 时记 cutoff 并重置。后者允许不可拆电路越过阈值。root 实现采用“整电路放入后检查”，且只在仍有后续电路时关闭当前批次；[计数位置](../../circpack/schedulers.py#L48)。因此非末批总门数满足 `170 ≤ gates ≤ 199`（Table III 小电路最大单电路 30 CX），末批可少于 170。这个过界行为应作为原伪代码语义，strict-cap 是另一种策略。

| N | Table IV 报告 cutoff | 本地均匀抽样平均总 CX（范围） | root worker cutoff 均值（范围） | cutoff≤论文值所需总 CX 上限 | 均匀有放回的精确概率上界 |
|---:|---:|---:|---:|---:|---:|
| 20 | 0 | 249.9 (160–327) | 0.97 (0–2) | 169 | 0.7687% |
| 100 | 4 | 1255.8 (1110–1478) | 6.67 (6–8) | 965 | 8.81×10⁻⁵ |
| 150 | 5 | 1888.5 (1732–2090) | 10.03 (9–12) | 1164 | 1.97×10⁻¹⁶ |
| 200 | 8 | 2477.8 (2242–2746) | 13.57 (12–15) | 1761 | 7.16×10⁻¹³ |

概率按 8 个 small benchmark 的 Table III CX 列 `[2,8,6,17,10,11,30,16]` 独立均匀有放回抽样，以整数卷积精确计算；上限由“每个已关闭批次至少 170 CX、最大 199 CX，末批至多 169 CX”推出。它是“cutoff 不多于论文值”的必要门数总量上界。论文 §V-C.3 只称随机抽取小电路，没有给抽样权重、是否有放回或种子。故结论是：**在该明确抽样模型和公开全局门数规则下，13.57 是可重复结果，8 次几乎不可能；论文实际队列/计数口径仍未知。** 编译深度替换不改变 CX 数，所以不能解释此 cutoff 差异。

为检查另一种可能口径，另算了“某个 Trap 的本地 2Q 累计先达 170 就关整批”的反事实：N=20/100/150/200 平均 cutoff 为 **0.03/3.10/5.17/6.87**，比全局计数更接近论文规模趋势。但它违反公式 (7) 的跨电路全局和，Algorithm 2 也只有一个 `CNOT` 计数器；没有证据表明作者使用了这种规则，因此不能用它修复主结果。结果保存在 [per_trap_cutoff_hypothesis.csv](results/per_trap_cutoff_hypothesis.csv)。

Table IV 的 Serial 行把 N 个单电路串行任务报告成 N 次 Cutoff（20、100、150、200），而 α 在单 Worker 算法中是门数越线阈值。这说明“Cutoffs”的表格计数定义还包含了不透明的 baseline 约定；论文未解释 Serial 为何按任务数记 cutoff。root 实现严格将 cutoff 计为非末批边界，等于 `batch_count−1`，不能由这个 Serial 数值反推统一计数程序。

## 5. Skyline 结果与公平的 ServicePack 比较

本地复现把 Table III 八个 small circuits 用固定公式 `seed*1009+N*31+0x51A11` 均匀有放回生成 120 个配对队列（30 种子 × N=20/100/150/200）；论文未给对应 seed，故不是原始队列复刻。详细电路清单、调度输出和 per-case 数值在 [queue_inputs.csv](results/queue_inputs.csv)、[depth_control.csv](results/depth_control.csv) 与 [skyline_tie_sensitivity.csv](results/skyline_tie_sensitivity.csv)。论文的 width-first 排序没有说明同宽电路的二级顺序；本地稳定输入顺序与按深度/门数/name 打破平局的 N=200 结果均已保留，影响规模和指标小于深度口径/队列差异。

在同一 120 队列及 MTS CX 服务模型中，ServicePack F 相对 root CircPack 的平均 Gate makespan 改善为：N=20 **8.42%**（29 胜、1 平）、N=100 **7.71%**（30 胜）、N=150 **7.76%**（30 胜）、N=200 **7.73%**（30 胜）。合并平均 **7.90%**，119 胜、1 平、0 负。该主指标是两个 Trap 独占 Gate Zone、每个 CX=100 μs 下的事件模型时间；F 的逻辑深度有时更长，不应把物理 CX 服务收益包装成逻辑 makespan 改善。

对更大的已有 holdout 集合（N=20/50/100/200 × 三类 workload × 30 seeds，共 360 队列），F 对真实 root worker 的平均 Gate service 改善分别为 **10.21%/10.52%/9.80%/9.62%**；总体 **10.04%**，302 胜、58 平、0 负。旧 ServicePack 表里将 wrapper A 当 CircPack 的问题改变了逻辑层基线，但该集合中重算 root 的 Gate-service 比较仍给出相同配对胜负与平均收益。

Table IV 论文队列 seed `90001`, N=200 的 root worker 结果另实际调用 MTS 并独立重放：14 批、2318 个输入 CX，输出也完整包含 2318 个 Gate 事件；物理容量与依赖检查通过，每批 MTS makespan 合计 **130,500 μs**，Split/Move/Merge 均为 0。相同电路输入的 F 已有 MTS 轨迹，makespan **116,100 μs**，改善 **11.03%**。逐批原始证据在 [mts_root_baseline_batches.csv](results/mts_root_baseline_batches.csv) 和 [MTS trace 文件夹](results/mts_root_circpack/)；F 结果在 ServicePack v2 的 [paper_table_mts_validation.csv](../servicepack_v2/results/paper_table_mts_validation.csv)。

## 6. Shuttle、利用率和硬件约束

论文 §III-B.1 说把每个 circuit 放在单个 trap 中可避免 shuttle；§V-A 将 Shuttle 计数定义为依赖映射、由 MTS-QCCD compiler 得出；§V-C.3 报告线性两 Trap、每 Trap 10 ions 下 N=150 CircPack 有 1 shuttle，Table IV N=200 为 2。论文没有说明这是否只计跨 Trap 移动，还是将单 Trap 内 Split/Move/Merge 也计入。

本地 root A 与 F 都是完整电路 trap-local，代表性 MTS trace 只有 CX Gate 事件，没有 Split/Move/Merge，因此 shuttle 为零。根因能确认到**输入与 mapping 的本地事件结果**；无法确认论文的两个事件究竟来自其队列构成、QASM mapping、MTS 配置还是 shuttle 计数定义。论文公开流程及算法2无法从代码上生成唯一解释，也不应把 Shuttle 指标用门数或跨 trap 门数估算。

论文 §III-F 公式 (3)–(4) 给 `U_avg = Σ_i width_i·depth_i / (Q_total·T)`；root 复现使用 20 qubits、串行累加 batch makespan 的同一几何面积口径。N=200 的 wrapper 81.23% 与 root 的 78.45% 还显示本地二级排序本身影响利用率；改用本地 DAG 深度后 root 为 78.02%，没有接近论文 89.35%。因此利用率差异不能归因于 Depth 单因子，未知队列和可能不同的统计实现仍在。

Table IV 的 Makespan 和 Average Utilization 是 qubit-time grid 的层数/面积指标，不是微秒。论文假设等操作时长（§III-A），单 Worker 20-qubit 设备；α实验和 Figure 7 明确使用线性 2×10 Trap。本文的 MTS 实验使用 `comm_cap=0`，FM Trap-local CX=100 μs，只用于物理事件校验。该模型没有将 Gate Zone 外 1Q、测量、Reset、Cooling 纳入总时间，也不用于反推作者的 QCCDSim fidelity。

## 7. 可以复现到哪里

| 项目 | 结果 |
|---|---|
| Table III Width、2Q Gate Count | 14/14 一致；源文件哈希与 compiler 输出留档 |
| Table III Depth | 不能用一个公开且可验证的口径同时对齐；10 项精确匹配编译指令总数，4 项精确匹配 QASM 层深加读出层 |
| Algorithm 2 意图和本地 root 代码 | 可运行、可重放；同宽平局按本地稳定顺序，作者的二级规则未公开 |
| Table IV cutoff | 原始越线规则已复现；原始抽样/计数程序未公开，Table IV 不能逐项精确复现 |
| Table IV makespan/utilization | 用公布 Table III 参数、多种子同池队列可复现本地分布；论文队列和统计方式未披露，均值明显不同 |
| Table IV shuttles | 本地代表 trace 可真实 MTS 编译并重放且为 0；论文公开结果 1–3 个的确切事件来源未知 |
| Table IV Fidelity/H2 PST | 本次不重新运行；缺少作者电路队列和 H2 访问结果关联，不能从 Gate-only 轨迹代算 PST |
| ServicePack F 对齐比较 | 完成 360 个 root worker 配对重评分；Table III 小池 120 个配对与 N=200 root MTS 物理重放完成 |

运行入口为 [run_alignment.sh](run_alignment.sh)。主要结果文件：

- [Table III 指令数/深度指纹](results/compiled_depth_metric_fingerprint.csv)
- [同队列深度控制与 A/F 排程](results/depth_control.csv)
- [Cutoff 均匀抽样精确概率上界](results/cutoff_uniform_probability_bounds.csv)
- [ServicePack 360 队列对真实 root baseline 的重评分](results/servicepack_holdout_root_baseline.csv)
- [root baseline 代表队列 MTS 逐批日志](results/mts_root_baseline_batches.csv)

复现命令为 `bash experiments/circpack_paper_alignment/run_alignment.sh`；脚本使用 Python 3.10.12，编译审计环境为 pytket 1.33.1。实验代码和结果在本地仓库基线 commit `5c3f3fa40b71bd30db800440959dd6d4b118956e` 上追加；被审计的 root 调度器快照 SHA-256 为 `7306236dcc485ca6d393ef074a85c426127a134f5ba5e69cddb7a2524cef6170`。本次复核通过 shell 语法与 Python 编译检查，并核对了 720 条深度控制记录、360 条 ServicePack 配对记录、14 条 Table III 指纹记录和 14 批 MTS 轨迹摘要。

## 最终回答

1. **本地 CircPack 与论文差异：** Depth 不是统一的并行层深；Table IV 随机输入未公开；ServicePack wrapper 曾引入二级重排，不能代替 root 实现；论文 Algorithm 2 的最小值初始化、切片索引、重置后 makespan 与式 (7) 还有表达矛盾。
2. **已证实与未知：** 深度数值指纹、本地基线重排影响、同队列控深结果、全局 Cutoff 计数边界和 MTS 零 shuttle trace 已实测。作者随机序列、源文件版本/pass、Table IV 的 8 次 cutoff 与 2 次 shuttle 的真实生成路径仍未知。
3. **Makespan/Cutoff/Shuttle/Utilization 原因：** Makespan 主要受 Depth 口径与队列构成影响；Cutoff 只依赖门数顺序/边界而不依赖 Depth，故需不同门数样本或计数规则；Shuttle 来自未公开 mapping/compiler trace 或计数口径；Utilization 既受 Depth/placement 影响，也未能用深度修复解释其全部差距。
4. **准确可复现内容：** Table III 的宽度与 2Q 数、公开参数下的算法解释、同队列跨算法差异、MTS 代表性合法执行可复现。Table IV 未公开的工作负载与统计流程不能精确重建。
5. **修复影响：** 用真实 root worker 替换 ServicePack wrapper 后，N=200 Table III-profile makespan 由误标的 1030.8 改为 1067.0 层；Table III→本地 DAG Depth 配对可将其降到 931.3 层。Cutoff 不随此替换改变。F 相对 root 的 360 队列 CX-service 优势仍为 10.04%，小 Table III pool 为 7.90%。
6. **论文内部不一致：** Algorithm 2 与式 (7) 对 α 越线/严格上限的表述不同；伪代码存在可复现的零初始化、轴索引和重置后取 makespan 问题；Table III Depth 数值混有两种精确匹配口径；Serial 的 cutoff 列与 α 定义不一致。
7. **对 ServicePack 的判断：** 改用真实本地 CircPack worker 后，已观察的 CX-service 改善没有消失。它仍然是本地 MTS CX-only 模型下的可重复优势；没有原始队列、作者源码及包含复位/冷却/非 CX 操作的端到端物理数据前，不把它表述为精确论文复现或设备实测性能。
