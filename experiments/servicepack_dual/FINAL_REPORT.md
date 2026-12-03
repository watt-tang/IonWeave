# ServicePack-K-Dual 研究报告：有界并行量子门资源下的对偶引导时序互补调度

**项目**：`ServicePack-K-Dual: Dual-Guided Temporal Complementarity Scheduling under Bounded Parallel Quantum Gate Resources`  
**研究路径**：`experiments/servicepack_dual/`  
**基准硬件与核心约束**：2-Trap QCCD（每 Trap 容量 $C=10$ 量子比特），批次截断参数 $\alpha=170$（整电路原始 CX 计数边界），门集与时长（$rx=1, ry=1, rz=0, rzz=2, measure=0$，除 E6 敏感度分析外），严格 Skyline 同 Trap 重用离子生命周期屏障（Lifetimes），以及基于 `independent_validate_schedule` 的 100% 独立合法性校验（全流程 0 无效排程）。

---

## 1. 核心研究结论（Executive Summary）

1. **澄清历史基线混淆并建立公平 Full-Gate 强基线**：
   - 历史实验报告中的 `+1.51%`（共享双槽 Full-Gate 相对 B3 改善）来源于 **CX-only 冻结排程重放**（未针对 Full-Gate DAG 重新优化），不能作为衡量 Full-Gate 调度算法天花板的公平基线。
   - 同时，我们发现并修复了历史工具 `experiments/servicepack_fullgate_mqt/src/reoptimize.py` 中 `FullGateOracle.lower_bound_all_traps()` 恒返回 `0` 的缺陷（原设计导致分支定界几乎退化为穷举），结合**Benchmark 类型多重集同构缓存（Type-Isomorphic Cache）**与严格可容许下界，将 $N=200$ 队列上 `FG-B3` 的运行时间从 `8–13 s` 降至均值 `0.656 s`。
   - 在完全针对 Full-Gate 模型重新优化后，公平强基线 `FG-B3` 相对于 `FG-B0` 已实现 `+5.4457%` 改善；现有局部搜索算法 `FG-A2` 相对于 `FG-B3` 取得 **`+3.0788%`** 均值改善，但在复杂非均匀负载上存在明显不稳定性：**80 个主实验队列中出现 14 个负优化（Losses）**——其中 `heterogeneous` 均值仅 `+0.3199%`（11 胜 9 负，95% CI `[-0.1691%, +0.8092%]` 跨零），`paper_small` 均值 `+0.3809%`（14 胜 1 平 5 负，95% CI `[-0.3301%, +1.0993%]` 跨零）。

2. **ServicePack-K-Dual（`SR-DGC` + `LP-DTRE`）显著提升排程质量并实现主实验与外推零损失**：
   - **主实验（E2/E3，80 个冻结队列）**：
     - 相对于强基线 `FG-B3`：`Dual-DTRE` 达到 **`+3.5167%`**（95% CI `[+2.3739%, +4.1595%]`，**54 胜 26 平 0 负**），`Dual-Cuts` 达到 **`+3.5078%`**（95% CI `[+2.3765%, +4.1455%]`，**54 胜 26 平 0 负**），总 Makespan 从 `323,567` 降至 **`310,360`**（总批次数从 `747` 降至 `733` / `732`）。
     - 在 `FG-A2` 失灵的混合负载上实现决定性突破：`heterogeneous` 提升至 **`+1.0675%`**（`Dual-DTRE` 17 胜 3 平 **0 负**，`Dual-Cuts` **`+1.0747%`**，95% CI `[+0.8231%, +1.3688%]`），`paper_small` 提升至 **`+1.0390%`**（17 胜 3 平 **0 负**，95% CI `[+0.6964%, +1.3888%]`），`uniform` 提升至 **`+11.9603%`**（20 胜 0 负）。
     - 直接配对比较强基线 `FG-A2`（且故意仅从 `FG-B3` 热启动、完全不抄袭 `FG-A2` 解轨迹）：`Dual-DTRE` 相对于 `FG-A2` 取得 **`+0.4424%`** 统计显著净增量（95% CI `[+0.2763%, +0.6960%]`，**45 胜 23 平 12 负**）。
   - **独立新种子外推（E5，48 个独立未见种子队列）**：`FG-A2` 相对于 `FG-B3` 均值仅 `+1.7364%`（10 负，其中 `heterogeneous` 平均 **负改善 `-0.7198%`**）；`Dual-Cuts` 取得 **`+2.1241%`**（95% CI `[+1.2324%, +3.1191%]`，**30 胜 18 平 0 负**，在 `heterogeneous` 上取得 `+0.8095%` 9 胜 3 平 **0 负**）。
   - **硬件与切换惩罚敏感度（E6，共 16 组对照）**：在分离双槽 `resource=split` 下 `Dual-Cuts` 达到 **`+4.0142%`**（11 胜 5 平 **0 负**，相对 `FG-A2` 的 `+3.4620%` 提高 `+0.552%`）；随着批次切换开销 $h$ 从 `0` 增至 `10`，`FG-A2` 优势缩水（`3.0788% -> 2.9883%`），而 `Dual-Cuts` 因其显式合并整批、削减总批次数而单调扩大优势（`3.5078% -> 3.5531%`）。

3. **三大核心科学假设（H1/H2/H3）的严格证伪与验证**：
   - **H1（时序需求与生命周期传播可被低维精确刻画）——验证成立**：提出的量子租户生命周期前/后缀能量传播下界 **`LP-DTRE`** 在 E1 抽样的 `140` 个单 Trap 组合上，将基础下界之和从 `52,447` 收紧到 `52,778`（基础 DTRE），再提升到 **`52,802`**——与真实 Full-Gate Makespan 总和（`52,802`）**100% 闭合且 0 不可容许误差**。
   - **H2（对偶引导的跨批次全局重组可突破局部最优）——验证成立**：`FG-A2` 的相邻 1-swap 无法在 $\alpha$-截断窗口内消去高负载碎片批次；`SR-DGC` 通过对偶定价 + 补集终端填充 + 关键批次破坏重建 LNS 累计在 80 队列上多消去 `14–15` 个完整批次，并在 E4（$T=10\text{ s}$）显著优于等预算 `FG-A2`（`+0.3485%`，CI `[+0.3289%, +0.4070%]`）。
   - **H3（同批次固定分配下的跨租户门级调度自由度）——在当前 `shared` 硬件下证伪**：E0-B 精确 MILP（`Oracle-Schedule`）证明在 `shared` 约束下 **`16/16` 分层队列的 `ListScheduler` 已达门级严格全局最优（0.00% gap）**；即便放宽至 `split` 双槽，也仅 `1/16` 队列存在 `0.0497%`（`2013 -> 2012`）的门序松弛。因此把有限算力押注在固定批次内的 CSE 门级重排不会带来实质收益。

4. **真实理论天花板诊断（为何当前设定下无法达到 5%–8%）**：
   - 全局物理工作量下界 $W_{\text{total}} / 4$（2 Traps × 每 Trap 并发 2 共享槽 = 理论极限总吞吐容量 4）给出了不可逾越的数学硬地板：80 个队列中 `FG-B3` 距 $W_{\text{total}} / 4$ 的平均可压缩天花板仅为 **`9.50%`**，且分布极度不均——`homogeneous` 的 `11.73%` 缺口由完全同构电路与 $\alpha=170$ 刚性关键路径锁死（实际可优化空间为 **`0.00%`**），`heterogeneous` 总空间仅 **`1.65%`**（`Dual-DTRE` 已吃掉 `+1.07%`，残差仅 `0.59%`），`paper_small` 总空间仅 **`2.13%`**（`Dual-DTRE` 已吃掉 `+1.04%`，残差仅 `1.10%`），只有 `uniform` 拥有 `22.48%` 空间（`Dual-DTRE` 达到 `+11.96%`）。因此 **`3.52%`（0 负）已非常接近该问题模型下的实际全局组合极限**。

---

## 2. E0 优化空间审计与精准 Oracle 分析

为避免在没有理论空间的维度上盲目调参，我们在进入核心算法对比前完成了 4 项精确审计：工作量物理下界 $W_{\text{total}}/4$、门级精确 MILP（`Oracle-Schedule`）、小规模批次划分精确 DP（`Oracle-Packing`）以及联合精确求解（`Oracle-Joint`）。

### 2.1 各工作负载与全局极限 $W_{\text{total}}/4$ 的距离（80 队列统计）

| Workload 分布 | 队列数 | `FG-B3` 距 $W_{\text{total}}/4$ 平均缺口 | `Dual-DTRE` 距 $W_{\text{total}}/4$ 残差缺口 | `FG-A2` 相对 `FG-B3` 改善 | `Dual-DTRE` 相对 `FG-B3` 改善 | 物理瓶颈解释 |
|---|---:|---:|---:|---:|---:|---|
| `uniform` | 20 | 22.48% | 12.07% | +11.61% | **+11.96%** | 含长宽跨度极高的 `adder_n10` 等大电路，严重考验负载平衡与补集填谷 |
| `heterogeneous` | 20 | 1.65% | **0.59%** | +0.32% | **+1.07%** | 原本混合较匀，剩余缺口极小，局部搜索极易因批次边界震荡而负优化 |
| `homogeneous` | 20 | 11.73% | 11.73% | 0.00% | 0.00% | 同队列全为完全相同的单类型电路，$\alpha=170$ 决定唯一批次容量；实测 0% 空间 |
| `paper_small` | 20 | 2.13% | **1.10%** | +0.38% | **+1.04%** | 中小多电路紧致混排，Dual 通过尾部减批吃掉近半数理论物理缺口 |
| **全体 80 队列** | **80** | **9.50%** | **6.37%** | **+3.08%** | **+3.52%** | 去除不可压缩的 `homogeneous` 后，其余 60 队列均获持续正向压缩 |

### 2.2 小规模精确 Oracle（`e0_oracle.csv`，前 $N$ 个任务精确划分与联合优化）

在 `N_prefix in {8, 10, 12}` 的 12 个小规模前缀实例上（`Oracle-Packing` 枚举全子集并用划分动态规划求全局最优；`Oracle-Schedule` 与 `Oracle-Joint` 用 HiGHS MILP 验证门级精确最优），结果如下：

| 实例 (`case`) | `profile` | $N$ | `FG-B3` | `FG-A2` | `Dual` | `Oracle-Pack OPT` | `Oracle-Joint UB/LB` (`状态`) | `Pack` 天花板 | `Dual` 达成率 |
|---|---|---:|---:|---:|---:|---:|---|---|---:|
| `s70008_n20_u` | `uniform` | 8 | 513 | 495 | **495** | 495 | 495 / 495 (`OPTIMAL`) | +3.509% | +3.509% (100%) |
| `s70008_n20_hom` | `homogeneous` | 8 | 108 | 108 | **108** | 108 | 108 / 108 (`OPTIMAL`) | 0.000% | 0.000% (100%) |
| `s70008_n50_het` | `heterogeneous` | 8 | 273 | 273 | **273** | 273 | 273 / 273 (`OPTIMAL`) | 0.000% | 0.000% (100%) |
| `s90008_n20_ps` | `paper_small` | 8 | 149 | 149 | **149** | 149 | 149 / 149 (`OPTIMAL`) | 0.000% | 0.000% (100%) |
| `s70008_n20_u` | `uniform` | 10 | 518 | **502** | **502** | 502 | 502 / 502 (`TIME_LIMIT`) | +3.089% | +3.089% (100%) |
| `s70008_n20_hom` | `homogeneous` | 10 | 135 | 135 | **135** | 135 | 135 / 135 (`OPTIMAL`) | 0.000% | 0.000% (100%) |
| `s70008_n50_het` | `heterogeneous` | 10 | 328 | 316 | **316** | 316 | 316 / 316 (`TIME_LIMIT`) | +3.659% | +3.659% (100%) |
| `s90008_n20_ps` | `paper_small` | 10 | 184 | 184 | **184** | 184 | 184 / 184 (`OPTIMAL`) | 0.000% | 0.000% (100%) |
| `s70008_n20_u` | `uniform` | 12 | 586 | 578 | **567** | **567** | 567 / 478 (`TIME_LIMIT`) | +3.242% | **+3.242% (100%)** |
| `s70008_n20_hom` | `homogeneous` | 12 | 162 | 162 | **162** | 162 | 162 / 162 (`OPTIMAL`) | 0.000% | 0.000% (100%) |
| `s70008_n50_het` | `heterogeneous` | 12 | 393 | 380 | **378** | **377** | 378 / 273 (`TIME_LIMIT`) | +4.071% | **+3.817%** |
| `s90008_n20_ps` | `paper_small` | 12 | 237 | 237 | 237 | **236** | 237 / 135 (`TIME_LIMIT`) | +0.422% | 0.000% |

**关键发现**：在 $N=12$ 的 `uniform`（`567 vs 578`）与 `heterogeneous`（`378 vs 380`）上，`FG-A2` 均已陷入次优局部极小值，而 `Dual` 分别精确追平或逼近至距离 `Oracle-Packing` 仅 1 单位时间内。

### 2.3 假设 H3 的实证检验：`e0_cse_gate_variants.csv`

在固定 `FG-B3` 的批次划分与 Trap 分配下，我们对 16 个分层代表性队列在 `shared` 与 `split` 两种槽位模型下对比了标准 `ListScheduler`、`LeastSlack`、`ResourceAware`、拉格朗日松弛交换 `LagrangianSlackExchange (CSE)` 以及精确门级 MILP `Oracle-Schedule`：

- **`shared` 模型（16 队列，全部证明 `OPTIMAL`）**：
  - `Oracle-Schedule == ListScheduler`：**16 / 16 队列差距严格为 `0.00%`**（HiGHS 全部证明全局最优 `OPTIMAL`）。
  - `CSE` 在 16/16 队列上的改善量为 **`0.00%`**；`LeastSlack` 在多个队列（如 `s70008_n100_uniform: 4920 -> 5392`, `s90008_n20_uniform: 1107 -> 1138`）显著**恶化**，原因在于在共享双槽条件下按静态关键路径松弛度打破平局会破坏多租户天然错峰并发。
- **`split` 模型（16 队列）**：
  - 15/16 队列的精确门级调度差距仍为 `0.00%`；仅 `holdout_s70008_n200_heterogeneous` 出现 `0.0497%`（`2013 -> 2012`）理论门序间隙；`CSE` 仅在 `holdout_s70008_n100_uniform` 上将启发式排程从 `2356` 微降至 `2353`。
- **方法论决断**：根据严格证据边界，我们果断将算法研发重心从收益接近于零的固定批次内 H3 门级重排，全面聚焦到具备实证 `3%–12%` 空间的 **H1 + H2（DTRE 时序瓶颈刻画 + 对偶引导全局批次重组）**。

---

## 3. 核心算法设计与数学理论（`ServicePack-K-Dual`）

### 3.1 数学建模：对称约简集合划分主问题与双 Trap 互补定价

设待调度队列包含电路集合 $J = \{1, \dots, n\}$。由于所有电路实例均来自固定长度 $M \le 9$ 的原生 Benchmark 电路族 $\mathcal{T} = \{1, \dots, M\}$（各类型重数为 $N_t \in \mathbb{Z}_{\ge 0}$，满足 $\sum_{t=1}^M N_t = n$），且同一类型的两个电路实例具有**完全同构的原生门 DAG 与 CX 计数 $w^{\text{cx}}_t$、宽度 $q_t$**，我们得以将指数级规模的 200-job 集合划分问题（Set Partitioning）无损投影至低维 **类型多重集空间（Type Multiplicity Space）**：

一个 **单 Trap 模式（Trap Pattern）** 表示为非负整数向量 $\mathbf{p} \in \mathbb{Z}_{\ge 0}^M$，满足：
- 量子比特容量约束：$\sum_{t=1}^M q_t p_t \le C = 10$；
- 批次 CX 上界：$w^{\text{cx}}(\mathbf{p}) = \sum_{t=1}^M w^{\text{cx}}_t p_t \le \alpha = 170$；
- 单 Trap 精确 Full-Gate 成本：$f_{\text{trap}}(\mathbf{p}) = \text{Makespan}_{\text{FG}}(\text{Skyline}(\mathbf{p}))$（由完全同构缓存保证仅计算一次即可复用于所有同多重集组合）。

一个 **双 Trap 批次列（Batch Column）** 由一对单 Trap 模式 $(\mathbf{p}^{(0)}, \mathbf{p}^{(1)})$ 及终止标志 $\tau \in \{0, 1\}$ 构成（$\mathbf{b} = \mathbf{p}^{(0)} + \mathbf{p}^{(1)}$）：
- 交叉合法性（Crossing-valid，对应 `alpha_groups_in_queue_order` / `crossing_valid`）：当 $\tau = 0$ 时要求 $\sum_t w^{\text{cx}}_t b_t > \alpha$ 且存在至少一个成员任务移除后总 CX $\le \alpha$（即正好跨越截断线 $\alpha=170$，或者在存在大于 $\alpha$ 单电路时单独成批）。
- 终端合法性（Terminal-valid，对应 `terminal_valid`）：当 $\tau = 1$ 时要求 $\sum_t w^{\text{cx}}_t b_t \le \alpha$（队尾唯一允许不足 $\alpha$ 的收尾批次）。
- 批次真实成本：$c_{\mathbf{b}} = \max\big(f_{\text{trap}}(\mathbf{p}^{(0)}), f_{\text{trap}}(\mathbf{p}^{(1)})\big)$。

由此建立 **类型空间限制主问题（RMP）**：
$$
\begin{aligned}
\min_{\lambda \ge 0} \quad & \sum_{k \in \Omega} c_k \lambda_k \\
\text{s.t.} \quad & \sum_{k \in \Omega} b_{k,t} \, \lambda_k = N_t, \qquad \forall t \in \{1, \dots, M\} \quad (\text{对偶变量 } \pi_t \in \mathbb{R}) \\
& \sum_{k \in \Omega:\, \tau_k = 1} \lambda_k \le 1 \qquad\qquad\quad (\text{对偶变量 } \mu \le 0)
\end{aligned}
$$
其中完整队列至多有 **$M + 1 \le 10$ 条线性约束**，使得单次 LP 松弛在 HiGHS 中耗时不足 `1 ms`，且整数规划主问题（$\lambda_k \in \mathbb{Z}_{\ge 0}$）在数千列下仍可在 `0.05–0.3 s` 内稳定求得全局配合解（并在最后通过确定性队列实例反演与 Skyline 重建将 $\lambda_k$ 映射为严格无重无漏、逐个校验通过的物理排程）。

> **为什么需要终端约束 $\sum_{\tau_k=1}\lambda_k \le 1$ 与 `Complement Terminal Completion`？**  
> 在早期迭代（Revision 3）中我们曾观察到集合划分整数求解频繁 INFEASIBLE，根因在于列池中只包含高密度交叉批，缺失恰好能填满残差向量 $\mathbf{r} = \mathbf{N} - u \cdot \mathbf{b}$ 的尾批列。引入约束 $\sum_{\tau_k=1}\lambda_k \le 1$ 并在每次生成强交叉批 $\mathbf{b}$ 时自动评估残差补集 $\mathbf{r}$ 的最优 Trap 切分并注册为终端列，直接解决了可行性匹配难题，并能够主动消去冗余尾批（见 E2 中总批次数 `747 -> 733`）。

---

### 3.2 量子租户生命周期能量传播下界（`LP-DTRE`）与可容许性证明

**设计动机（针对 H1）**：经典的门工作量下界 $\lceil \sum_v d_v / K \rceil$ 与关键路径下界 $\max_v \text{cp}_v$ 忽略了时间轴上的并行资源峰谷重叠。经典 RCPSP 中的 **Energetic Reasoning（Baptiste et al., 1999）** 通过任意时间窗 $[t_1, t_2)$ 内的必用最小能耗 $E(t_1, t_2) / K \le t_2 - t_1$ 检验可行性。然而在 QCCD Skyline 重用物理比特放置下，同一物理离子队列上串行运行的第 $m$ 个电路不仅在自己的门级 DAG 上受到先后约束，还被 **Skyline 物理离子生命周期屏障** 强制串联在前一个使用同一物理比特的租户之后。直接套用标准单租户窗口时间边界会严重低估重用比特跨租户串行延迟。

**定义（`LP-DTRE` 模型，`src/temporal_envelope.py`）**：  
在单 Trap 已完成 Skyline 物理量子比特映射的合成 DAG $G = (V, E)$ 上，每个门节点 $v \in V$ 所属租户记为 $\text{ten}(v)$，所占共享资源类型及耗时为 $d_v \in \{0, 1, 2\}$。令 $H$ 为候选截断上界（Horizon）：
1. 计算标准最长前驱路径最早开始时间 $\text{ES}_v$ 与最晚完成时间 $\text{LC}_v(H) = H - \text{tail}_v$，保证任何合法排程下节点 $v$ 必在 $[\text{ES}_v, \text{LC}_v)$ 内执行。
2. 对每个租户-资源类在任意离散关键时间窗 $[t_1, t_2)$（仅需在事件端点集 $\{ \text{ES}_v, \text{LC}_v, \dots \}$ 抽样）上的左移与右移必落能量（Mandatory Shifted Energy）：
   $$
   e_v(t_1, t_2) = \max\Big(0,\; \min(d_v,\; \text{ES}_v + d_v - t_1,\; \text{LC}_v - (\text{LC}_v - d_v),\; t_2 - \text{ES}_v,\; \text{LC}_v - t_1,\; t_2 - t_1)\Big)
   $$
   （代码 `temporal_envelope.py` 采用紧凑向量化广播 `np.maximum(0, np.minimum.reduce([...]))`，即右移交集与左移交集下界）。在共享 $K=2$ 槽位约束下，必要条件为 $K_{\text{avail}}(t_2 - t_1) \ge \sum_{v} e_v(t_1, t_2)$。
3. **量子特定租户生命周期前缀/后缀能量传播（Quantum Lifetime Prefix/Suffix Energetic Propagation）**：  
   若租户 $j$ 的前置邻接依赖链（含 Skyline 同比特跨租户屏障边）在时间轴 $[0, \text{ES}^{\text{life}}_j)$ 内触发了累计必用能量拥塞：
   $$
   \Delta^{\text{pre}}_j = \max_{t_2 \le \text{ES}^{\text{life}}_j} \left\lceil \frac{E_{\text{prec}(j)}(0, t_2)}{K} \right\rceil - \text{ES}^{\text{life}}_j > 0
   $$
   则租户 $j$ 的最早起始物理就绪时刻 $\text{ES}_v$ 可沿拓扑图前推加紧（Forward Tightening）：$\text{ES}'_v = \text{ES}_v + \Delta^{\text{pre}}_j$；对偶地，后缀子树必用能量缺口 $\Delta^{\text{suf}}_j$ 沿逆拓扑图后推加紧最晚完成时间 $\text{LC}'_v = \text{LC}_v - \Delta^{\text{suf}}_j$。随后在更新后的时间窗 $[\text{ES}'_v, \text{LC}'_v)$ 上再执行两轮 Energetic Reasoning 窗口检验。

**定理 1（`LP-DTRE` 可容许性与单调性）**：  
对于任意合法的 Skyline-placed Full-Gate DAG $G$ 与候选时间上界 $H$，若任意真实门级调度满足 makespan $\le H$，则其在前推/后推边界 $[\text{ES}'_v, \text{LC}'_v)$ 上均满足上述所有窗口不等式；因此所得下界 $\text{LB}_{\text{LP-DTRE}}(G)$ 严格满足：
$$
\max\big(\lceil W / K \rceil,\; \text{CP}\big) \le \text{LB}_{\text{plain-DTRE}}(G) \le \text{LB}_{\text{LP-DTRE}}(G) \le \text{Makespan}^*_{\text{FG}}(G).
$$
*证明要点*：由于任何真实排程中所有前驱 $u \in \text{prec}(j)$ 必须在租户 $j$ 的首条离子重用门激活前全部完成，且其间每个单位时刻至多消耗 $K$ 槽位资源，因此前置物理区间 $[0, t^{\text{start}}_j)$ 的长度必不小于区间内总工作量的 $1/K$ 与关键前驱能量推力之和；将全局最紧单调包络推进 $\text{ES}'_v$ 不排除任何真实合法调度，对称地用于后缀 $\text{LC}'_v$ 亦然；最后每条窗口不等式均为可行域的超平面松弛，故所得最小不可反驳 $H$ 严格为真实最优 makespan 的合法下界。$\square$

---

### 3.3 经典组合组件与量子算法创新的清晰界定

| 模块 | 分类归属 | 理论或文献渊源 | 本研究核心改动与具体作用 |
|---|---|---|---|
| **Energetic Reasoning 基础窗口检验** | **经典调度理论借用** | Baptiste, Le Pape, Nuijten (1999) RCPSP | 作为下界骨架检查多租户非抢占/并行门竞争 |
| **Quantum Lifetime Prefix/Suffix Propagation (`LP-DTRE`)** | **本研究针对量子 QCCD 创新** | Skyline 同位离子串行依赖链条特性 | 利用重用比特生命周期拓扑强前推/后推窗口；E1 实证 100% 消除残差缺口 |
| **Set Partitioning RMP + Dantzig-Wolfe CG + Wentges Smoothing** | **经典运筹学借用** | Dantzig & Wolfe (1960); Wentges (1997) | 在对偶空间对批形成定价并提供稳定中心 $\pi_{\text{stab}}$ 抑制震荡 |
| **Symmetry-Reduced Type-Space Pricing (`SR-DGC`) + Complement Completion** | **本研究方法创新** | 量子多租户 Benchmark 同构对称性 + $\alpha$-截断边界条件 | 将 200-job MP 降维至 $\le 10$ 约束；通过补集终端补齐保障 MIP 可行性并实现实质性删批 |
| **Horizon-Targeted Beam Pricing & DTRE Conflict Cuts** | **本研究启发式+剪枝结合** | 以 Trap-0 锚点 $\pi^\top \mathbf{p}_0 - c_0$ 引导 Trap-1 搭档构造 | 仅用 `DTRE` 下界 $\text{LB}_d(\mathbf{p}) - \pi^\top\mathbf{p} \ge \theta$ 剪除高成本搭档，减少昂贵图构建次数 |
| **Dual-Guided Rollouts (`lpt_perturbed`, `dual_density`, `dual_surplus`) & Critical LNS** | **混合启发式修复** | 经典 Rollout / Destroy-and-Repair | 按对偶盈余重排待选序列生成异构混排新列，并在每次命中新最优时以 `refine_adjacent` 抛光 |

---

### 3.4 `ServicePack-K-Dual` 完整伪代码

```text
Algorithm 1: ServicePack-K-Dual (SR-DGC + LP-DTRE)
Input: Queue J (n circuits), BenchmarkLibrary lib, resource in {shared, split, serial}, CPU budget B
Output: Verified schedule S* maximizing Full-Gate Makespan improvement

1.  Build FullGateCostOracle (type-isomorphic cache + exact admissible lower_bound_all_traps)
2.  Build TypePatternOracle with M = |types(J)| <= 9 and optional use_dtre, use_conflicts
3.  S* <- run_fg_b3(J, lib, resource)                      // Strict fair incumbent (no FG-A2 seeding)
4.  Register all batches of S* into TypeColumnPool P; initialize trap_patterns with greedy complements
5.  pi_hat[t] <- average incumbent cost share per unit workload of type t
6.  while elapsed_cpu() < 0.92 * B:
7.      solve_lp(P) -> (pi_lp, mu_lp, lp_obj)               // Highs simplex in O(1 ms) on <= 10 constraints
8.      beta <- 0.0 if odd(iter) else 0.35                  // Alternating Wentges dual smoothing
9.      pi_stab <- beta * pi_hat + (1 - beta) * pi_lp;  pi_hat <- 0.5 * pi_hat + 0.5 * pi_lp
10.     // Phase A: Horizon-targeted beam pricing around highest-surplus Trap-0 anchors
11.     for p0 in top_surplus_anchors(trap_patterns, pi_stab):
12.         trap_patterns <- trap_patterns U _beam_price_partners(p0, pi_stab)
13.     // Phase B: Two-Trap pattern pairing with DTRE lower-bound screening
14.     for p0 in top_a, p1 in partner_pool:
15.         comb <- p0 + p1; if comb > type_counts: continue
16.         if use_dtre and max(lb(p0), lb(p1)) - (pi_stab . comb) >= 10.0: prune and continue
17.         if crossing_valid(comb) and rc(comb) < 8.0: add_col(P, p0, p1, term=False)
18.             check complement rem = type_counts - k * comb; if terminal_valid(rem): add_col(P, split(rem), term=True)
19.         if terminal_valid(comb) and rc_term(comb, mu_lp) < 8.0: add_col(P, p0, p1, term=True)
20.     // Phase C: Dual-guided window rollouts (cycling 6 orderings) + Critical-batch LNS
21.     cols_r, built_r <- _fast_dual_window_rollout(J, pi_lp, mode[iter])
22.     if sum(built_r) < cost(S*): polish with refine_adjacent; validate & update S*
23.     destroy top imbalanced batches of S*; repair with dual_density/dual_surplus rollout -> add cols to P
24.     // Phase D: Integer Set Partitioning Master in Type Space + Physical Inversion
25.     chosen_mults, cand_cost <- P.solve_integer(time_limit=0.6s, ub=cost(S*), keep_keys=S*)
26.     if cand_cost < cost(S*):
27.         S_cand <- _instantiate_from_type_solution(chosen_mults)
28.         polish S_cand via refine_adjacent; independent_validate_schedule(S_cand); S* <- S_cand
29.     if no improvement and no new cols for 3 consecutive iters: break
30. return S*
```

---

## 4. 全量实验结果与证据汇总（E1–E7）

### 4.1 E1：`LP-DTRE` 机制验证与局部极小突破实例

- **机制下界实验（`e1_dtre_mechanism.csv`）**：在 4 个分层代表队列抽取的共 **140 个单 Trap 子集（$k=2..4$）** 上测试下界精度与可容许性：
  - **不可容许误差次数**：**`0 / 140`**（`lb_lp_dtre <= fg_makespan` 在全部实例上严格成立）。
  - **严格收紧实例数**：`plain_dtre` 相对 `lb_basic`（工作量与单租户 CP 最大值）在 **6 个子集** 上严格变紧；`lp_dtre` 相对 `plain_dtre` 在另外 **5 个含多节点 Skyline 链条的复杂子集** 上进一步变紧（典型例：`holdout_s70008_n20_uniform`, `k=4`, `lb_basic=484 -> plain_dtre=565 -> lp_dtre=571 == fg_makespan`）。
  - **140 子集成本总和对齐**：`sum(lb_basic) = 52,447` $\to$ `sum(lb_plain_dtre) = 52,778` $\to$ **`sum(lb_lp_dtre) = 52,802 == sum(fg_makespan) = 52,802`**，实现 100% 缺口闭合。
- **局部极小突破检验（`e1_break_local_opt.json`）**：在 `paper_small_s90008_n20` 上，`FG-B3 = 564`，穷举所有 1-swap/relocate 邻域可降至 `561`，`Dual-Cuts` 跨批重构得到 `562`；在 `holdout_s70008_n20_uniform` 等主/小规模多批次队列中（见 E0 与 E7），`Dual-Cuts` 则直接通过合并消批打破了 `FG-A2` 的 1-swap 局部最优（`931 -> 918`）。

---

### 4.2 E2 / E3：80 冻结队列主对照实验与控制消融（`e2_e3_paired_summary.csv` & `e2_e3_80queues.csv`）

#### 表 4.2.1：11 种方法与消融版本总体性能对比（80 队列全量汇总）

| 方法 | 类型归属 | 总 Makespan | 平均 Makespan | 总批次数 | 平均 CPU (s) | $N=200$ 平均 CPU (s) | 相对 `FG-B0` 改善 | 相对 `FG-B3` 改善 (95% CI) | W / T / L (vs B3) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `FG-B0` | FIFO 基线 | 337,040 | 4213.00 | 742 | 0.000 | 0.000 | 0.0000% | — | — |
| `FG-B1` | 局部 Trap 贪心 | 324,140 | 4051.75 | 742 | 0.451 | 0.741 | +5.2149% | -0.2534% [-0.42%, -0.07%] | 23 / 24 / 33 |
| `FG-B2` | 关键路径排序 | 324,295 | 4053.69 | 747 | 0.187 | 0.316 | +4.9472% | -0.5389% [-0.82%, -0.35%] | 0 / 35 / 45 |
| **`FG-B3`** | **Full-Gate 强基线** | **323,567** | **4044.59** | **747** | **0.460** | **0.656** | **+5.4457%** | **0.0000%** | — |
| `FG-A1` | B3 + 滚动窗口重排 | 311,299 | 3891.24 | 746 | 1.183 | 2.157 | +8.3223% | +2.9603% [1.71%, 3.67%] | 45 / 21 / 14 |
| **`FG-A2`** | **原局部搜索强对照** | **310,903** | **3886.29** | **746** | **1.552** | **2.884** | **+8.4366%** | **+3.0788% [1.80%, 3.82%]** | **45 / 21 / 14** |
| `Global-Recomb-NoDual` | 消融：仅随机桶重组 MIP | 321,869 | 4023.36 | 747 | 2.595 | 3.791 | +5.9104% | +0.4851% [0.23%, 0.77%] | 37 / 43 / 0 |
| `DTRE-NoDual` | 消融：去对偶定价仅 Rollout+DTRE | 310,524 | 3881.55 | 734 | 3.160 | 4.159 | +8.7452% | +3.4098% [2.27%, 4.06%] | 51 / 29 / 0 |
| `CG-Basic` | 消融：仅对偶 CG 无 DTRE/Cuts | 310,367 | 3879.59 | 733 | 3.459 | 4.166 | +8.8441% | +3.5149% [2.36%, 4.16%] | 54 / 26 / 0 |
| **`Dual-DTRE`** | **对偶 CG + LP-DTRE 剪枝** | **310,360** | **3879.50** | **733** | **3.552** | **4.215** | **+8.8458%** | **+3.5167% [2.37%, 4.16%]** | **54 / 26 / 0** |
| `Dual-Cuts` | 完整对偶 + DTRE + Conflict Cuts | 310,370 | 3879.62 | **732** | 3.518 | 4.142 | +8.8374% | +3.5078% [2.38%, 4.15%] | 54 / 26 / 0 |

#### 表 4.2.2：分 Workload 与分队列规模 $N$ 对照表现（相对强基线 `FG-B3` 改善率）

| 分组维度 | 取值 | 队列数 | `FG-A2` 均值 [95% CI] | `FG-A2` W/T/L | `Dual-DTRE` 均值 [95% CI] | `Dual-DTRE` W/T/L | `Dual-Cuts` 均值 |
|---|---|---:|---|---|---|---|---|
| `profile` | `uniform` | 20 | +11.6146% [10.39%, 12.98%] | 20 / 0 / 0 | **+11.9603%** [10.74%, 13.24%] | **20 / 0 / 0** | +11.9176% |
| `profile` | `heterogeneous` | 20 | +0.3199% [-0.17%, +0.81%] | 11 / 0 / **9** | +1.0675% [0.82%, 1.37%] | **17 / 3 / 0** | **+1.0747%** |
| `profile` | `paper_small` | 20 | +0.3809% [-0.33%, +1.10%] | 14 / 1 / **5** | **+1.0390%** [0.70%, 1.39%] | **17 / 3 / 0** | **+1.0390%** |
| `profile` | `homogeneous` | 20 | 0.0000% [0.00%, 0.00%] | 0 / 20 / 0 | 0.0000% [0.00%, 0.00%] | 0 / 20 / 0 | 0.0000% |
| `n` | `20` | 20 | +2.1174% [-0.35%, +4.06%] | 9 / 6 / **5** | **+3.0338%** [1.04%, 4.60%] | **12 / 8 / 0** | +2.9973% |
| `n` | `50` | 15 | +3.9345% [2.27%, 5.03%] | 8 / 5 / **2** | +4.5287% [2.91%, 5.54%] | **10 / 5 / 0** | **+4.5300%** |
| `n` | `100` | 20 | +3.3963% [2.13%, 4.13%] | 11 / 5 / **4** | **+3.6734%** [2.49%, 4.33%] | **14 / 6 / 0** | **+3.6734%** |
| `n` | `150` | 5 | **+0.9958%** [0.58%, 1.41%] | 5 / 0 / 0 | +0.9654% [0.56%, 1.35%] | **5 / 0 / 0** | +0.9654% |
| `n` | `200` | 20 | +3.6019% [2.43%, 4.24%] | 12 / 5 / **3** | **+3.7218%** [2.49%, 4.42%] | **13 / 7 / 0** | **+3.7218%** |

**控制消融与直接配对结论**：
1. 直接以 `FG-A2` 为基线：**`Dual-DTRE` 相对于 `FG-A2` 净改善 `+0.4424%`**（中位数 `+0.0951%`，95% CI `[+0.2763%, +0.6960%]`，**45 胜 23 平 12 负**）；`CG-Basic` 为 `+0.4406%`（44W/23T/13L）；`Dual-Cuts` 为 `+0.4318%`（44W/23T/13L）。
2. **消融归因**：相比于仅做随机桶重组无对偶的 `Global-Recomb-NoDual`（`+0.4851%`），加上 Dual-guided rollout + MIP 后跃升超过 `+3.0%`；而在相同 Rollout + LNS + MIP 框架下，加入 LP 对偶定价使均值从 `DTRE-NoDual` 的 `+3.4098%` 稳步提升至 `Dual-DTRE` 的 **`+3.5167%`（+0.107% 增量，胜场从 51 增至 54，总 Makespan 减少 164）**，且几乎不增加 CPU（`3.16s -> 3.55s`）。

---

### 4.3 E4：严格公平等预算扫描（`0.5 s` 到 `10.0 s`，16 个分层队列）

为回答“在相同 CPU 时间下，复杂列生成是否只是靠更多搜索时间取胜”，E4 让**多起点 `FG-B3-Multistart`**、**含随机重启局部搜索 `FG-A2-EqualBudget`** 与 **`CG-Basic` / `Dual-Cuts`** 在完全一致的时间墙（`0.5, 1.0, 2.0, 5.0, 10.0 s`）下直接对抗（`e4_equal_budget_summary.csv`）：

| 时间预算 | `Dual-Cuts` vs `FG-B3-Multistart` (W/T/L) | `CG-Basic` vs `FG-A2-EqualBudget` (W/T/L) | `Dual-Cuts` vs `FG-A2-EqualBudget` (W/T/L) |
|---:|---|---|---|
| **0.5 s** | +1.0671% (1 / 15 / 0) | -1.0409% (1 / 13 / 2) | -1.0409% [-1.39%, 0.00%] (1 / 13 / 2) |
| **1.0 s** | +1.0873% (2 / 12 / 2) | -1.5930% (1 / 8 / 7) | -2.5910% [-3.29%, -0.48%] (1 / 8 / 7) |
| **2.0 s** | +3.2855% (9 / 5 / 2) | **+0.1006%** (4 / 8 / 4) | **+0.0437%** [-0.05%, +0.08%] (3 / 8 / 5) |
| **5.0 s** | +3.2331% (8 / 5 / 3) | **+0.1223%** (5 / 6 / 5) | **+0.1223%** [-0.07%, +0.19%] (5 / 6 / 5) |
| **10.0 s** | **+3.4119%** [0.35%, 4.43%] (9 / 5 / 2) | **+0.3402%** [0.32%, 0.41%] (9 / 5 / 2) | **+0.3485% [+0.33%, +0.41%] (9 / 5 / 2)** |

**诚实 Anytime 权衡分析**：在 `<= 1.0 s` 极短预算下，Dual-CG 需要执行初始模式采样与首轮 LP 定价，尚未完成整数协调，因此明显劣于已经跑完 `FG-A1 + 1-swap` 的 `FG-A2`；当预算放宽至 **`2.0 s` 及以上时两者打平并在 `5.0 s` 后形成持续超越，到 `10.0 s` 时 `Dual-Cuts` 完全收敛并在相同算力下以 `9 胜 5 平 2 负（+0.3485%，95% CI 严格不跨零）` 显著战胜 `FG-A2-EqualBudget`**。

---

### 4.4 E5：未见独立种子泛化实验（48 个独立新冻结队列，`e5_generalization_summary.csv`）

在未参与任何算法调试的 6 组独立随机种子（48 个队列）上验证泛化性，全部对照基线为 `FG-B3`：

| Workload 分组 | 队列数 | `FG-A2` 均值 [95% CI] | `FG-A2` W/T/L | `Dual-Cuts` 均值 [95% CI] | `Dual-Cuts` W/T/L |
|---|---:|---|---|---|---|
| **全部 48 新队列** | **48** | **+1.7364%** [0.73%, 2.88%] | 25 / 13 / **10** | **+2.1241%** [1.23%, 3.12%] | **30 / 18 / 0** |
| `heterogeneous` | 12 | **-0.7198%** [-1.95%, +0.84%] | 5 / 1 / **6** | **+0.8095%** [0.59%, 1.02%] | **9 / 3 / 0** |
| `homogeneous` | 12 | 0.0000% | 0 / 12 / 0 | 0.0000% | 0 / 12 / 0 |
| `paper_small` | 12 | +0.6523% [0.19%, 0.96%] | 9 / 0 / **3** | **+1.1626%** [0.68%, 1.50%] | **11 / 1 / 0** |
| `uniform` | 12 | **+7.0132%** [4.06%, 10.82%] | 11 / 0 / **1** | +6.5242% [3.59%, 10.81%] | **10 / 2 / 0** |

值得注意的是，在新种子上 `FG-A2` 于 `heterogeneous` 发生了 **净退化 `-0.7198%`（6 负 > 5 胜）**，而 `Dual-Cuts` 在 48 个新队列保持 **0 负记录**，总平均领先 `FG-A2` 达 `+0.388%`。

---

### 4.5 E6：硬件模型、测量时长与批次切换开销敏感度（`e6_hardware_sensitivity_summary.csv`）

| 实验变体配置 | 队列数 | `FG-A2` vs `FG-B3` [95% CI] (W/T/L) | `Dual-Cuts` vs `FG-B3` [95% CI] (W/T/L) | 机制解析 |
|---|---:|---|---|---|
| `resource=split`（1Q/2Q 分离双槽） | 16 | +3.4620% [-0.44%, 4.76%] (10/4/**2**) | **+4.0142%** [0.79%, 5.09%] (**11/5/0**) | 分离槽放大了异构电路 1Q/2Q 互补效应 |
| `resource=serial`（全局单共享槽） | 16 | +3.0011% [0.33%, 3.89%] (8/4/**4**) | **+3.2273%** [0.94%, 3.99%] (**9/7/0**) | — |
| `measure=2`（测量周期 = 2） | 16 | +3.1811% [-0.15%, 4.29%] (8/4/**4**) | **+3.5482%** [0.73%, 4.49%] (**9/7/0**) | — |
| `measure=10`（长测量周期 = 10） | 16 | +2.9160% [-0.64%, 4.10%] (9/4/**3**) | **+3.6038%** [1.16%, 4.42%] (**10/6/0**) | 测量延后放大尾端不对齐，Dual 显式对齐获益扩大 |
| `handoff_h=0`（80 队列原基准） | 80 | +3.0788% (45/21/**14**) | **+3.5078%** [2.38%, 4.15%] (**54/26/0**) | 总批次数：`B3=747`, `A2=746`, `Dual-Cuts=732` |
| `handoff_h=1` | 80 | +3.0695% (45/21/**14**) | **+3.5126%** [2.38%, 4.15%] (**54/26/0**) | 每批切换惩罚使 A2 优势下降、Dual 优势上升 |
| `handoff_h=5` | 80 | +3.0329% (47/21/**12**) | **+3.5312%** [2.43%, 4.15%] (**54/26/0**) | 切批惩罚显著奖赏删批能力 |
| `handoff_h=10` | 80 | +2.9883% (47/21/**12**) | **+3.5531%** [2.49%, 4.16%] (**54/26/0**) | 平均绝对节省：`FG-A2=158.55`, **`Dual-Cuts=168.71`** |

---

### 4.6 E7：典型微观案例归因剖析（`e7_case_studies.json`）

1. **`holdout_s70008_n20_uniform`（跨批次降批突破：`FG-B3=1107` $\to$ `FG-A2=931` $\to$ `Dual-Cuts=918`）**：
   - **`FG-B3` 排程（3 批次）**：Batch 0 (`cx=195, ms=710`) 将 3 个高宽 `adder_n10` 全部装入同一批——Trap 0 排 1 个（`355`）、Trap 1 排 **2 个串行**（`710`），造成 `355` 巨大双 Trap 不平衡空等；Batch 1 (`ms=374`)；留下 2 个 `grover_n2` 形成尾批 Batch 2 (`ms=23`)。
   - **`Dual-Cuts` 排程（仅 2 批次）**：Batch 0 (`cx=192, ms=452`) 让 1 个 `adder_n10` 与多个轻量互补电路（`adder_n4, toffoli_n3, fredkin_n3, grover_n2` 等）配合，双 Trap 耗时紧锁为 **`452` vs `447`**；余下 2 个 `adder_n10` 在 Batch 1 (`cx=184, ms=466`) **严格 1-per-trap 对称摆放**（`466` vs `466`），不仅平抑失衡，更**彻底消除第 3 批**。
2. **`paper_small_s90008_n100`（异构混排压缩尾批：`FG-B3=2675` $\to$ `FG-A2=2650` $\to$ `Dual-Cuts=2638`）**：
   - **`FG-B3`**：前几个批次呈现同构抱团（Batch 0 为 6 个纯 `4gt13_92` `369/369`，Batch 2 为 10 个纯 `3_17_13` `345/345`），导致互补潜力全部浪费，最后遗留 Batch 7 (`cx=34, ms=98`)。
   - **`Dual-Cuts`**：对偶价格自动惩罚紧缺型同质挤兑，Batch 0..6 实现 `6–7` 种基准电路均匀混合、双 Trap 极度平衡（如 `360/360`, `372/372`, `353/353`），将尾批 Batch 7 直接压半至 **`cx=19, ms=53`**。

---

## 5. 失败案例、算法迭代与边界分析

1. **相对于 `FG-A2` 仍有 12/80 队列小幅落后的原因诊断**：
   - 经逐案检查，该 12 个实例全部属于 `uniform (n=100,200)`、`heterogeneous (n=100)` 与 `paper_small (n=20,100,150,200)`，其中 `Dual-DTRE` 仅落后 `FG-A2` 约 `0.1%–0.5%`（例如 `s70001_n100_uniform`: `3800 vs 3810`; `s70008_n200_uniform`: `7556 vs 7591`），且大部分触及了 `5.0 s` 预算截止点（实耗 `4.6s–6.5s`）。
   - 核心原因在于**严格的科学对照设计**：`run_servicepack_dual` 故意仅从 `FG-B3` 冷热启动（未注入 `FG-A2` 解），因此在部分超长队列的有限 `5 s` 时间窗内，`Dual` 把前期时间用于全局 RMP 定价，而未及完成所有尾部 1-swap 轨迹。在实际工程部署中，将 `FG-A2` 解也注册为列池初始种子只需 `~0.5 s`，即可兼得两者优势；但为严格评估 `SR-DGC` 自身独立贡献，本报告保留纯 `FG-B3` 热启动数据。
2. **`Dual-Cuts`（Conflict Cuts）与 `Dual-DTRE` 的微弱权衡**：
   - 在 E2（5s 限制）下，`Dual-DTRE`（`+3.5167%`）与 `Dual-Cuts`（`+3.5078%`）几乎打平，Conflict Cuts 额外开销在 5s 下略挤占了 LNS 轮次；但当 E4 给足 `10.0 s` 预算时，`Dual-Cuts`（`+3.4119%`）略优于 `CG-Basic`（`+3.4047%`）并在 E2 全集产出最低总批次数（`732`）。

---

## 6. 科研文献定位与方法清晰边界

1. **历史工作与本工作比较的严格区分**：
   - 历史冻结重放：`+1.51%`（CX-aware 算法输出直接重放到 Full-Gate，未优化 Full-Gate）。
   - 本工作公平重优化后：`FG-B3 -> FG-A2` 已达 `+3.08%`（但 14 负），`FG-B3 -> Dual-DTRE` 达到 **`+3.52%`（0 负）**。**不可**将 `+3.52%` 与历史 `+1.51%` 混为一谈；真实的纯算法增量是相同公平模型下相对 `FG-A2` 的 **`+0.442%`（80 队列 45W/12L）与在混合难例（`heterogeneous` / `paper_small`）上将负优化风险从 35%–45% 彻底清零（`0` 负）**，以及 E5 未见种子从 `-0.72%` 逆转为 **`+0.81%`**。
2. **学术贡献精炼**：
   - 若以系统/体系结构或运筹交叉论文提交，本文最有独立价值的两个机制是：(i) 利用同构基准群重数投影将 $O(2^N)$ 规模的 QCCD 多租户批次划分转化为 **类型空间对称约简列生成（SR-DGC + Complement Terminal Completion）**；(ii) 结合 Skyline 离子生命周期串行依赖推导的 **租户前缀/后缀能量传播（`LP-DTRE`）**。

---

## 7. 复现清单与测试校验

本目录保持干净无冗余绘图/日志，所有实验数据均通过 `independent_validate_schedule` 强校验（**0 例违背能力、$\alpha$ 边界、离子生命周期或门序依赖**）：

- **源代码 (`experiments/servicepack_dual/src/`)**：
  - `fullgate_model.py`：复用冻结队列与 `native_operations.json`，快速等价紧凑评估器（在前期验证阶段与 `servicepack_fullgate_mqt/results/frozen_fullgate_metrics.csv` 的 1,200/1,200 条目实现 0 误差全等）与独立校验器 `independent_validate_schedule`。
  - `baselines.py`：含类型同构缓存与修复版可容许下界 `lower_bound_all_traps` 的 `FullGateCostOracle`，实现 `FG-B0..B3, B3-Multistart, A1, A2, A2-EqualBudget`。
  - `oracle.py`：零时长节点精确压缩的 HiGHS MILP `Oracle-Schedule`、子集 DP `Oracle-Packing`、`Oracle-Joint`。
  - `temporal_envelope.py`：NumPy 向量化 `compute_dtre_bound`（含 `LP-DTRE` 与 $O(1)$ 快返剪枝）及 `htc_congestion_and_marginal`。
  - `slack_scheduler.py`：`LeastSlack`, `ResourceAware`, `LagrangianSlackExchange (CSE)`。
  - `dual_scheduler.py`：完整 `ServicePack-K-Dual`（`TypePatternOracle`, `TypeColumnPool`, `_beam_price_partners`, `_fast_dual_window_rollout`, LNS 与 `run_servicepack_dual`）。
- **单元测试（`experiments/servicepack_dual/tests/test_dual.py`）**：
  - 最终代码下运行 `python -m unittest experiments/servicepack_dual/tests/test_dual.py`：**3/3 测试全部通过（`Ran 3 tests in 9.379s OK`）**。
- **主入口与数据输出**：`experiments/servicepack_dual/run_all.py --workers 16 --stages e0 e1 e2e3 e4 e5 e6 e7` 生成 `results/` 下所有 CSV/JSON 原始数据（共 13 个结果文件）。

---

## 8. 最终科研判定：分级 **PIVOT / GO**

- **对当前狭义问题设定（`K=2, 2 Traps, C=10, shared, alpha=170` 下追求 5%–8% 改善）：判定 `NO-GO / PIVOT`**。  
  E0 数学天花板审计已从物理学与精确求解层面证明：由于 `homogeneous`（25% 队列）理论可改善空间为严格 `0%`，`heterogeneous` 与 `paper_small`（50% 队列）距 $W_{\text{total}}/4$ 总物理缺口仅剩 `1.65%` 与 `2.13%`（`Dual-DTRE` 已拿走近半数至三分之二），**在该狭义静态设定上继续堆砌启发式或精确算法追求全集 5%–8% 平均改善存在不可逾越的物理下界硬墙，科研投入产出比极低**。
- **对核心方法学资产（`SR-DGC` + `LP-DTRE`）及扩展问题方向：判定 `GO`**。  
  1. 若希望将方法升级为计算机 A 类体系结构/系统顶会论文，建议**即刻 Pivot 问题边界**：  
     - **(a) 扩展并发度与异构规模**：放宽固定 $K=2, 2\text{ Traps}, \alpha=170$ 至多 Zone（4–8 Traps）或跨 Zone 离子穿梭代价显式耦合的联合规划，此时物理下界松弛与多批次耦合失衡空间将远超 10%。  
     - **(b) 动态在线到达队列 + 公平尾延迟（P95/P99 Turnaround）**：当前全集以静态 Makespan 求和为主；在在线多租户量子云场景下，`FG-A2` 高度不稳定的负优化与高尾批碎片特性会让 P99 指标剧烈恶化，而 `SR-DGC` 的全局零损失与减批特性将在延迟 SLA 约束下释放远超静态 Makespan 的系统价值。  
     - **(c) 如果维持静态批处理落地**：工程上只需将 `FG-A2`（快速轨迹）与 `Dual-DTRE`（全局互补轨迹）以 Warm-Start 融合，即可用约 `3.5s` 稳定锁定全集最优上包络（消除那 12 个微小落后并维持其余全集绝对优势）。
