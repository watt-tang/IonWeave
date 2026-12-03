# ServicePack Fast-F：调度运行时间优化

**结论：采用 Fast-F 作为 ServicePack F 的工程实现，保留原 F 作为逐项回归基线。** Fast-F 在 480 个既有队列上与原 F 的批次、租户顺序、Trap 和 qubit mapping、局部层范围及指标完全一致；纯调度 CPU 中位数加速为 4.88×–8.06×（N=20/50/100/200 holdout），N=200 的中位耗时从 301.7 ms 降至 37.5 ms。原 F 相对 CircPack 的执行服务收益没有变化。

## 算法改动与性能剖析

原 F 的主要开销来自自适应窗口内对大量租户子集反复建列表、求和和检查 Cutoff，以及局部搜索每试一个 relocation/swap 都重新计算整份排程目标。N=200 uniform 单样本 cProfile 共 171.6 万次调用、0.718 s（含剖析器开销）；`_cross_candidates` 累计 398 ms，`crossing_valid` 49,079 次/149 ms，后续服务下界 2,572 次/122 ms。局部搜索累计 94 ms，其中 517 次全局 `objective` 累计 47 ms。累计时间存在调用嵌套，不能相加。

Fast-F 保留原始 F 的窗口、候选和评分顺序、α 整电路越线语义、≤8 个剩余租户的联合精确求解，以及一次相邻批次调整；它只改变计算表示和重复计算方式，见 [fast_scheduler.py](fast_scheduler.py)。窗口候选用位掩码和 NumPy 子集汇总表一次计算门数、几何面积、深度及 tie-break rank；二 Trap 精确服务界按规范化 CX 多重集缓存；局部搜索只重算被修改的两个批次并用成本差决定是否接受。最终 mapping 和 Skyline 结果仍由原实现构造，不缓存依赖 Circuit 身份的 Trap assignment。

剖析中 N=200 的 `crossing_valid` 从 49,079 次降为 20 次；全局 `objective` 重算消失。剩余热点转为子集精确界、窗口表构建和原有 placement/`exact_assignment`。N=20 的小队列仍会支付相对固定的 Python/精确尾部开销，因此加速低于大队列。

同一个 seed 70001 uniform 队列的 cProfile 总时间如下。剖析器会放大绝对运行时间，适合定位热点；后续 7 次交错的 `process_time` 是正式加速指标。

| N | 原 F cProfile | Fast-F cProfile | 剖析下加速 |
|---:|---:|---:|---:|
| 20 | 16.29 ms | 5.44 ms | 3.00× |
| 50 | 154.94 ms | 23.63 ms | 6.56× |
| 100 | 225.79 ms | 31.19 ms | 7.24× |
| 200 | 717.59 ms | 112.34 ms | 6.39× |

一次全量检查发现 Fast-F 曾把空的最终 residual batch 当作合法候选。原 F 的局部搜索显式拒绝空 batch。失败例为 holdout seed 70015、N=100、heterogeneous；修复后加入回归测试，并重新跑完全部队列。原始实现没有被修改。

## 运行时间与调度质量

纯 CPU 时间使用 `time.process_time()`，建队列、文件 I/O、MTS、QCCDSim 均不计入。每个计时样本先记录该队列的首次函数调用，再预热一次并对 CircPack、原 F、Fast-F 以交错顺序重复 7 次；Fast-F 每次调用前清除跨调用 exact-bound cache，避免由前一队列暖缓存获得虚假加速。holdout 计时子集为每类 profile 的 5 个固定种子，共每个 N 15 队列；论文小电路池使用 5 个固定种子。下表中的队列中位数，是每队列 7 次 CPU 样本的中位数再跨队列取中位数；P95 是跨计时队列的经验 P95。

| 队列集合 | N | CircPack CPU 中位数 | 原 F CPU 中位数 | Fast-F CPU 中位数 | 原 F→Fast-F | 原 F / Fast-F 队列 P95 |
|---|---:|---:|---:|---:|---:|---:|
| Holdout | 20 | 0.69 ms | 15.05 ms | 3.08 ms | 4.88× | 28.09 / 10.09 ms |
| Holdout | 50 | 2.68 ms | 50.29 ms | 8.57 ms | 5.87× | 67.52 / 14.20 ms |
| Holdout | 100 | 8.74 ms | 121.05 ms | 18.54 ms | 6.53× | 161.56 / 34.39 ms |
| Holdout | 200 | 31.19 ms | 301.71 ms | 37.46 ms | 8.06× | 810.01 / 63.54 ms |
| 8 电路池 | 20 | 0.71 ms | 14.97 ms | 2.58 ms | 5.80× | 16.18 / 2.91 ms |
| 8 电路池 | 100 | 8.87 ms | 121.51 ms | 17.17 ms | 7.08× | 130.63 / 18.41 ms |
| 8 电路池 | 150 | 18.40 ms | 202.37 ms | 27.35 ms | 7.40× | 206.07 / 30.29 ms |
| 8 电路池 | 200 | 30.98 ms | 273.73 ms | 35.65 ms | 7.68× | 290.83 / 37.50 ms |

所有 360 个 holdout 队列和 120 个论文八电路池队列均逐项核对 Fast-F 与原 F 的规范化完整排程，**480/480 完全一致**。独立 `validate_schedule` 检查 CircPack、原 F、Fast-F 共 1,440 份排程，全部通过；同时完整导出 CircPack 与 Fast-F 的 94,800 条逐 Circuit placement。原 F 与 Fast-F 相等，因此不重复存储第三份相同 placement。测试检查 batch 顺序、Cutoff、CX 总数、Trap 容量、离子映射不重叠、层范围、Trap 服务负载、Gate DAG 完整性和 Makespan。

| 工作负载 | N | CircPack 平均 CX 服务 Makespan | F/Fast-F | Fast-F 相对 CircPack | Fast-F 胜/平/负 |
|---|---:|---:|---:|---:|---:|
| Holdout 360 队列 | 20 | 22.420 ms | 20.229 ms | 10.04% | 70 / 20 / 0 |
|  | 50 | 47.373 ms | 41.892 ms | 10.52% | 81 / 9 / 0 |
|  | 100 | 86.417 ms | 76.656 ms | 9.80% | 71 / 19 / 0 |
|  | 200 | 224.083 ms | 205.033 ms | 9.62% | 80 / 10 / 0 |
| 论文八电路池 120 队列 | 20 | 13.673 ms | 12.523 ms | 8.42% | 29 / 1 / 0 |
|  | 100 | 68.270 ms | 62.950 ms | 7.71% | 30 / 0 / 0 |
|  | 150 | 102.607 ms | 94.607 ms | 7.76% | 30 / 0 / 0 |
|  | 200 | 134.607 ms | 124.170 ms | 7.73% | 30 / 0 / 0 |

由于排程逐项相同，以上结果与原 F 的质量结果相同；优化没有牺牲任何一批执行收益，也没有改变 Gate/Shuttle 操作数。门服务 Makespan 是 2×10 Trap、`comm_cap=0`、α=170、每个 Trap-local CX 为 100 μs 的模拟器服务指标，不是设备实测总延迟。

## 使用场景与 MTS 复核

单次执行估算把调度 CPU 与该队列的 CX 服务时间相加；离线预排程只比较执行关键路径；重复 Shots 假设同一批电路和 placement 可复用、仅支付一次调度成本。配对计时子集的中位数表明：N=20/50/100 时，Fast-F 额外 CPU 中位数略高于每轮平均服务节省（约 2.34/5.91/9.55 ms 对 1.61/4.85/7.85 ms），故单次端到端中位收益分别为 **−6.25%/−4.22%/−5.80%**；N=200 为 **+3.34%**。相同排程重复使用时，达到正收益的 Shots 数中位数分别为 **2/2/2/1**。N=200 计时队列中最慢尾部使 P95 盈亏平衡数达到 46；该值来自 15 个代表队列，显示极端输入仍需控制排程成本。云端提交、编译及设备准备未计入这些估算。

进程启动另测 7 次：新 Python 子进程导入公共 ServicePack/MTS 代码与 Fast-F 的中位墙钟时间为 **244 ms**。纯调度计时不含此项；如果每个小队列都启动独立进程，导入开销会主导短作业，因此应使用常驻调度服务或离线构造排程。

在论文小电路池 seed 90001、N=200 上，对 CircPack 和 Fast-F 各 14 个 batch 重新调用原 MTS 适配器，生成并重放 28 条物理轨迹。两边均有 2,318 个源 CX 与 2,318 个 MTS Gate，所有轨迹通过物理容量和事件合法性检查；未出现 Split、Move 或 Merge。MTS 事件模型 Makespan 为 CircPack **130.5 ms**、Fast-F **116.1 ms**（同原 F），减少 **11.03%**。MTS 本次仅输出 Gate 操作，不能据此推断运输、Reset/Cooling 或非 CX 操作的成本。

本轮没有重跑 Fidelity 模型（范围仅为 Scheduling Algorithm Runtime）。Fast-F 与原 F 的输入、batch、映射和全部物理操作完全相同，故此前 Fidelity 报告中已执行过的相同案例可以直接复用；未覆盖队列仍不能从此推导新 Fidelity 数据。

## 测试与复现

- Fast-F 新增单元测试 **5/5 通过**；原 ServicePack v2 回归测试 **9/9 通过**。
- 参数：Python 3.10.12、NumPy 2.2.6；CPU-only；13th Gen Intel Core i7-13700H（WSL2，20 个逻辑 CPU）；根仓库提交基线 `5c3f3fa40b71bd30db800440959dd6d4b118956e`。
- 主输入生成：holdout seeds 70001–70030，N=20/50/100/200，uniform/homogeneous/heterogeneous；论文小电路池 seeds 90001–90030，N=20/100/150/200。Cutoff 使用整电路到达或越过 α 后关闭批次的原语义。
- 一键脚本：[run_all.sh](run_all.sh)。逐批比较、placement、原始计时、profile 与 MTS trace 均保存在 [results](results/)；主要文件为 `equivalence_all_480.csv`、`placement_details_all_480.csv`、`schedules_all_480.json.gz`、`timing_repeated_raw.csv`、`timing_summary.csv`、`profile/function_profiles.csv` 和 `mts_recheck/`。

## 结论

**Fast-F 是当前应采用的 ServicePack 论文系统实现。** 它在所有被测输入上逐项保持原 F 的排程决策，同时将常见 N=50–200 调度耗时降低约 5.9×–8.1×，并完整保留原 F 对 CircPack 的执行服务收益。N=20 holdout 的中位加速为 4.88×，略低于 5×目标，但论文池 N=20 达到 5.80×；不应为追求统一倍数牺牲确切等价性。对离线预排程和 N≥200 的一次执行尤其合算；小队列在线单次执行仍受调度 CPU 和进程启动影响，重复 Shots 或常驻服务能更好地摊销成本。
