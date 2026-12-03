# 第一阶段：Trap 内并行能力与 MTS 配置核查

## 结论摘要

“一个 Trap 内的 CX 必须串行”不是所有 QCCD 硬件的普遍定律。CircPack 把编译后的电路表示为量子比特×逻辑层矩形，允许无依赖门位于同一层；MTS 则通过 `SerialTrapOps` 选择是否让一个 Trap 的全部操作互斥。对三个最小 QASM 的直接编译表明：MTS 的 `SerialTrapOps=1` 会串行同 Trap 独立 CX；设为 0 后会将它们重叠，但只检查门依赖和离子依赖，并没有 Gate Zone 数量或并发容量约束。因此这是一种编译器支持的并发抽象配置，不是对指定真实 2×10 设备并行能力的校准。

这说明此前按每 Trap 单一 Gate Zone 计算的 CX 服务模型有明确的 MTS 配置依据，但其适用范围是**每个 Trap 只允许一个同时物理操作**的体系结构。它不能代表所有多处理区 QCCD。第二阶段因此采用统一 CX 事件/DAG 评价器：所有五个算法共用同一编译 CX 事件、依赖、离子映射、门时长和事件合法性规则；S 对应 MTS `SerialTrapOps=1`，MTS 无 Trap 锁模式另报为无容量上限参考，有限并发度只作显式参数敏感性分析。

## 论文与源码对应关系

| 主题 | 论文 / 源码证据 | 核查结果 |
|---|---|---|
| CircPack 逻辑并行 | 原论文 III-A：电路用 qubit×layer 表示；同层独立操作在抽象层可并行，门操作时间被假设相同。 [论文 III-A](https://arxiv.org/html/2512.20554v2) | CircPack 的 Layer 是逻辑排程坐标，不是单 Gate Zone 的物理仲裁结果。 |
| Trap-local packing | 原论文 III-B1 把每个 Trap 作为单独矩形装箱实例，目的是避免电路内跨 Trap shuttle。 [论文 III-B1](https://arxiv.org/html/2512.20554v2) | Trap 约束是电路 placement / 运输策略，不等价于每个 Trap 只能一次执行一个门。 |
| 本地 CircPack 实现 | `circpack/schedulers.py:23-58`：按宽度排序，在两个 10-qubit Trap 的逻辑 Skyline 上放置矩形；makespan 累加 batch 最大逻辑深度。 | 此函数不输出门级 start/end，也没有 Gate Zone 容量参数。它忠实实现逻辑层装箱的简化模型。 |
| MTS 配置开关 | `/root/projects/external/MTS-QCCD-Compiler/mts/run.py:19-29` 将 `SerialTrapOps`、`SerialCommunication`、`GlobalSerialLock` 分别作为独立参数；`ejf_schedule.py:63-70` 明确说明 `SerialTrapOps=1` 会串行 Trap 内所有操作。 | Trap 操作互斥是一个可切换模拟器约束，不能外推成所有 QCCD 的物理规则。 |
| MTS Gate 事件 | `ejf_schedule.py:212-225`：`SerialTrapOps=1` 时 Gate start 不早于同 Trap 最后事件；设为 0 时不应用 Trap 锁。`schedule.py:30-35` 只记录 Gate 事件，本身不检查 Trap 冲突。 | `=0` 模式依赖 DAG / 离子 ready time 维持依赖与共享离子安全；代码没有有限 Gate Zone 容量。 |
| MTS Trap 拓扑 | `test_machines.py:18-29`：`make_linear_machine(zones, capacity)` 建立一个 Trap 节点对应一个线性区域，再连接 junction。没有 Trap 内嵌多 Gate Zone 的对象或参数。 | 不能把 `SerialTrapOps=0` 解释为“每 Trap 两个 Gate Zone”；它实际上移除了该 Trap 的互斥。 |
| MTS 2Q 门时延 | `machine.py:80-99`：FM 模型采用 `max(100, 13.33×trap_capacity−54)`；本轮 capacity=10 时为 100 个模型时间单位。 | 与本轮统一执行器使用的 100 μs CX 时间一致。该数是 MTS 模型值，不是设备实测端到端时间。 |
| MTS 与 QCCDSim 硬件模型 | MTS 论文针对多 Trap 线路型 QCCD 的编译与 shuttle 优化（[arXiv:2111.07961](https://arxiv.org/abs/2111.07961)）；两份本地代码采用同一类 Trap 操作互斥开关。 | MTS/QCCDSim 的事件日程反映模拟器指定的设备抽象，不足以定义所有硬件架构。 |

公开硬件文献也不支持“一概串行”的说法：已发表实验展示过离子系统中的并行纠缠门；多处理区 QCCD 研究则明确以多 Processing Zone 的同时门执行为目标，并将 zone 数与调度作为显式架构条件。与此同时，单一 Processing Zone 的执行模型会限制可同时执行的门数。[并行纠缠门实验](https://www.nature.com/articles/s41586-019-1427-5)，[多 Processing Zone QCCD 研究](https://www.cda.cit.tum.de/files/eda/2025_qsw_shuttling_for_trapped_ion_quantum_computers_with_embedded_processing_zones.pdf)。这些结果证明并行能力取决于具体门实现、空间区划、控制与串扰条件，不能直接推导本研究的 2×10 线性 Trap 可以任意并行。

## 最小 QASM 实验

实验在未修改的 MTS scheduler 上运行，机器为两条线性 Trap、每 Trap 容量 10、`comm_cap=0`、FM 两量子比特门、`SerialCommunication=0`、`GlobalSerialLock=0`。事件文件和原始 QASM 位于本目录的 `qasm/` 与 `results/minimal_mts_events.json`。

| 电路 | 事件与映射 | `SerialTrapOps=1` | `SerialTrapOps=0` | 检查 |
|---|---|---:|---:|---|
| A：同 Trap 两个独立 CX | Trap 0：CX(0,1)、CX(2,3) | `[0,100]`、`[100,200]`；makespan 200 μs | 两门均 `[0,100]`；makespan 100 μs | 只有无锁模式允许同 Trap 重叠；离子不相交 |
| B：跨 Trap 两个独立 CX | Trap 0：CX(0,1)，Trap 1：CX(10,11) | 两门均 `[0,100]`；makespan 100 μs | 两门均 `[0,100]`；makespan 100 μs | 两种模式均允许不同 Trap 并行 |
| C：同 Trap 共享离子依赖链 | Trap 0：CX(0,1)→CX(1,2) | `[0,100]`、`[100,200]`；makespan 200 μs | `[0,100]`、`[100,200]`；makespan 200 μs | 依赖边阻止并发，与 Trap 锁无关 |

独立重放逐门检查事件时间、Trap 归属、离子不可同时占用，并在 `SerialTrapOps=1` 下检查同 Trap 事件互斥。三组各两个配置全部通过。`SerialTrapOps=0` 的结果来自实际 MTS 事件，而不是自制“并行门”时间公式。

## 公平性决策

后续全队列比较分成以下层次：

1. **S：MTS 单 Trap 操作互斥。** 每个 Trap 同时最多一个 Gate，100 μs，两个 Trap 可并行。这精确对应已有 `100 μs×max(G_0,G_1)` CX 服务下界。
2. **有限 Gate Zone 容量敏感性。** 每 Trap 同时最多 2 或 4 个互不共享离子的 CX。MTS 没有该容量参数，所以这些不是硬件结果，只用于测量并行度对算法排序的影响。
3. **MTS `SerialTrapOps=0` 抽象模式。** 同 Trap 不限制并发数，只保留 CX DAG 和共享离子约束；作为并行上界参考，不称为真实设备模型。

CircPack、OptTrap、Gate-LPT、Fast-F No-Refine 与 Fast-F Full 都使用相同门事件、相同依赖恢复方法、100 μs 门时长和各自被冻结的 Trap placement。α=170 按完整电路越线语义保留；Cutoff 是 batch 边界。由于五种保存排程均为 Trap-local，MTS 的实际跨 Trap shuttle 不进入这一配对比较，且两种模型不得把 CX Makespan解释成含 1Q、测量、reset、cooling、串扰或设备排队的完整作业时长。

## 第一阶段判断

- **同 Trap 独立 CX 能否并行？** MTS 的 `SerialTrapOps=0` 实测可以；依赖门和共享离子不会并行。但 MTS 不限制并发 Gate Zone 数。
- **ServicePack 串行假设是否有依据？** 有，作为 MTS 单 Trap 互斥配置；没有依据将它推广为所有 QCCD 硬件的事实。
- **CircPack 与 MTS 是否同一模型？** 不是。CircPack 原始优化指标是等时长逻辑层上的矩形 makespan；MTS 输出事件级物理时间并具有可切换 Trap 互斥。两者只有在明确选择执行规则后，才能通过统一事件评价器公平比较。
- **后续实验采用什么模型？** S 使用单 Gate Zone / Trap 互斥；P 使用明确标记的并发度扫描，另给 MTS 无 Trap 锁结果作上界。只有未来获得目标设备的 Processing Zone 数量、离子可达性、激光并发和交叉串扰约束后，才能把有限并行度升级成硬件主结果。

