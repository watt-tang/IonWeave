# ServicePack-K：DAG 感知并行调度的首轮结果

## 结论

**判断：PIVOT。** 把 K-aware 门级执行模型纳入批次选择后，ServicePack-K 在所测冻结队列上优于 CircPack；相对更强的 K-aware 贪心加局部交换基线 B3-K，K=2、3、4 的平均配对改善分别为 4.06%、2.43%、2.01%，三组按种子成簇的 95% Bootstrap 区间均高于零。小规模联合 Oracle 也证明，某些合法队列确实需要同时调整批次边界和 Trap 分配才能达到最优。

但 K 是抽象的每 Trap 并发槽位数，不是已校准的 QCCD Gate Zone 容量；模型只包含 CX、量子比特依赖和冻结 Skyline 映射。并且 K=2 的 N=200 A2-K 调度 CPU 中位数约 6.44 秒，远高于该样本约 62.8 毫秒的模型执行时间。当前结果支持继续研究“依赖感知的 Trap-local 多租户批次调度”，尚不足以支持真实 QCCD 性能主张或直接作为完整系统论文结论。

## 核心想法

同样多的 CX 门不代表同样的并行执行时间。Fast-F 的 K=1 目标只看每个 Trap 的 CX 总数；K>1 时，门能否并行取决于依赖图、可就绪门和同一物理离子的互斥。ServicePack-K 先从真实编译电路提取 CX 依赖图，再用同一个确定性门级调度器评估候选批次及 Trap 分配：寻找不同租户的组合，使两个 Trap 都有足够多的可执行门，同时不违反电路依赖、离子使用和 K 槽位限制。

![冻结真实队列的门级时间线示例](figures/representative_gantt.png)

图为真实冻结队列 `holdout_s70001_n20_uniform` 的 Batch 0，K=2。颜色区分租户，横轴为 CX-only ListScheduler 的模型时间。图示是单个例子，不作为总体统计。

## 模型与实现

对批次中的 Trap (t\)，令 (D_{b,t}) 为其 CX 依赖图，(L_K(D_{b,t})) 为统一列表调度器在每 Trap 最多 K 个并发 CX 槽位下的完成时间。调度目标为：

\[
\min_{\mathcal B,\mathcal P}\sum_b \max_{t\in\{0,1\}} L_K(D_{b,t}).
\]

每个 CX 时长固定为 100 μs。门的前驱必须先完成；共用物理离子的门不能重叠；每 Trap 同时运行的 CX 不超过 K。CX DAG 从冻结的实际编译事件中提取，按逻辑量子比特保留门序。若 Skyline 在不同租户生命周期复用了同一物理离子，图构造器在前一租户的 CX 汇点与后一租户的根节点间加入保守的租户屏障，避免调度器错误地并行使用同一离子。这个屏障可能高估等待，但不放松放置约束。

对一个 Trap 的工作量 (G_t) 和增强后 DAG 的最长路径 (D_t)，使用下界：

\[
LB_K=\tau_{CX}\max_t\left(\left\lceil G_t/K\right\rceil,D_t\right).
\]

这是宽松下界，不替代列表调度或精确求解。列表调度采用剩余关键路径优先，并以稳定门 ID 打破平局；同一执行评价器用于所有算法。K 的含义仅是模型中的 Trap 执行槽位上限，不能解释成真实硬件的 Gate Zone 数。

实现位于 [common.py](src/common.py) 的 `build_batch_graph`、`list_schedule`、事件校验器和 Cutoff 检查，以及 [k_schedulers.py](src/k_schedulers.py) 的基线和联合搜索：

- **B0-K**：冻结 CircPack 批次和映射。
- **B1-K**：固定 B0 批次成员，只改 Trap 分配；不超过 8 个租户的批次穷举划分，较大批次使用 K-aware 贪心和单租户迁移。因此它是混合强基线，不是所有批次都全局最优。
- **B2-K**：按单租户 K-aware ListScheduler 成本降序排序，使用增量 Trap 成本做 LPT 分配。
- **B3-K**：B2-K 加批次内 Trap 局部调整及相邻批次 relocation/swap，是主要传统强基线。
- **A1-K**：自适应窗口联合选批和分 Trap；先以便宜代理成本排序候选，再对最多 8 个候选实际运行 ListScheduler；每批至多 6 个租户时对 Trap 划分穷举。
- **A2-K**：A1-K 加相邻批次局部调整，只接受降低两批 K-aware 成本的合法移动。
- **Legacy-Gate-LPT、Legacy-Fast-F**：只作为旧 K=1 排程在 K-aware 执行器中的对照。

α=170 仍按整电路越线语义。非末批满足总 CX 数达到或超过 α，且存在一个整电路作为越线电路，即移除最大电路后总量仍小于 α；末批允许不足 α。算法可重排批内顺序，但不拆分电路。K=1 直接走兼容回放路径，严格复现冻结排程；没有把这个兼容分支算作新 K-aware 搜索的验证。

精确 Oracle 位于 [exact_oracle.py](src/exact_oracle.py)：对小规模固定 Trap 子集使用 SciPy HiGHS 时间索引 MILP 求最短门级计划，再用子集动态规划联合选择整电路批次和 Trap 划分。Oracle 仅对指定 CX-only 模型、冻结 Skyline 放置和已证明最优的实例有效；超时实例保留为 `NOT_PROVEN`。

## 实验范围与复现条件

数据使用已冻结的 480 个队列、编译 CX-DAG 和历史排程快照，没有重新抽样。E1 对 480 队列、5 种冻结算法、K=1/2/3/4 做敏感性回放，共 9,600 条队列记录。E2 的新 K-aware 搜索使用 80 个分层冻结队列：16 个 workload/规模 strata 各取 5 个预先固定的种子，覆盖 N=20/50/100/200/150、uniform、homogeneous、heterogeneous 和 paper-small。每个队列以 8 种方法、K=2/3/4 比较，共 1,920 条队列记录。E2 不是完整 480 队列的新排程实验；早期 32 队列边缘种子结果保留在 `results/e2_edge32_*`，不混入 80 队列主结果。

统计使用逐队列配对相对改善 ((T_{base}-T_{test})/T_{base})，并以随机种子成簇做 4,000 次 Bootstrap，随机数种子 82513。E2 总体只有 10 个 seed cluster，单个 workload/规模子组通常只有 5 个；因此区间反映这组冻结样本的不确定性，不能替代更大独立种子验证。环境为 Python 3.10.12、NumPy 1.25.0、SciPy 1.11.1/HiGHS、NetworkX 2.5、Matplotlib 3.8.4，CPU-only。冻结输入 SHA-256、代码与依赖版本见 `results/metadata.json`、`results/frozen_input_sha256.txt` 和 `results/environment.txt`。

## E1：旧 Fast-F 排程在并行模型下退化

E1 只把旧的串行目标排程放入 K 并行评价器重放，不改批次和 Trap 映射。正值表示 Fast-F 比 CircPack 快。

| K | Fast-F 相对 CircPack 改善 | 成簇 Bootstrap 95% CI | 胜/平/负（480 队列） |
|---:|---:|---:|---:|
| 1 | 9.50% | [9.03%, 9.99%] | 421/59/0 |
| 2 | 5.28% | [4.79%, 5.77%] | 365/78/37 |
| 3 | −0.76% | [−1.43%, −0.19%] | 178/115/187 |
| 4 | −1.03% | [−1.74%, −0.42%] | 157/126/197 |

这验证了旧调度器优化串行 CX 总量时，K=3/4 下会丢失优势。它不是联合 K-aware 调度无效的证据。K=1 对 2,400 个方法/队列排程组逐批回归，最大 Makespan 差为 0；固定批次和映射时，2,400 组队列及 22,010 对批次在提高 K 后都没有 Makespan 回退。该单调性是本列表调度器对冻结输入的实测，不是任意列表调度器的普遍定理。

![冻结排程并行敏感性](figures/e1_frozen_sensitivity.png)

## E2：K-aware 联合排程结果

下表给出主要配对差值。`B0→A2` 是整体收益，`B1→A1` 衡量固定 CircPack 批次优化之后联合批次选择的增量，`A1→A2` 衡量局部 refinement，`B3→A2` 对比 K-aware LPT 加局部搜索。正值代表前者比后者慢，即后者更快。绝对节省列为基线相对测试方法的平均每队列节省量，单位 μs。

| K | 比较 | 平均改善 | Bootstrap 95% CI | 平均节省 (μs) | 胜/平/负 |
|---:|---|---:|---:|---:|---:|
| 2 | B0-K → A2-K | 7.40% | [6.29, 8.48] | 4,138 | 62/13/5 |
| 2 | B1-K → A1-K | 3.26% | [1.44, 4.56] | 2,450 | 51/21/8 |
| 2 | A1-K → A2-K | 0.19% | [0.08, 0.34] | 64 | 17/63/0 |
| 2 | B3-K → A2-K | 4.06% | [2.80, 5.22] | 2,958 | 52/21/7 |
| 3 | B0-K → A2-K | 4.36% | [3.21, 5.61] | 2,349 | 53/18/9 |
| 3 | B1-K → A1-K | 0.32% | [−2.45, 2.00] | 986 | 29/23/28 |
| 3 | A1-K → A2-K | 0.72% | [0.37, 1.40] | 185 | 27/53/0 |
| 3 | B3-K → A2-K | 2.43% | [1.07, 3.79] | 2,131 | 44/26/10 |
| 4 | B0-K → A2-K | 4.18% | [2.95, 5.45] | 2,275 | 50/19/11 |
| 4 | B1-K → A1-K | −0.02% | [−3.19, 1.85] | 874 | 30/22/28 |
| 4 | A1-K → A2-K | 0.72% | [0.36, 1.42] | 184 | 25/55/0 |
| 4 | B3-K → A2-K | 2.01% | [0.49, 3.47] | 1,961 | 44/24/12 |

A2-K 的平均 Makespan 分别为 K=2 的 52.14 ms、K=3 的 49.87 ms、K=4 的 49.82 ms；同一评价器下 B0-K 分别为 56.28、52.22、52.10 ms。A2-K 相对更简单的 B2-K（K-aware LPT）改善为 4.49% [3.23, 5.69]、3.69% [2.43, 5.15]、3.42% [2.06, 4.93]，均值和完整配对分布见 `results/e2_paired_comparisons.csv`。

![K-aware 方法分布](figures/e2_method_boxplots.png)

### 收益来自哪里

1. **Trap 负载均衡贡献明确。** 固定 CircPack 批次，只改 K-aware Trap 分配（B0→B1），K=2/3/4 已分别降低 4.05%、3.24%、3.37%，后两项的队列胜负情况见原始配对 CSV。这说明部分改善来自经典的 Trap 负载平衡，而不是联合搜索独有。
2. **联合选批的独立增量依赖 K。** 在 B1 固定批次并进行 K-aware Trap 优化后，A1 在 K=2 额外改善 3.26%，95% CI 不跨零；K=3、4 的点估计接近零，区间跨零。因而本轮证据支持 K=2 下的联合批次选择价值，未证明该机制在更高抽象并行度下仍稳定增加收益。
3. **相邻批次 refinement 的增量小。** A1→A2 在三个 K 上都是正向，但平均仅 0.19–0.72%，中位数为 0，且绝大多数队列相同。它不是主要收益来源。
4. **A2 超过强贪心，但搜索开销明显。** A2 相对 B3-K 在三个 K 上的成簇区间都高于零；然而小规模 Oracle 中 B3-K 与 A1/A2 的平均最优差距几乎相同。联合搜索有总体收益迹象，但尚未证明其普遍优于设计良好的经典局部搜索。

按工作负载看，K=2 的 A2 相对 CircPack 改善：uniform 13.69% [12.71, 15.07]（20/20 胜），paper-small 7.00% [6.02, 8.14]（19/20 胜），heterogeneous 5.71% [2.05, 8.94]（16/20 胜），homogeneous 3.20% [2.13, 4.26]（7 胜、13 平）。K=3/4 下 uniform 仍约 10.4%，homogeneous 仅约 0.4%；heterogeneous 的总体区间跨零。按 N 分组，K=2 的 N=100/150/200 分别改善 7.91%、7.69%、8.86%；N=20 为 4.77% [1.14, 8.40]。K=3/4 的 N=20 区间跨零，说明小队列稳定性仍不足。所有分组和胜平负数据均在同一配对统计表中。

![联合选批相对固定批次分配的增量](figures/e2_joint_choice_gain.png)

## 服务并行度与依赖机理

在 80 个队列的均值上，A2-K 的槽位利用率为 K=2 的 88.33%、K=3 的 64.80%、K=4 的 48.98%；B0-K 分别为 81.81%、62.11%、47.02%。这里的“槽位利用率”按 CX 服务量除以两个 Trap 的 K 个模型槽位计算，不是设备 Gate Zone 利用率。A2 平均每队列批次数为 9.39、9.38、9.40，B0 为 9.28；由于模型不含批次 reset/cooling，不能忽略这些额外批次在真实系统中的潜在代价。

A2 的空闲槽位诊断显示，K=2/3/4 下分别有 64.82%、76.36%、80.22% 的空闲槽位时间归于依赖未就绪；归于物理离子冲突的比例为 0.04%、1.23%、1.56%。提高 K 后，主要瓶颈由槽位数转向电路依赖并非空间门数。固定相同 Trap 映射并强加同 Trap 租户完整串行屏障的反事实比较中，正常合法交错执行在 K=2 平均节省 28.49 ms，80 个队列中 76 个为正、4 个为零。该反事实只隔离“允许门级交错”的机会，不等于可归因于联合批次选择的全部收益。

九个真实编译基准中没有任何一对具有完全相同的 Width/Depth/CX 签名，因此不声称完成了严格配对的同签名反例。仍可从真实 DAG 观察结构差异：`adder_n4` 有 10 个 CX、关键路径 6，模型 K=1/2 时间为 1,000/600 μs；`3_17_13` 有 17 个 CX 且关键路径为 17，K=1 与 K=2 都是 1,700 μs。它说明 CX 总量相同并不能单独预测并行收益，但这些电路例子并未匹配宽度与深度。

![不同 K 下的空闲槽位归因](figures/e2_idle_reasons.png)

## 小规模联合 Oracle

Oracle 在 9 个已证明最优的“队列 × K”实例上对批次成员、Trap 划分和门级执行做了联合比较。按这些有限实例统计，B0-K 平均最优差距 9.73%、最大 26.92%；B1-K 为 0.79%、最大 7.09%；B2-K 为 1.21%、最大 7.09%；B3-K 为 0.43%、最大 3.85%；A1-K 和 A2-K 都为 0.43%、最大 3.85%。样本很小，不能据此推断一般最优性；但在这些实例里，A2 并未比 B3 更接近 Oracle。

一个有信息量的真实租户组合由冻结 `holdout_s70001_n20_uniform` 中 8 个租户组成，总计 276 CX。在 K=4 下，Cutoff 要求至少两个批次；联合 Oracle 得到 12,700 μs。B0/B1/B2 为 13,600 μs，落后 7.09%；B3/A1/A2 均达到该最优值。这验证了联合批次与 Trap 优化能修复一个具体次优决策，但也显示简单的 K-aware 局部搜索已能消除该案例的差距。该组合属于诊断用精确实例，不计入 E2 统计均值。另一个 K=2 的 8 租户多批实例超时，状态为 `NOT_PROVEN`，不报告其最优差距。

Oracle 共 9 个联合最优排程组、10 个最优批次，独立回放 63 个启发式排程组、70 批及 5,292 个 CX 事件；检查器重算依赖、物理离子互斥、K 容量、操作完整性、Skyline 生命周期、α 边界与 Makespan。详情见 `results/oracle_results.csv`、`results/oracle_gate_events.jsonl` 和 `results/oracle_independent_validation.json`。

## 算法开销

重复 CPU 基准选择 4 个冻结队列（N=20 uniform；N=50/100/200 heterogeneous，seed 70008），每个队列/K 预热一次、计时三次，并随机交错队列/K bundle。下表为 A2-K CPU 毫秒的中位数/P95：

| N | K=2 | K=3 | K=4 |
|---:|---:|---:|---:|
| 20 | 928 / 932 | 911 / 913 | 930 / 932 |
| 50 | 1,558 / 1,596 | 1,432 / 1,453 | 1,439 / 1,444 |
| 100 | 2,976 / 3,039 | 3,234 / 3,280 | 3,224 / 3,251 |
| 200 | 6,444 / 6,604 | 6,470 / 6,534 | 6,461 / 6,576 |

这些计时排除编译器、MTS、事件导出和文件 I/O，但仅有 4 个固定队列；同一次方法构造中的 KCostOracle 缓存在 B1/B2/B3 间共享，方法调用顺序固定。因此它是当前实现成本的重复测量，不是完全隔离、全样本 CPU 基准。候选窗口每批最多 12 个，最多保留 8 个候选做真实 ListScheduler；E2 的 A1 在每个 K 下约评估 3,100 个候选、实际枚举约 28,000–29,500 个，整组列表调度成本缓存命中率约 77%；当前 `lower_bound_prunes` 为 0，实际剪枝主要来自候选预算，而不是下界。完整诊断见 `results/e2_search_diagnostics.json` 和 `results/e2_cpu_benchmark_*`。

一个 N=200、K=2 的异质队列上，A2-K 模型 Makespan 为 62.8 ms，B3-K 为 67.1 ms；A2 额外 CPU 约 651 ms，简单按此模型差值估算需约 152 次相同排程复用才能摊平这部分额外 CPU。这只是 CX-only 离线模型估算，不包含基线编译成本、真实批次重置或设备作业服务时间，不能解释为云端端到端收益。适用形态更接近离线排程、多次重复执行，而非单次在线调度。

## 正确性、可复现性与边界

最终 E2 独立检查通过：1,920 个队列排程组、17,937 个批次、189,600 条 placement；对 5,223 个保存事件组、872,304 个 CX 事件独立重放，检查电路恰好一次、门数、整电路 α 语义、Trap/映射、Skyline 生命周期、DAG 前驱、共享离子互斥和每 Trap K 上限。Oracle 独立检查、K=1 回归和单元测试均通过；9 个单元测试覆盖串行链、独立门、跨租户共享槽位、同离子互斥、Skyline 离子复用、K 单调性和 MILP 小例。

本轮**没有**运行 MTS/QCCDSim、Shuttle、Reset/Cooling、1Q、测量或 Fidelity。执行时延 100 μs 是统一模型输入，并非从这轮实验校准的设备操作时延；K 也不是硬件并行配置。CX 投影忽略 1Q 与测量操作。由此，Makespan、槽位利用率和收益全部是 K-aware CX-DAG 算法模型指标，不是完整 QCCD 物理执行结果。`results/e2_event_traces_sample.csv.gz` 只保存每种方法首批抽样队列的详细轨迹；队列、批次、placement、验证记录则完整保存。

复现入口为 `./experiments/servicepack_k_parallel/run_all.sh`；Python 虚拟环境可用 `./.venv-repro/bin/python`。长任务按 16 队列 chunk 持久化，详细方法和数据文件列于 [README.md](README.md)。主要结果文件：

- `results/e1_queue_metrics.csv`、`e1_paired_comparisons.csv`：480 个冻结排程的 K 敏感性。
- `results/e2_queue_metrics.csv`、`e2_batch_records.csv`、`e2_placements.csv`：80 个队列的逐队列、逐批与 placement 结果。
- `results/e2_paired_comparisons.csv`：总体及按 N/profile 的配对统计和置信区间。
- `results/e2_validation.csv`、`e2_independent_validation.json`、`oracle_independent_validation.json`：独立合法性验收。
- `results/e2_cpu_benchmark_repeats.csv`、`e2_cpu_benchmark_summary.csv`：重复 CPU 测量。
- `results/oracle_results.csv`、`oracle_subproblems.csv`：精确性状态、求解边界与最优差距。

## 与相关工作的关系

CircPack 采用 Width×Depth 几何装箱和 α 门数截断，本实验关注其目标扩展到 CX-DAG 与每 Trap 并发容量后的批次选择和 Trap 分配；本实验不是 CircPack 的物理复现替代品。[CircPack](https://arxiv.org/abs/2512.20554)

多电路共置已有广泛研究。QuMC 研究 NISQ 设备上的并行多编程并考虑拓扑及串扰；“Resource-aware scheduling of multiple quantum circuits on a hardware device”以布局质量、邻接关系和噪声为目标给出 ILP 与贪心策略；QOS 探索兼容性多编程和时间调度；HyperQ 通过量子虚拟机提供硬件隔离和空间/时间复用。[QuMC](https://quantum-journal.org/papers/q-2023-02-16-925/), [Resource-aware scheduling](https://arxiv.org/abs/2407.08930), [QOS](https://www.usenix.org/conference/osdi25/presentation/giortamis), [HyperQ](https://www.usenix.org/conference/osdi25/presentation/tao)

QCCD 相关的多区 shuttle 编译研究会显式处理离子移动、区间结构和依赖门并行，但解决的是物理运输编译问题，不等同于本实验的 Trap-local 多租户批次联合搜索。[Orchestrating Multi-Zone Shuttling](https://doi.org/10.1109/QCE65121.2025.00119)

因此当前可主张的区别仅是一个受限的算法研究对象：用真实编译 CX-DAG 的 ListScheduler 成本联合挑选 Trap-local 租户批次和 Trap 划分，并遵守 Skyline 离子生命周期与 CircPack α 语义。由于 K 未映射到可信硬件资源、候选搜索方法与已有多编程/调度工作有重叠，不能声称“首次”或已确认顶会级创新。

## 最终判断与下一步

在算法模型内，K-aware 调度确实修复了旧 Fast-F 在 K=3/4 下的目标失配，并在强 B3-K 基线之上保留了 2.01–4.06% 的平均配对收益，且 80 队列总体 Bootstrap 区间为正。联合批次选择的独立收益主要出现在 K=2；K=3/4 下不能证明其超过固定批次最优/近优 Trap 分配。A2 的局部 refinement 稳定但量级小，CPU 搜索成本不适合单次在线作业。

后续最有价值的三项工作：

1. 从明确 QCCD 架构或 MTS 配置导出可验证的并行执行区、离子容量、Gate/运输互斥和校准时延，把抽象 K 替换为真实约束后重算，并明确模型能否交错执行多个独立 CX。
2. 以 K=2 下均值改善最明显的 uniform/paper-small 队列为起点，扩到全部冻结 480 队列及至少 30 个未参与调参的种子；同时控制 B3 搜索预算，测试收益置信区间与最差队列。
3. 针对高 CPU 成本做增量 DAG 成本缓存、候选剪枝和小规模 Oracle 指导的预算校准，再评估 Reset、冷却和完整门集是否改变批次数收益；不得直接套用未校准参数。

在完成第 1 项前，**PIVOT** 比 GO 更符合证据：继续研究 K-aware co-scheduling，但下一阶段应先做硬件约束映射与搜索成本压缩，再决定是否扩展为系统论文。
