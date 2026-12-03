# ServicePack：QCCD 多租户物理服务感知装箱实验

## 结论

最有希望的是 **Service-Aware Co-tenant Packing（P2）**：在有限窗口中联合选择同批租户，再按 MTS 的 Trap 门服务量精确平衡两个 Trap。对三个独立随机队列种子，N=100 时相较 Gate-count LPT 平均降低物理模型 Makespan **11.75%**（3/3 胜），N=200 时降低 **10.92%**（3/3 胜）。相较原始 Skyline 基线，分别降低 **15.44%** 和 **13.94%**。

结论为 **CONDITIONAL GO**。收益在当前 MTS 的 CX-only 事件模型中可重放且稳定，但模型没有批次复位/冷却时延，也没有 1Q、测量和噪声；P2 在部分队列多产生一个 Cutoff。因此这些数据支持继续研究，不足以声称真实设备端到端提速或直接支撑系统论文结论。

## 实验对象与可比性

实验代码位于本目录，未改动原始 CircPack、MTS 或 QCCDSim。基线 A 调用本地复现的 `circpack.schedulers._circpack_worker`；它代表本地 CircPack 实现，不能视作未公开作者实现的逐行复现。使用论文 Table 3 的 CX benchmark catalog，以及此前固定的 19 个探索队列；额外验证使用种子 `31001/31002/31003`，从 Table 3 中宽度不超过 10 的电路池随机采样，N=20/100/200 是同一随机流的嵌套前缀。

设备与编译参数固定为 2 个 Trap、每个容量 10、`comm_cap=0`、α=170、MTS FM Gate、GateSwap 启用、每 Trap 同时执行 1 个操作、通信操作串行度 0、全局锁关闭。MTS 源码在容量 10 下给出的 FM Gate 服务时间为 100 μs；所有记录事件都经检查为该时长。每个电路始终完整放入单个 Trap，未发生 Split、Move、Merge 或 GateSwap 事件。各方法使用同一电路和服务参数，批次间顺序执行。

这里的 Physical Makespan 是 MTS 事件调度器的模型时间，不是设备实测时间。物理覆盖范围是 CX Gate 事件；1Q 门、测量、Reset、冷却和校准噪声不在该 MTS trace 中，因此不报告 Fidelity。批次切换没有添加复位或冷却成本。该模型范围应与论文中的完整 fidelity、H2-Emulator 和真实硬件结果区分。论文设计和评价指标见[原论文 v2](https://arxiv.org/html/2512.20554v2)。

## 方法

| 方法 | 决策机制 | 搜索范围 |
|---|---|---|
| A Original CircPack | 原始本地 Skyline Trap 选择和 α cutoff | 原实现 |
| B Gate-count LPT | 按 CX 数降序，将电路放入累计负载最低的可行 Trap | 贪心 |
| B Service-time LPT | 按 MTS Gate 服务时间排序并分 Trap | 贪心；本配置下每门均为 100 μs，故与 Gate-count LPT 完全相同 |
| C Exact Workload Balance | 在 A 的批次边界内用子集和 DP 精确平衡两 Trap 服务量 | 批次固定、分配精确 |
| P1 Service-Bound-Guided | 从 A 的分配出发，做完整电路迁移/交换；按最大 Trap 服务下界、Skyline 深度、负载差作字典序下降 | 局部搜索 |
| P2 Service-Aware Co-tenant | 从剩余队列有限窗口挑选达到 α 的低服务界租户子集，控制 overshoot，再对新批次精确平衡 Trap 分配 | 每轮窗口 8，必要时扩至 12；超出窗口仍未达 α 时保留安全前缀 |
| P3 Compiler-Guided | 先按服务下界和 Skyline 深度排序候选，再调用 MTS 编译、事件调度和合法重放评分 | 每决策最多 2/4/8/全部候选；候选集去重 |

Exact physical oracle 对 19 个小队列枚举原始批次中的所有对称去重 Trap 分配，并用 MTS 事件 Makespan 评分。它是**固定原始批次边界**的精确分配参考，不是全队列批次和放置的联合全局最优。

## 结果

下表是验证集三个种子的物理模型 Makespan 均值 ± 样本标准差，单位 μs。N=20/100/200 使用嵌套样本，因此不同 N 的点不是独立样本。

| 方法 | N=20 | N=100 | N=200 | 调度 CPU 均值 N=20 / 100 / 200 |
|---|---:|---:|---:|---:|
| A Original CircPack | 19,967 ± 5,143 | 110,733 ± 12,186 | 204,833 ± 23,187 | 0.28 / 1.30 / 2.64 ms |
| B Gate-count / Service-time LPT | 18,233 ± 5,519 | 106,067 ± 11,427 | 197,833 ± 22,148 | 0.24 / 1.07 / 2.43 ms |
| C Exact Workload Balance | 18,100 ± 5,575 | 104,867 ± 12,390 | 196,367 ± 22,407 | 0.40 / 1.70 / 3.85 ms |
| P1 Service-Bound-Guided | 18,133 ± 5,590 | 105,200 ± 12,519 | 196,767 ± 22,253 | 11.20 / 272.73 / 857.44 ms |
| **P2 Service-Aware Co-tenant** | **17,367 ± 4,406** | **93,467 ± 8,000** | **175,900 ± 14,908** | 27.76 / 97.85 / 173.07 ms |
| P3 Compiler-Guided k=2 | 17,367 ± 4,406 | 93,467 ± 8,000 | 175,900 ± 14,908 | 12.28 / 97.54 / 214.74 ms* |

`*` P3 的调度 CPU 不含 MTS 编译；编译成本单独统计。表中 CPU 是 `time.process_time()` 的调度器耗时，不包括基线运行时所需的全部物理 trace 编译。

### 19 个探索队列

原始 A 的平均 Makespan 为 3,189.5 μs，B/C/P1/P2 均为 2,352.6 μs。按逐队列百分比再取均值，B 相对 A 改善 **24.48%**，16 胜、3 平、0 负。此前报告的 24.48% 由经典 Gate-count LPT 完整复现；Service-time LPT 因 100 μs/门的固定服务时长与其完全相同。Exact Workload Balance 和 exact physical oracle 在 19 个队列中也全部与 LPT 打平，说明这组小队列上没有发现 LPT 之外的 Trap 分配空间。

这 19 个队列最多 60 个 CX，均未触发 α=170 cutoff；P2 与 B 一样只有单批。因此它们能验证 Trap 负载分配收益，不能验证联合批次选择的收益。A 的平均 Trap 服务不平衡为 53.13%，LPT 降至 12.10%。

### 独立随机队列与 P2 稳定性

| 规模 | P2 相对 A 的逐种子改善 | P2 相对 B 的逐种子改善 | P2 对 B 胜 / 平 / 负 | P2 平均 Trap 服务不平衡 | P2 Gate Zone 利用率 |
|---:|---|---|---:|---:|---:|
| N=20 | 12.77%、8.14%、17.72% | -1.65%、-2.53%、14.47% | 1 / 0 / 2 | 8.19% | 96.69% |
| N=100 | 15.67%、12.86%、17.79% | 10.87%、10.44%、13.93% | 3 / 0 / 0 | 1.35% | 98.76% |
| N=200 | 13.94%、11.38%、16.52% | 9.54%、9.65%、13.56% | 3 / 0 / 0 | 1.55% | 98.96% |

P2 在 N=100/200 的收益与批次内服务平衡一致：LPT 的平均 Trap 服务不平衡分别为 13.75%/12.62%，Gate Zone 利用率为 87.15%/88.15%；P2 将不平衡降至约 1.4%/1.6%，Gate Zone 利用率升至约 98.8%/99.0%。逻辑空间利用率不是唯一原因：N=100 时 P2 为 79.61%、LPT 为 76.31%；N=200 时为 78.26% 与 77.07%。在 N=20，P2 的逻辑利用率反而低于 LPT（69.30% 对 73.72%），且对 LPT 只有 1/3 胜，显示有限窗口批次选择在小队列上并不稳定。

相较 C，P2 在 N=100/200 分别降低均值 10.65%/10.23%，且均为 3/3 胜；但 C 只精确优化原始 A 批次内的分配，P2 还改变租户组合与 cutoff，因此这部分增益属于联合组合和批次的效果，不应解读为纯 Trap 分配算法优于全局精确解。N=20 对 C 是 1 胜、2 负，平均逐队列改善 2.56%，不能称为稳定优势。

租户响应数据也呈现规模差异：N=100/200 时，P2 平均 slowdown 为 1.86/1.87，Gate-count LPT 为 2.06/2.06；N=20 时 P2 为 1.85，略高于 LPT 的 1.80，且其平均最差租户 slowdown 更高（2.63 对 2.24）。因此当前收益主要适合较大队列，不能据此宣称改善了所有租户的公平性。每租户物理起止时间、slowdown 和按 Makespan 计算的吞吐率均在 `tenant_metrics.csv` 与 `summary.csv`。

P2 相较 B 在种子 `31002` 和 `31003` 的 N=100/200 各多一个批次，却仍分别节省 10,500 / 16,600 μs（N=100）及 17,800 / 30,300 μs（N=200）。因此未建模的每个额外批次复位、冷却等开销若超过对应节省阈值，优势就可能消失；本实验没有测得该开销。N=20 没有比 B 增加批次数。

## 三个候选机制的判断

**P1：Service-Bound-Guided — 不建议继续扩展当前局部搜索。** 服务下界是正确的主目标，但两 Trap、固定每门时长下，LPT/子集和已很快接近该下界。迁移/交换没有持续优于 C；N=200 平均耗时约 857 ms，远高于 B 的 2.43 ms。局部几何 tie-break 没有转化为可重复物理收益。

**P2：Service-Aware Co-tenant — 建议继续，属于有条件通过。** 简单机制是在 α 合法边界内挑选服务需求互补的租户，再做精确两 Trap 负载划分。它在三个 N=100 和三个 N=200 验证样本中全部超过 LPT 和原始批次内 exact assignment；N=20 的负结果也提示需要改进窗口目标或增加短队列保护。搜索 CPU 在 N=200 均值约 173 ms，绝对耗时可接受但约为 LPT 的 71 倍；当前窗口上限 12 使候选枚举可控。

**P3：Compiler-Guided — 当前模型下无增量价值。** 在探索和验证的所有记录中，k=2 的物理 Makespan 与 P2 完全相同；k=4/8/all 在 19 个探索队列中也没有改善。验证集 k=2 做了 204 次候选 MTS 评分请求，冷编译时间估计合计约 12.13 CPU 秒，没有改变 Makespan。原因是当前 trace 只有固定 100 μs 的 Trap-local Gate，且实测 MTS Makespan 对所有 906 个批次都等于 `max(Trap service)`；编译反馈没有额外的信息可供选择。加入可产生候选差异的可信 Shuttle、Gate Zone 冲突或校准数据后，才值得重新评估该机制。

## 物理合法性与复现产物

本次完整入口为：

```bash
bash experiments/servicepack_pilot/reproduce.sh
```

脚本使用 `.venv-repro` 的 Python 3.10 CPU 环境，运行 6 项单元测试、272 个逻辑/物理策略记录及独立验收。最新验收为：696 个唯一 MTS 物理 trace、100,540 个 Gate 事件，CX 数与源 catalog 完全匹配；Trap 峰值占用不超过 10；所有操作经依赖、资源、位置和离子守恒重放检查；906 个批次均满足 Trap-local 服务负载之和为 `100 μs × CX 数`，且物理 makespan 恰等于最大 Trap 服务量。所有策略 Shuttle/Split/Merge 总数为 0。运行元数据记录 CircPack commit `5c3f3fa40b71bd30db800440959dd6d4b118956e` 和 QCCDSim commit `1723586765be896c51fdafc3332dc735e7fb7711`；MTS 检出目录不是 Git 工作树，其关键源码文件 SHA-256 保存在 `results/metadata.json`。

原始队列、种子策略、硬件配置、源码版本/哈希、每电路映射与批次、QASM/MTS 编译日志、事件 trace 和候选评分均保存在 `results/`。主要文件为 `summary.csv`、`batch_metrics.csv`、`tenant_metrics.csv`、`event_schedule.csv`、`schedules.json`、`exact_physical_oracle_candidates.csv`、`compiler_candidate_search.csv`、`run.log`、`verification.log` 和 `independent_acceptance.json`。

## 最终判断与下一步

应继续探索 P2 的**α 感知服务互补租户选择 + 两 Trap 精确负载平衡**，但暂不扩展 P1 的局部搜索，也不把 P3 编译反馈列为默认策略。该机制利用 QCCD 的 Trap Gate Zone 独立服务与 2Q Gate cutoff；这体现了平台约束，但本轮没有 Shuttle 或 Junction 事件，尚未证明对更广义 QCCD 资源耦合的独特优势。当前证据值得继续做原型和真实性验证，还不足以直接作为 HPCA/ISCA/MICRO/ASPLOS 级系统论文结论。

下一组关键实验应先补齐真实批次复位/冷却时延，并用更完整的物理事件比较 N=100/200 下 P2 与 LPT 的净收益；随后纳入含合法运输事件的 workload，确保 Junction、Shuttle Path 与 Gate Zone 资源竞争由真实编译事件驱动。只有当这些数据可用且 P2 收益仍跨种子成立，才适合推进更大规模系统评估或论文投稿。
