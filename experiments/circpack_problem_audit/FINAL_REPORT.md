# 原始 CircPack 的算法局限与优化方向

## 审计范围与证据边界

CircPack 将一批电路视为二维矩形：宽度为电路 qubit 数，长度为编译深度；算法在每个 trap 的 qubit-time 平面内放置矩形，以降低批次 makespan，再以 2Q gate cutoff 限制批内工作量。多模块场景先把电路分给不同 worker。论文称其算法为 Skyline packing 和 Trap-aware packing，并在 Table 4 使用 20 qubits、2×10 traps、α=170。原论文及期刊版本见 [arXiv v2](https://arxiv.org/abs/2512.20554) 与 [IEEE TQE DOI 10.1109/TQE.2025.3632540](https://doi.org/10.1109/TQE.2025.3632540)。

本地 Git 没有上游 CircPack remote，也没有作者发布的实现快照；公开检索没有找到可审计的作者代码。因此不能把本仓库复现代码说成原作者源码。下面的源码行号指向本地复现，它对应论文伪代码的可运行解释；缺陷判断以论文公开的算法决策为准，不能证明未公开实现必然具有相同代码行为。

| 论文决策 | 本地对应实现 | 可审计行为 |
|---|---|---|
| Algorithm 1：把电路分给当前负载最小的 worker，负载按 width×depth 累加 | [`_assign_workers`](../../circpack/schedulers.py#L121) | 按输入队列顺序分配；估算量只有面积，没有调用 worker 内 Skyline、cutoff 或真实批次 makespan。 |
| Algorithm 2：按 width 降序逐个选择 trap 与 qubit 起点 | [`_circpack_worker`](../../circpack/schedulers.py#L23)、候选次序 [`(start, trap, qlocal)`](../../circpack/schedulers.py#L35) | 只看当前 skyline 的最早可用位置；同起始层优先较小 trap 和较小 qubit 起点。电路必须完整放进一个 10-qubit trap。 |
| 达到 α 后结束当前批次并清空 skyline | [`cutoff` 分支](../../circpack/schedulers.py#L49) | 先放整个电路，再检查累计 2Q 门数；批次 makespan 串行累加。 |
| Makespan、利用率、LRF | [`schedule`](../../circpack/schedulers.py#L131) | Makespan 取 worker 完成层数最大值；面积利用率按总 width×depth 除以设备 qubit-time；LRF 用串行深度和 makespan 计算。 |

论文 Algorithm 2 的伪代码还有初始化及索引表达不一致：例如 `mini` 初值为零却与非负候选比较、时间与 qubit 轴索引混用，以及重置 skyline 后再取最大深度等。复现代码按正文语义修复了这些点。由于上游源码缺失，无法判断这些是排版错误还是原实现也存在的问题；它们不作为本文三个研究方向的证据。

Table 3 含 14 个 benchmark，宽度为 2–18；Table 4 的单 trap packing 输入来自 8 个小电路。当前实现对宽度超过 10 的电路直接拒绝，符合“单电路留在一个 trap 内以避免 shuttle”的限制，但也意味着较宽 Table 3 电路没有进入这组装箱实验。本文不把扩展到跨 trap 电路列为优化结果，因为那会改变原问题的运输约束。

## 实验设计与复现

主实验直接使用论文 Table 3 公布的 width、depth、2Q gate count，避免把本地 pytket pass 与论文深度差异混入算法归因。输入池为 Table 3 的八个小电路，按固定种子均匀有放回抽样；这些新队列与论文未公开的随机队列不相同，结果不能拿来替代 Table 4 的论文数值。为检验深度指标敏感性，另保留以本地 `compiled_metrics.csv` 运行的同类结果。

设备配置为 20 qubits、trap 容量 `[10,10]`、α=170。CP-SAT 单线程、随机种子 0；只用 CPU。输入仅使用 Table 3 的 width/depth/2Q gate 三项汇总特征，不重放 QASM gate dependency，也不模拟物理操作。Makespan 以论文定义的电路深度层计，不是 μs。所有放置都检查单 trap 容量、映射连续性、每个 qubit 的时间区间不重叠和作业恰好执行一次。Skyline 精确 oracle 使用每个物理 qubit 的 `NoOverlap` 约束；worker oracle 穷举 2-worker 的所有分配，并在每个 worker 内复用同一 CircPack 启发式；cutoff oracle 对宽度排序后的连续批次边界做动态规划。三种比较均保持相同队列和内层 Skyline 逻辑。CP-SAT 只有在证明 `OPTIMAL` 时才记入结果，否则脚本报错。

运行入口为 [`audit_experiments.py`](audit_experiments.py)，依赖锁为 [`requirements-audit.txt`](requirements-audit.txt)。环境为 Python 3.10.12、OR-Tools 9.10.4067、Intel i7-13700H、CP-SAT 单线程；输入表 SHA256、Git commit、种子和逐项结果写入 [`experiment_summary.json`](results/experiment_summary.json)。复现命令：

```bash
cd /root/projects/circpack
python3 -m venv .venv-audit
.venv-audit/bin/python -m pip install -r experiments/circpack_problem_audit/requirements-audit.txt
.venv-audit/bin/python experiments/circpack_problem_audit/audit_experiments.py
```

原始数据及完整轨迹：[`worker_assignment_raw.csv`](results/worker_assignment_raw.csv)、[`worker_assignment_traces.json`](results/worker_assignment_traces.json)、[`skyline_placement_raw.csv`](results/skyline_placement_raw.csv)、[`skyline_placement_traces.json`](results/skyline_placement_traces.json)，以及 N=20/100/200 的 [`cutoff_boundary_n20_raw.csv`](results/cutoff_boundary_n20_raw.csv)、[`cutoff_boundary_n100_raw.csv`](results/cutoff_boundary_n100_raw.csv)、[`cutoff_boundary_n200_raw.csv`](results/cutoff_boundary_n200_raw.csv) 和对应 `_traces.json`。编译指标敏感性数据保存在 [`compiled_metrics_sensitivity/`](results/compiled_metrics_sensitivity/)。

## 三个优化方向

### 1. 用排程成本替代面积负载做多 worker 分配

**问题与根因。** Algorithm 1 的 width×depth 适合做粗略工作量估计，但两个面积相近的 worker 队列可能有完全不同的长深电路分布、trap 空洞和 α 批次切分。当前实现在线把每个到达电路放给面积负载最小的 worker，不对候选加入后的 worker makespan 做评估。[实现位置](../../circpack/schedulers.py#L124)

**实验依据。** 对 30 个固定种子、每队列 12 个实际小 benchmark 电路、2 workers 穷举 `2^11=2,048` 种非对称分配。基线平均 makespan 为 38.47 层，分配 oracle 为 37.30 层，平均下降 **2.65%±5.77%**；9/30 队列有收益，中位数为 0。最大案例 seed 20554 从 52 降到 39 层（**25%**），面积利用率从 56.54% 升到 75.38%。相同的内层 Skyline 在两边都使用。该队列的输入和两个 worker 的作业列表在轨迹 JSON 中可查。

**优化方案。** 为每个待分配电路估计其加入各 worker 后的真实排程代价，至少用当前 trap skyline、该 worker 的预计 cutoff 余量和候选电路深度构造状态；以最小化最大 worker 完成层数作为决策目标。实际算法可先对最大工作量电路做有限宽度的分支定界或束搜索，避免穷举所有分配。

**相关工作与新颖性。** QuMC 使用并行度管理器决定同时运行的电路数，并结合 qubit 分区和串扰约束；HyperQ 把程序放入时空 bin packing 的 qVM 批次中。[QuMC](https://doi.org/10.22331/q-2023-02-16-925)、[HyperQ/OSDI 2025](https://www.usenix.org/conference/osdi25/presentation/tao)。这些工作已经覆盖“按实际并行排程而非单一面积分配”的大方向，但其硬件模型不是 CircPack 的独立 QCCD worker 集群。将 trap packing 与门数 cutoff 的估计代价用于跨 QCCD worker 负载均衡，是较窄的差异点，尚未构成已确认的新颖性。

**可行性与判断：CONDITIONAL GO。** 现有 CPU 可做有限候选搜索；但小队列穷举平均耗时约 0.42 秒，基线排程仅约 0.26 毫秒。收益中位数为零，单独作为主要研究方向证据偏弱。适合并入 cutoff 感知分配方案，不建议先投入大规模通用 solver。

### 2. 为 trap-local Skyline 增加全局放置选择

**问题与根因。** Algorithm 2 每次只最小化当前矩形的起始层，然后按 trap、qubit 起点打破平局。它不衡量本次选择会不会把可用 qubit 区间切碎，也不看尚未放入的长深电路。[候选选择位置](../../circpack/schedulers.py#L33)。因此局部最早落点不一定使整批矩形最早完成。

**实验依据。** 对 100 个随机队列，每队列 5 个小电路；总 2Q 门数均小于 170，因此没有 cutoff，完全隔离单批放置决策。CP-SAT 枚举合法 trap、连续 qubit 区间和起始层，并证明最小 makespan。平均 makespan 从 32.81 降到 32.48 层，平均改善 **0.96%±4.49%**；只有 7/100 个队列改善，中位数为 0。seed 20569 的五电路队列（`3_17_13`、`adder_n4`、三个 `4mod5-v1_22`）中，局部 Skyline 让深度 23 的 3-qubit 电路等到第 13 层开始，批次完成于第 36 层；精确放置把它移到 qubit 起点 1、从第 0 层开始，并把另外的电路移到 trap 空余区，完成于第 26 层，利用率从 49.44% 提到 68.46%。

该具体反例也依赖复现实现以 `(start, trap, qubit_start)` 进行等候选打破平局；论文伪代码没有完全规定这个平局规则。它证明了该可运行解释存在次优实例，不能据此断言未公开的作者实现一定产生同一布局。

**优化方案。** 采用只改变部分位置的 bounded lookahead：保留原始最早启动候选，再对少数关键电路尝试有限个 qubit 区间与 trap 组合；用剩余电路的最小可行完工层作为估值。可由空闲区间碎片率或当前长尾深度触发搜索。CP-SAT 结果只作为小队列上界，不建议直接把精确 solver 放进线上路径。

**相关工作与新颖性。** Keszöcze、Mohammadzadeh 与 Wille 已用 SMT 为单个离子阱电路联合优化 qubit 初始位置、gate 位置、routing 和 gate 顺序，目标是最少 time steps；HyperQ 也显式做时空 bin packing。[Exact Physical Design for Ion-Trap Architectures, DATE 2021](https://doi.org/10.23919/DATE51398.2021.9474188)、[HyperQ](https://www.usenix.org/conference/osdi25/presentation/tao)。本实验问题规模较窄：独立多租户矩形、每电路不可跨 trap、固定深度。由于大方向已有 exact physical design 和时空 packing 覆盖，创新性风险较高；可能的差异只能建立在 QCCD 双 trap 的可解释快速 lookahead 与稳定大队列收益上。

**可行性与判断：CONDITIONAL GO，优先级低于方向 3。** 所有 100 个精确实例均由 CP-SAT 证明最优，solver 中位耗时约 31 毫秒、最大约 0.59 秒，CPU 可行；但只 7% 随机队列显著受益，均值小于 1%。若未来观察到真实 workload 的此类宽深组合频繁，再开发触发式 lookahead；目前不足以单独支撑一项改进主张。

### 3. 在 α 门数包络内联合选择 cutoff 边界

**问题与根因。** 原规则在累计 2Q 门数首次达到 α 时立即关批，下一批从空 skyline 重启。[实现位置](../../circpack/schedulers.py#L49)。它把“每批门数预算”和“第一次越线就切批”绑定为一个决定，未考虑多放入一两个电路是否能让批次间的深度与 trap 空间更匹配。相同输入中，批次 makespan 是串行相加，因此错误边界会跨多个 epoch 累积。

**优化方案。** 对 width 降序后的原队列保持顺序，枚举连续片段 `[i,j)` 的门数和同一 Skyline makespan，做 `DP[i] = min_j(T(i,j)+DP[j])`。非末批要求门数至少 α；为严格保留论文“整电路放置后才检查”的最大越线量，批次上限取 `α + max_job_2Q - 1`。本 benchmark 最大单电路为 30 个 2Q 门，因此合法包络为 **170–199**；末批不要求达到 170。DP 不改变 mapping、trap 容量或批内 Skyline，只选择边界。[动态规划实现](audit_experiments.py#L256)。

**实验依据。** 每种队列规模均对 seed 20554–20583 的 30 个队列运行；论文 Table 3 输入参数下：

| 队列 | 基线 makespan | 边界 DP | 平均改善 | 提升队列数 | 利用率 | 平均 cutoff |
|---:|---:|---:|---:|---:|---:|---:|
| 20 | 111.37 层 | 106.27 层 | 4.76%±5.12% | 18/30 | 75.66% → 79.56% | 1.00 → 0.93 |
| 100 | 538.57 层 | 513.33 层 | 4.68%±2.11% | 30/30 | 78.13% → 81.98% | 6.43 → 6.17 |
| 200 | 1084.73 层 | 1024.73 层 | 5.53%±1.80% | 30/30 | 77.97% → 82.54% | 13.57 → 12.97 |

N=200 的 seed 20554 单队列从 1110 层降到 1036 层，闭合批次数从 14 减到 13；两个方案的闭合批次门数都落在 170–199。N=200 的边界 DP 平均耗时约 0.195 秒，原始 Skyline 约 2.7 毫秒。开销明显增加，但对离线队列构建仍在亚秒范围。

**解释限制。** DP 允许首次越过 170 后继续加入电路，只要总量仍不超过 199。若把论文伪代码理解成“到 α 必须立即 reset”，DP 就改变了触发策略；若 α 表示每个批次允许的 2Q 门数包络，它保留了原算法单电路 overshoot 的上界。需要先从作者实现或校准过的 fidelity 数据确认哪种语义才是目标。当前结果是层数 makespan 的逻辑实验，不代表物理时间、shuttle 或 fidelity 提升。

**相关工作与新颖性。** Bhoumik 等人已将多电路集合分批，并用 ILP 同时考虑 layout quality、fidelity 和批次数；HyperQ 的时空 bin packing 也会组成复合批次。[Resource-aware scheduling of multiple quantum circuits](https://arxiv.org/abs/2407.08930)、[HyperQ](https://www.usenix.org/conference/osdi25/presentation/tao)。因此“批次全局优化”本身不是新点。公开检索未发现直接等价的“CircPack 两个 10-qubit trap、按 α=170 2Q gate 包络优化串行批次层数”表述，但该交集还不足以确认新颖性；研究贡献需明确算法复杂度、预算语义和相对现有 ILP/时空 packing 的实质差异。

**可行性与判断：GO 做小规模后续研究，创新性仍需核实。** 收益在 N=100/200 的 60 个样本中全部为正，均值约 4.7–5.5%，且优化 DP 对 N=200 只需约 0.2 秒。该方向的问题、基线和受控算法变量最清楚，值得先做更大负载、固定 gate budget 与 fidelity 验证。

## 文献查重与方向比较

检索覆盖 CircPack 精确标题与关键词，以及 arXiv、IEEE Xplore/TQE、Google Scholar、Semantic Scholar、DBLP、ACM DL、USENIX OSDI 和 IEEE QCE 公开索引。没有发现另一个 CircPack 实现或直接逐项复现本处 α 边界策略的公开工作；这不是“已证明没有等价研究”。最接近的公开路线已分别覆盖量子多程序分区和串扰（QuMC）、时空 qVM bin packing（HyperQ）、多电路批次与 fidelity-aware layout（Bhoumik 等），以及单电路离子阱 exact physical design（Keszöcze 等）。此外，QCE 2025 的 online fault-tolerant QMP 已研究动态作业到达和 defragmentation，但其 lattice-surgery 资源模型不同。[Online Job Scheduler for Fault-tolerant Quantum Multiprogramming](https://arxiv.org/abs/2505.06741)。

| 方向 | 实证改善空间 | 稳定性 | 最近邻覆盖 | 实现风险 | 判断 |
|---|---:|---|---|---|---|
| Worker 分配改用实际 pack cost | 平均 2.65%，极端 25% | 9/30，median 0 | 一般多程序/负载均衡已较成熟 | 精确分配开销高 | CONDITIONAL GO，适合作为联合优化子项 |
| Trap-local Skyline lookahead | 平均 0.96%，极端 27.78% | 7/100，median 0 | Exact ion-trap physical design 与 HyperQ 高度相邻 | exact search 仅适合小队列 | CONDITIONAL GO，当前 NO-GO 作为单独主线 |
| α 包络内动态选择边界 | N=100/200 平均约 5% | 60/60 队列改善 | 批次 ILP、时空 bin packing 已覆盖大概念 | 需确认 α 语义与真实 fidelity | GO 做 pilot，投稿新颖性待核实 |

使用本地 pytket 指标而非论文 Table 3 深度时，N=200 的 cutoff 边界平均改善为 6.25%±2.03%，N=100 为 5.14%±2.60%；趋势与 Table 3 参数一致。Skyline 精确参考的改善率对深度指标更敏感，进一步支持只把它列为次要方向。敏感性文件保留于 `results/compiled_metrics_sensitivity/`。

## 推荐

如果只能选一个，建议继续研究 **α 门数包络内的 cutoff 边界优化**。它在原始 CircPack 的批次形成决策上动刀，能保持电路顺序、mapping、trap 容量和批内 Skyline 不变，因而容易用逐批轨迹解释收益；大队列上收益稳定，CPU 开销也可接受。

最小下一步是：先用作者实现或论文补充材料澄清 α 是首次越线即 reset 还是单批门数上限；随后为 N=20/100/200 保留相同队列，比较立即越线、DP 边界和小规模穷举 oracle；在同一 MTS/QCCDSim 配置下验证每批真实操作数、Shuttle、fidelity 和 reset/cooling 边界，不引入未校准噪声模型。若真实 fidelity 要求使可延迟空间消失，或加入 batch/reset 开销后 makespan 优势消失，则停止该方向；否则再比较 DP 与已有 batch ILP/时空 packing 的算法差异和复杂度。
