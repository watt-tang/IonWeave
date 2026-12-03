# ServicePack 硬件模型核查与统一执行模型对比

## 结论

**结论：PIVOT。** ServicePack 的约 9.5% 收益可以在 MTS 的 `SerialTrapOps=1` 约束下对全部 480 个冻结队列复现；但该结果依赖“同一 Trap 的操作互斥”这一执行模型。允许独立 CX 并行后，收益缩小，且在更高并行度敏感性模型中 Fast-F 反而弱于 CircPack 和 Gate-LPT。因此应把当前收益限定为适用于 Trap-wide 单操作资源约束的 QCCD 配置，不能推广为所有 QCCD 处理区架构的结论。

在串行模型的约 9.50% 总改善中，固定 CircPack 批次、仅优化 Trap 分配就获得 6.73 个百分点（按逐队列相对改善均值计），约占总绝对节省时间的 64%。联合批次选择在此基础上再节省 2.86 ms/队列、平均改善 2.59%；跨批次 refinement 只增加 0.14 ms/队列、改善 0.35%。在每 Trap 两个并行门的未校准敏感性模型下，Fast-F 对 CircPack 仍有 4.10% 平均收益，但相对 Gate-LPT 的 0.27% 差异不显著；并发度为四或 MTS 无 Trap 锁模式时，Fast-F 总体退化。

本轮没有确认目标真实设备的 Gate Zone 数量、激光控制并发、串扰和门区隔离方式。故并行度扫描是模型敏感性分析，不能当作硬件测量。论文主结论应从“通用 QCCD 上提升 9.5%”收窄为：“在 MTS 所定义的 Trap 操作互斥模型下，多租户批次选择能在强门数负载均衡基线上继续降低 CX 关键路径；目标硬件并行度决定收益是否保留。”

## 1. 问题与公平比较方法

CircPack 的原始评价量是编译后逻辑层数；其矩形表示电路的 qubit × layer 占用，层内无依赖门可以并行。ServicePack 以前使用 `100 μs × max(G_0,G_1)` 作为每批 CX 服务时间。二者直接比较确实混用了逻辑层与物理服务时间。本轮因此保留五种方法冻结的批次成员、顺序和 Trap placement，再把同一份已编译 CX DAG、相同物理离子映射、门时长和资源规则交给统一事件调度器。这样评估的是五种 placement/batch 决策在给定物理规则下的差异，而非把 CircPack 的逻辑 makespan 冒充物理时间。

输入为先前冻结的全部 **480 个队列**：360 个 uniform、homogeneous、heterogeneous 队列，及 120 个论文八电路池队列。没有重新采样。五种方法为 B0 CircPack、B1 CircPack+OptTrap、B2b Gate-LPT、A1 Fast-F No-Refine、A2 Fast-F Full。所有方法固定 2 个线性 Trap、每 Trap 10 个离子、`comm_cap=0`、α=170、Trap-local placement、每个 CX 100 模型时间单位。批次语义一致：整电路加入后累计 CX 数达到或超过 α 时结束当前非末批，末批作为剩余批次。不同算法可以产生不同批次数，但不能更改门预算语义。

冻结文件 SHA-256、提交版本、MTS/QCCDSim 源码指纹及运行环境见 [version_provenance.txt](version_provenance.txt) 与 [metadata.json](phase2_fair_evaluation/results/metadata.json)。初始 Git 状态保存在 [initial_git_status.txt](initial_git_status.txt)；本轮没有修改原始 CircPack、MTS 或 QCCDSim 源码，也没有改动此前实验目录。

## 2. Trap 内并行能力：论文、源码与最小电路

### 2.1 逻辑层、编译器调度与物理资源不是同一概念

CircPack 论文 Section III-A 将电路表示成 qubit × logical-layer 矩形，并将同层独立操作视为可并行；门时长在该抽象中被等同处理。Section III-B1 将各 Trap 独立装箱，以避免电路在执行期间跨 Trap shuttle。它描述了逻辑并行和 Trap-local placement，但没有给出有限的每 Trap Gate Zone 容量或门级物理仲裁策略。[CircPack 论文 v2](https://arxiv.org/html/2512.20554v2)

本地 [CircPack scheduler](</root/projects/circpack/circpack/schedulers.py:23>) 按宽度排序后，在两个 Trap 的 qubit × layer Skyline 上选最早可用位置；makespan 按逻辑层累计。它既没有门级 start/end，也没有 Gate Zone 容量，因此其逻辑层并行不能直接解读为特定物理 Trap 上可以同时施加多少个 CX。

MTS 的 [scheduler 配置](</root/projects/external/MTS-QCCD-Compiler/mts/ejf_schedule.py:63>) 明确区分 `SerialTrapOps`、`SerialCommunication` 与 `GlobalSerialLock`。`SerialTrapOps=1` 将同一 Trap 内所有操作序列化；在 [Gate 插入逻辑](</root/projects/external/MTS-QCCD-Compiler/mts/ejf_schedule.py:212>) 中，起始时间不得早于该 Trap 的最后事件。设为 0 时，只移除 Trap-wide 锁，仍保留门依赖和共享离子依赖；MTS 没有相当于“每 Trap 可并发 2/4 个 Gate Zone”的有限容量参数。[MTS 论文](https://arxiv.org/abs/2111.07961) 与 [MTS 源码仓库](https://github.com/ashsaki/MTS-QCCD-Compiler)

MTS 的 [线性机器构造器](</root/projects/external/MTS-QCCD-Compiler/mts/test_machines.py:18>) 每个 Trap 对应一个区域，不定义 Trap 内的多个 Gate Zone。FM 门时长由 [Machine.gate_time](</root/projects/external/MTS-QCCD-Compiler/mts/machine.py:80>) 给出，10 离子 Trap 下为 `max(100, 13.33×10−54)=100` 个模型时间单位。MTS 命令行 [run.py](</root/projects/external/MTS-QCCD-Compiler/mts/run.py:172>) 固定传 `comm_cap=2`；本实验为了遵守 2×10 且不扩大容量，直接使用 MTS Python API 并显式传 `comm_cap=0`。较早的 QCCDSim `EJFSchedule` 也实现了 `SerialTrapOps`，但其构造器会固定增加两个 communication ion；因此它没有被当成本轮 `comm_cap=0` 的权威编译接口。[QCCDSim 源码](</root/projects/external/QCCDSim/ejf_schedule.py:32>)

并行纠缠门已在部分 trapped-ion 平台展示，但这不等于任意线性 Trap 可无限并发。多处理区 QCCD 工作也将 processing-zone 数量与同时门执行能力作为架构条件。[并行纠缠门实验](https://www.nature.com/articles/s41586-019-1427-5)，[多 Processing Zone QCCD 研究](https://www.cda.cit.tum.de/files/eda/2025_qsw_shuttling_for_trapped_ion_quantum_computers_with_embedded_processing_zones.pdf)。所以 `SerialTrapOps=1` 是 MTS 可验证的一种保守资源模型，不是所有 QCCD 的普遍硬件定律；`SerialTrapOps=0` 是编译器配置，也不代表已校准的多门区设备。

### 2.2 三个最小 QASM 实验

以下电路由未修改的 MTS 编译，拓扑为 2×10、`comm_cap=0`、FM 2Q 门、`SerialCommunication=0`、`GlobalSerialLock=0`。完整输入、日志及门事件在 [qasm](phase1_hardware_audit/qasm/) 和 [minimal_mts_events.json](phase1_hardware_audit/results/minimal_mts_events.json)。

| 电路 | 映射与依赖 | `SerialTrapOps=1` | `SerialTrapOps=0` |
|---|---|---:|---:|
| A：同 Trap 两组独立 CX | Trap 0 上 CX(0,1)、CX(2,3) | `[0,100]`、`[100,200]`，200 | 两门均 `[0,100]`，100 |
| B：不同 Trap 各一个 CX | Trap 0 上 CX(0,1)，Trap 1 上 CX(10,11) | 两门并行，100 | 两门并行，100 |
| C：同 Trap 共享离子 | CX(0,1)→CX(1,2) | `[0,100]`、`[100,200]`，200 | `[0,100]`、`[100,200]`，200 |

时间单位是 MTS 模型输出单位（此处按该编译配置解释为 μs），不是实机墙钟或设备校准值。三种电路的两种配置均通过离子互斥、Trap 归属和依赖检查。由此得到直接答案：**同 Trap 独立 CX 能否并行取决于配置/具体架构；MTS `=1` 下不能，`=0` 下可并行，但后者没有有限 Gate Zone 容量约束。**

![MTS 最小电路事件时间线](phase2_fair_evaluation/figures/minimal_mts_event_timeline.png)

第一阶段逐项证据另见 [phase1_hardware_audit/report.md](phase1_hardware_audit/report.md)。

## 3. 统一执行模型

每个批次从原 QASM 编译得到的 CX 事件构造 DAG。若两个连续 CX 共享同一逻辑离子，则加入依赖；若不同租户复用同一个物理离子，则按其冻结 Skyline 生命周期加入前后租户屏障。每个事件持续 100 μs、占用两个物理离子；相同离子不可重叠。执行器按事件 ready time 推进，不以“总门数/并行度”估算时间。批次依序执行，队列 makespan 为批次 makespan 之和。

| 模型 | 资源规则 | 证据等级与用途 |
|---|---|---|
| **S：`S_serialtrap1`** | 每 Trap 同时最多一个 CX；两个 Trap 可并行 | 与 MTS `SerialTrapOps=1` 一致；本轮主结果。另验证其 makespan 与 `100×max(G_0,G_1)` 的旧 ServicePack 模型逐批完全相同。 |
| **P2：`P_gatecap2_sensitivity`** | 每 Trap 最多两个互不共享离子的 CX | 评价器中的有限并发敏感性；MTS 没有该容量旋钮，不是设备参数。 |
| **P4：`P_gatecap4_sensitivity`** | 每 Trap 最多四个互不共享离子的 CX | 同上，仅敏感性场景。 |
| **MTS unlocked：`MTS_serialtrap0_unbounded`** | 不设每 Trap 并发上限，仅保留依赖及离子冲突 | MTS `SerialTrapOps=0` 的抽象并发上界；不作为真实硬件结论。 |

模型只覆盖 CX DAG，不含 1Q 门、测量、Reset、Cooling、串扰、激光控制冲突或标定的 Gate Zone 结构；冻结 placement 均为 Trap-local，shuttle 数为零。故文中“μs makespan”指 CX 事件模型结果，不是完整程序物理运行时间。有限并发模型的结论都应按敏感性分析理解。

## 4. 480 队列结果

### 4.1 五种算法的物理 makespan

下表的平均 makespan 是混合不同队列规模后的描述性均值，单位为模型 μs；首要统计是后面的同队列配对改善及置信区间。`B0=100` 是按每个队列先除以自身 B0 再取均值，避免用不同规模队列的绝对时长直接计算相对收益。

| 执行模型 | B0 CircPack | B1 OptTrap | B2b Gate-LPT | A1 Fast-F no-refine | A2 Fast-F |
|---|---:|---:|---:|---:|---:|
| S：平均 makespan | 91,252 | 85,855 | 86,440 | 82,993 | 82,855 |
| S：配对归一化均值 | 100.00% | 93.27% | 94.12% | 90.81% | 90.50% |
| P2：平均 makespan | 57,811 | 56,618 | 56,145 | 55,499 | 55,447 |
| P2：配对归一化均值 | 100.00% | 97.39% | 96.21% | 95.96% | 95.90% |
| P4：平均 makespan | 50,574 | 50,185 | 50,992 | 50,985 | 50,938 |
| P4：配对归一化均值 | 100.00% | 99.29% | 100.67% | 101.59% | 101.34% |
| MTS unlocked：平均 makespan | 50,536 | 50,163 | 50,970 | 50,975 | 50,928 |
| MTS unlocked：配对归一化均值 | 100.00% | 99.41% | 100.79% | 101.73% | 101.49% |

配对胜平负以 proposed makespan 低于/相等/高于 baseline 计。95% CI 为按种子成簇的 percentile bootstrap，4,000 次重采样，种子 5,142,026；提升率定义为 `(baseline−proposed)/baseline`，正数表示 proposed 更快。

| 对照（baseline → proposed） | 模型 | 平均绝对节省 (μs/队列) | 平均改善 | 中位改善 | 种子簇 95% CI | 胜/平/负 |
|---|---|---:|---:|---:|---:|---:|
| B0 → B1：只平衡 Trap | S | 5,397.7 | 6.73% | 6.29% | [6.29, 7.20]% | 420/60/0 |
| B0 → A2：总改善 | S | 8,397.3 | 9.50% | 8.84% | [9.10, 9.92]% | 421/59/0 |
| B1 → A1：联合批次选择增量 | S | 2,861.7 | 2.59% | 0.65% | [2.34, 2.84]% | 295/146/39 |
| A1 → A2：跨批 refinement 增量 | S | 137.9 | 0.35% | 0.08% | [0.29, 0.43]% | 275/205/0 |
| B2b → A2：对 Gate-LPT | S | 3,584.8 | 3.80% | 2.06% | [3.57, 4.00]% | 349/130/1 |
| B0 → A2：总改善 | P2* | 2,363.5 | 4.10% | 4.06% | [3.57, 4.64]% | 319/105/56 |
| B1 → A1：联合批次选择增量 | P2* | 1,119.0 | 1.39% | 0.28% | [0.99, 1.76]% | 244/129/107 |
| A1 → A2：refinement 增量 | P2* | 51.9 | 0.05% | 0.00% | [−0.15, 0.24]% | 131/226/123 |
| B2b → A2：对 Gate-LPT | P2* | 697.9 | 0.27% | 0.00% | [−0.08, 0.59]% | 207/136/137 |
| B0 → A2：总改善 | P4* | −364.6 | −1.34% | 0.00% | [−1.94, −0.76]% | 144/127/209 |
| B1 → A1：联合批次选择增量 | P4* | −800.0 | −2.43% | 0.00% | [−2.93, −1.95]% | 122/129/229 |
| B2b → A2：对 Gate-LPT | P4* | 53.3 | −0.78% | 0.00% | [−1.21, −0.37]% | 157/131/192 |
| B0 → A2：总改善 | MTS unlocked* | −392.1 | −1.49% | 0.00% | [−2.09, −0.92]% | 138/131/211 |
| B1 → A1：联合批次选择增量 | MTS unlocked* | −811.5 | −2.45% | 0.00% | [−2.97, −1.99]% | 120/131/229 |
| B2b → A2：对 Gate-LPT | MTS unlocked* | 42.1 | −0.80% | 0.00% | [−1.24, −0.39]% | 155/132/193 |

`*` 仅是未校准并发敏感性或 MTS 无上限抽象。平均绝对节省和平均相对改善分别逐队列取均值，二者不必满足“平均时长之差等于平均相对改善乘平均时长”。

### 4.2 负载规模与类型

在 S 主模型下，A2 对 B0 的逐队列结果在所有队列规模均为正：

| 队列规模 | 平均改善 | 95% CI | 胜/平/负 |
|---|---:|---:|---:|
| N=20 | 9.77% | [8.64, 10.92]% | 99/21/0 |
| N=50 | 10.52% | [9.43, 11.77]% | 81/9/0 |
| N=100 | 9.28% | [8.55, 10.07]% | 101/19/0 |
| N=150 | 7.76% | [7.21, 8.31]% | 30/0/0 |
| N=200 | 9.15% | [8.53, 9.86]% | 110/10/0 |

| 工作负载 | A2 对 B0 平均改善 | 95% CI | 胜/平/负 |
|---|---:|---:|---:|
| uniform | 15.36% | [14.58, 16.03]% | 120/0/0 |
| heterogeneous | 8.95% | [8.40, 9.52]% | 120/0/0 |
| 论文八电路池 | 7.90% | [7.44, 8.37]% | 119/1/0 |
| homogeneous | 5.80% | [4.31, 7.45]% | 62/58/0 |

S 模型下联合选择 B1→A1 的平均改善在 uniform 队列为 9.17%，heterogeneous 为 0.84%，论文小电路池为 0.36%，homogeneous 为 0；主要增量集中在 uniform 和较大队列。P2 下联合选择整体仍为 1.39%，但 N=20 的估计为 −0.62% 且 CI 跨零，N=200 为 +2.65% [2.22, 3.07]%。说明组合搜索的价值依赖负载规模与 Trap 并发假设，不是规模无关的固定收益。

![五种方法在四种统一执行模型下的 makespan 分布](phase2_fair_evaluation/figures/five_methods_by_execution_model.png)

![联合批次选择在各模型下的增量](phase2_fair_evaluation/figures/joint_batch_gain_by_model.png)

![同 Trap 并发限制对总改善的影响](phase2_fair_evaluation/figures/a2_gain_parallelism_sensitivity.png)

## 5. 收益来源与逻辑目标失配

S 模型下的平均绝对节省可沿 B0→B1→A1→A2 逐段分解：

| 阶段 | 平均节省 (μs/队列) | 相对该阶段基线 | 总绝对节省中的占比 |
|---|---:|---:|---:|
| B0→B1：固定批次内优化 Trap 分配 | 5,397.7 | 6.73% | 64.3% |
| B1→A1：联合批次选择与 Trap 分配 | 2,861.7 | 2.59% | 34.1% |
| A1→A2：跨批 relocation/swap | 137.9 | 0.35% | 1.6% |
| B0→A2：总节省 | 8,397.3 | 9.50% | 100% |

因此简单的双 Trap 门负载均衡解释了大部分原始收益，但并未解释全部：在 MTS 单操作/Trap 规则下，联合批次选择相对固定批次的 B1 仍产生显著增量；refinement 的作用较小。并发度为 2 时 refinement CI 跨零；并发度更高时联合选择相对 B1 反而增加 makespan。

目标函数冲突也出现在冻结数据中。480 队列的跨算法平均逻辑 makespan 为 B0 1067.91 层、A2 1084.90 层，而 S 模型下对应平均 CX makespan 为 91,252 μs 与 82,855 μs。也就是说，A2 的逻辑层平均更长约 1.6%，但 Trap-串行 CX 服务时间更短 9.50%。逻辑利用率均值从 B0 的 79.66% 降到 A2 的 77.89%；Gate Zone 利用率则从 88.84% 升到 98.31%。这些统计来自不同指标和单位，不应把逻辑层差异当成物理时延变化；它们说明 qubit-time packing 与 Gate Service 目标可能产生不同排序。

有限并发下，B0→A2 的收益从 S 的 9.50% 降到 P2 的 4.10%，到 P4 和无 Trap 锁抽象时变为 −1.34% 与 −1.49%。A2 相对 Gate-LPT 的优势则从 S 下 +3.80% 缩到 P2 下 +0.27%（95% CI 跨零），在 P4/unlocked 下转为约 −0.8%。因此现有联合选择不只是“并行模型里更聪明地利用门依赖”；它主要针对每 Trap 串行服务负载不均衡与 Cutoff 批次组合。

## 6. 独立合法性与真实 MTS 交叉验证

统一评价器对 480 个队列、5 种方法、4 个模型输出 9,600 条队列记录、88,040 个批次与 **15,035,480 个 CX 事件**。独立逐事件重放全部通过：每批事件数与 CX 数吻合、门时长为 100、所有 DAG 前驱先完成、离子不重叠、物理 Trap 与 ion mapping 一致、Gate Zone 并发峰值符合模型容量。另有 2,400 条 placement/α/容量/批次校验记录，全部有效。验证结果见 [independent_event_replay.json](phase2_fair_evaluation/results/independent_event_replay.json) 与 [validation.csv](phase2_fair_evaluation/results/validation.csv)。

随后使用实际 MTS Python API 编译了 8 个分层抽样队列的每种方法首批，在 `SerialTrapOps=1/0` 两个配置下共 **80 次实际 MTS 排程、14,452 个门事件**。所有样本均通过独立依赖、共享离子和（串行模式下）Trap 互斥检查；80/80 的首批 makespan 与统一评价器一致。逐门 start timestamp 并非总一致：串行配置的 40 个样本均出现合法就绪门顺序差异；无 Trap 锁配置有 6/40 样本出现差异，最大起始时间差为 5,900 μs。两套 scheduler 的确定性 tie-break 和就绪门选择不同，所以时间线不同，但抽样批次完成时间一致。原始 MTS QASM、日志、逐事件结果及汇总位于 [mts_crosscheck](phase2_fair_evaluation/results/mts_crosscheck/)。这项校验支持共享评价器的 makespan 规则，但不意味着 MTS 已对全部 480 个队列执行了完整物理编译。

## 7. 复现边界与公平性结论

- **已公平比较：** 五种冻结算法在相同 CX DAG、CX 时延、physical mapping、Trap 互斥/并发设置及 α 规则下重新评价；主模型与既有 CX-only `max(G_0,G_1)` 模型逐批等价。
- **不能声称完整物理仿真：** 事件图只包含编译后 CX；无 1Q、测量、Reset、Cooling、控制串扰、Gate Zone 几何和校准门延时。Trap-local 方案没有 Shuttle，不能用本结果推断运输占比。
- **并发度结论有限：** P2/P4 是参数化资源容量，不是 MTS 硬件选项或实测配置；`SerialTrapOps=0` 是无上限的 MTS 编译器模式，也不是某个特定有限 Gate Zone 架构。
- **CPU 数据：** 算法调度时间取自先前消融实验保存的同一队列调度快照，不含本轮事件重放或 MTS 编译。各方法中位数为 CircPack 6.58 ms、OptTrap 9.42 ms、Gate-LPT 0.79 ms、Fast-F no-refine 9.45 ms、Fast-F 14.44 ms；不能将它们解释为物理执行时间。
- **可重复性：** 一键入口为 [reproduce.sh](reproduce.sh)。全量事件文件为 [physical_event_traces.csv.gz](phase2_fair_evaluation/results/physical_event_traces.csv.gz)（约 251 MB）；队列、批次、placement、配对统计和绘图源代码均保存在子目录中。

## 8. 对 ServicePack 研究范围的判断

1. **同 Trap 独立 CX 是否能并行？** 在 MTS `SerialTrapOps=1` 下不能；`=0` 下互不共享离子的独立门在实际编译结果中并行。真实硬件并行能力依赖具体处理区、控制与串扰配置。
2. **串行假设是否有依据？** 有明确的 MTS 配置和操作语义依据，但它只代表 Trap-wide 操作互斥配置，不代表所有 QCCD。
3. **是否公平比较？** CircPack 逻辑层 makespan 不能与 CX 服务 μs 直接比较。本轮将 B0–A2 所有冻结 schedule 都送入同一个物理事件评价器，因而在每个明确模型内是配对公平的；它回答的是该模型内 placement/batch 算法优劣，而非哪个算法的“原生指标”更大。
4. **联合批次选择是否有独立价值？** S 下 B1→A1 平均 2.59% 且 CI 不跨零；P2 下 1.39% 且 CI 不跨零，但小队列不稳定；P4 和无上限模型下为负约 2.4%。因此技术价值依赖实际 Trap 资源并发度。
5. **下一步研究应如何限定？** 先获得目标 QCCD 的每处理区并发能力、每门资源冲突矩阵、离子可达/分区限制和校准门延时，再将有限 Gate Zone 资源建模为硬件约束；随后用完整 MTS/QCCDSim 事件路径对 B0、B2b、A2 重新比较。当前不能将 9.5% 作为通用 QCCD 加速结论。

基于现有证据，建议保留 ServicePack 作为**面向 Trap-wide 单操作/服务受限架构的候选算法**继续研究，同时把硬件资源假设收窄为显式配置并增加 Gate-LPT 强基线。只有在目标设备资源参数确认后仍能稳定超过负载均衡基线，才足以支撑更广泛的系统贡献。
