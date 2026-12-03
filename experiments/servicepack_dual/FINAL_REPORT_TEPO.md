# ServicePack-K-TEPO 研究报告：基于类型空间对称约简与精确模式优化的多租户 QCCD 调度

**研究目录**：`experiments/servicepack_dual/`  
**算法全称**：`TEPO: Type-Space Exact Pattern Optimization for Multi-Tenant QCCD Quantum Scheduling`  
**核心源码**：`src/tepo_scheduler.py`、`src/temporal_envelope.py`、`src/baselines.py`、`run_tepo.py`  
**独立合法性校验**：所有方法、全部实验队列（80 主队列 + 48 独立新种子队列 + 20 消融 + 80 等预算对照 + 16 未见合成电路队列）均 100% 通过 `independent_validate_schedule` 检验（**0 条无效排程**）；7 项单元测试全部通过（`Ran 7 tests in 7.895s OK`）。

---

## 一、对六大核心研究问题的直接回答

1. **新算法最终实现了多少性能提升？**
   - 在全部 **80 个冻结主实验队列**（与原论文/全门研究完全一致的 `K=2, C=10, shared, alpha=170` 模型）下，相对于 Full-Gate 强基线 **`FG-B3`**：
     - **`TEPO-5s`**（与 `Dual-DTRE` 完全等时间预算 `5.0s`）：平均改善 **`+3.6422%`**（95% CI `[+2.5111%, +4.2721%]`，**56 胜 24 平 0 负**，总 Makespan `323,567 -> 310,214`，总批次数 `747 -> 732`）。
     - **`TEPO-12s`**（长预算充分收敛）：平均改善 **`+3.8814%`**（95% CI `[+2.8470%, +4.4612%]`，**58 胜 22 平 0 负**，其中 20 个平局为严格 0 空间的 `homogeneous` 队列；总 Makespan 降至 **`309,359`**，总批次数降至 **`729`**，全集减少 18 个完整批次）。
     - 分工作负载（`TEPO-12s` vs `FG-B3`）：`uniform` **`+12.4482%`**（20 胜 0 负），`paper_small` **`+1.6357%`**（19 胜 1 平 0 负），`heterogeneous` **`+1.4416%`**（19 胜 1 平 0 负），`homogeneous` `0.0000%`（20/20 证明严格全局最优）。
   - 在 **48 个独立未见随机种子队列**（T4）上：`TEPO-5s` 实现 **`+2.3187%`**（33 胜 15 平 0 负），`TEPO-12s` 实现 **`+2.7384%`**（95% CI `[+1.8961%, +3.5897%]`，**35 胜 13 平 0 负**）。
   - 在 **16 个完全未见合成电路队列**（T5，含 6 种新合成 Full-Gate DAG 及故意构造的 `(width, depth)` 碰撞电路）上：`TEPO` 实现 **`+4.2723%`**（**16 胜 0 平 0 负**）。

2. **相对公平 `FG-A2-Incumbent` 和 `Dual-DTRE` 的净收益是多少？**
   - **重要修正**：上一轮直接对比无 incumbent 保护的 `FG-A2` 时，`FG-A2` 存在 14 个负优化（损失于 `FG-B3`）。本轮首先为 `FG-A2` 补齐严格相同的 `FG-B3` incumbent 保护（`FG-A2-Incumbent`），其在 80 队列均值从 `+3.0788%` 跃升至 **`+3.2615%`（0 负）**；在此更严格基线之上，`Dual-DTRE` 原先实际只有 **`+0.2668%`**（40W/28T/12L）净收益，甚至在 48 新种子测试上 `Dual-Cuts` 倒输 **`-0.0767%`**。
   - **TEPO 的净突破**：
     - **80 主队列（T1）**：
       - `TEPO-5s` vs `FG-A2-Incumbent`：**`+0.3948%`**（95% CI `[+0.3054%, +0.4926%]`，44 胜 24 平 12 负）；vs `Dual-DTRE`：**`+0.1282%`**（CI `[+0.1004%, +0.1706%]`，34 胜 28 平 18 负）。
       - `TEPO-12s` vs `FG-A2-Incumbent`：**`+0.6476%`**（95% CI `[+0.5315%, +0.7968%]`，**54 胜 22 平 4 负**，净优势达到 `Dual-DTRE` 的 **2.4 倍**；其中 `uniform +0.9357%`, `heterogeneous +0.8474%`, `paper_small +0.8075%`）；vs `Dual-DTRE`：**`+0.3815%`**（CI `[+0.3056%, +0.4950%]`，**49 胜 24 平 7 负**）；vs `Dual-Cuts`：**`+0.3922%`**（49 胜 24 平 7 负）。
     - **48 独立新种子外推（T4）**：`TEPO-12s` vs `FG-A2-Incumbent` 彻底扭转此前 `Dual-Cuts` 负收益，取得 **`+0.5848%`**（CI `[+0.4765%, +0.7485%]`，**32 胜 15 平仅 1 负**）；vs `Dual-Cuts` 取得 **`+0.6244%`**（CI `[+0.2983%, +1.0540%]`，29 胜 15 平 4 负）。
     - **16 未见合成电路（T5）**：`TEPO` vs `FG-A2-Incumbent` 为 **`+1.4281%`**（**16 胜 0 负**），vs `Dual-DTRE` 为 **`+0.6310%`**（**16 胜 0 负**）。

3. **是否获得严格的全局最优性证明或更紧的最优性间隙？**
   - **是。** 通过推导 **全宽度（Width-$C$）Skyline 生命周期排斥物理下界 $\text{LB}_{\text{phys}}$** 与 **Dantzig-Wolfe 精确列生成对偶下界 $\text{LB}_{\text{DW}}$**（加上小/低异构规模下的 **Regime I 完全模式枚举**）：
     - 在全部 **80 个主队列（含 $N=50, 100, 150, 200$）** 上，`TEPO-12s` 将可证明全局最优性间隙压低至均值 **`0.270%`**（`uniform 0.425%`, `heterogeneous 0.210%`, `homogeneous 0.000%`, `paper_small 0.443%`；距离 LP 根松弛上界均值仅 **`0.228%`**）。
     - **29 / 80 个队列**（包括全部 `20/20 homogeneous`、`5/20 heterogeneous`、`4/20 paper_small`）获得 **`0.000%` 严格数学最优性证明**（`exact_proven = True`）；另有 **`14` 个较大规模队列**实现 Dantzig-Wolfe 精确定价完全收敛（`pricing_exact_converged = True`）。
     - 在 48 个外推队列上均值可证明最优性间隙仅 **`0.272%`**；在 16 个未见合成电路中 **13/16 达到 `TEPO == LB_phys`（`0.00%` 间隙）**。

4. **哪些数学机制具有独立贡献？**
   - 在 20 队列控制消融（T2，等 5.0s 预算，[tepo_e3_ablation_summary.csv](file:///root/projects/circpack/experiments/servicepack_dual/results/tepo_e3_ablation_summary.csv)）中，相对公平 `FG-A2-Incumbent` 呈现严格单调阶梯：
     1. **LP-Guided Multi-Threshold Residual Diving（最大排程质量驱动，独立贡献 `+0.0857%`）**：`TEPO-NoDiving`（`+0.3235%`）$\to$ `TEPO`（`+0.4092%`）。固定 LP 高权重核心列把 $N=100,200$ 大队列瞬间剥离至 $14\text{–}36$ 个残差电路再精确补齐，根治了集合划分大矩阵“LP 高紧凑分数解无法拼出整数解”的瓶颈（典型例：`s70003_n200_uniform` 从 `Dual` `7764` 降至 `7653`，`s70008_n100_uniform` 从 `3695` 降至 `3645`，`paper_small_s90008_n100` 从 `2638` 降至 `2617`）。
     2. **Full-Pool Exact MILP + 去除 150 列人工截断（与 Diving 协同释放全局互补匹配）**：避免 `Dual-DTRE` 截断列池丢弃关键互补尾批。
     3. **Exact Batch-Space B&B Pricing & Dantzig-Wolfe Bounds（独立贡献 `+0.0348%` 排程质量 + 全部全局下界证明能力）**：`TEPO-NoExactPricing`（`+0.3744%`）$\to$ `TEPO`（`+0.4092%`）。
     4. **$K$-Batch Exact Type Re-Partitioning（$K=3,4$ 跨多批重构，独立贡献 `+0.0140%`）**：`TEPO-NoKBatch`（`+0.3952%`）$\to$ `TEPO`（`+0.4092%`）。
     5. **Width-$C$ 排斥定理 $\text{LB}_{\text{phys}}$（理论天花板重大纠正）**：将 `Uniform` 表面 `12.07%` 虚高残差修正至真实 `0.425%` 紧凑间隙，从根本上解释为何“Uniform 不存在额外 10%+ 可优化空间”。

5. **当前距离真实性能极限还有多远？**
   - **已极度逼近真实组合全局极限**：全集 80 队列均值可证明最优性间隙仅 **`0.270%`**，即即使拥有无限算力的全局精确求解器，在当前固定硬件与 `ListScheduler` 模型下也**至多还能从 `TEPO-12s` 的 `+3.8814%` 再榨取出不超过 `0.27%` 的平均改善（总上限 `< 4.15%`）**。
   - **明确回答“为何无法达到 5%–8%”**：`Uniform` 的 `W_total/4`（`22.48%` 表面缺口）是一种忽视了 **Skyline 全宽度独占（`adder_n10`, $w=10$）** 的虚假下界——每次执行一个 `adder_n10` 必然造成至少 `178` 个无法被任何同 Trap 租户填充的门槽死区。计入该物理硬约束后，全集所有非同构分布距可证明数学下界都只剩 `0.21%–0.44%` 残差，因此 **5%–8% 目标在物理与数学上均不存在**。

6. **是否形成比普通列生成更有说服力的算法创新？**
   - **是。** 相较于上一轮偏工程启发式的 `SR-DGC`（Beam/Rollout 采样 + 150 列截断 MIP），本轮 `TEPO` 建立了完整的数学优化闭环：
     (i) **形式化等价条件判定**（明确界定基于 `(width, depth)` 单射性的无损归约边界与碰撞安全降级）；
     (ii) **Quantum Width-$C$ Exclusion + Dual-Dantzig-Wolfe 全局下界引擎**；
     (iii) **Exact Enumeration / Exact B&B Pricing 双体制切换**；
     (iv) **LP-Guided Multi-Threshold Diving + $K$-Batch Exact Repair** 解决整数恢复鸿沟——在等预算 `5s/10s/15s`（T3）、48 新种子外推（T4）和 16 未见电路测试（T5）中均显著超越 `Dual-DTRE`/`Dual-Cuts` 与 `FG-A2-Incumbent`。

---

## 二、优先数学与模型缺陷核查及修复

1. **Energetic Reasoning 公式核查（`src/temporal_envelope.py`）**：
   - 核查代码 `temporal_envelope.py:142`：实际矢量实现 `ov = np.minimum(np.minimum(len_col, d_arr), np.minimum(ed_arr - a_col, b_col - l_arr))` 中 `l_arr` 即最新开始时间 $\text{LS}_i = \text{ls0}_i + H$，**精确等于标准公式 $\max(0, \min(d, b-a, \text{ES}+d-a, b-\text{LS}))$**；上一轮报告中文字笔误已在数学层面厘清。此外将断点集合截断阈值从 `24` 放宽至 `48`（纯 NumPy 运算依然 $<0.2\text{ ms}$），进一步避免丢弃关键区间端点。
2. **LP-DTRE 前缀/后缀传播与 `ub_hint` 可容许性漏洞修复（`src/temporal_envelope.py`）**：
   - **发现的隐藏缺陷**：原 `compute_dtre_bound(..., ub_hint=H_guess)` 将二分搜索上界直接设成 `ub_hint`，若调用方在 B&B 剪枝时传入偏小的试探上界（`H_guess < true_makespan`）且在 `H_guess` 处仍不可行，原代码会返回钳位后的 `H_guess` 而非真实更紧下界或 `sum(tau)` 范围内的合法搜索值。
   - **修复方案**：仅在 `_check_dtre_horizon(dag, ub_hint)` 返回可行时才缩减搜索上界至 `ub_hint`，否则保持安全上界 `sum(tau)`；同时发现原本在 `exact_split_comb` 内对小图反复调用完整二分搜索 `compute_dtre_bound`（单次含子集递归耗时 ~`447 ms`）反比直接求精排图评估 `trap_fg`（~`8 ms`）慢 50 倍——因此将 `exact_split_comb` 改为直接缓存驱动 + `trap_fg` 精算，将 `s70008_n20_uniform` 从 `34.36 s` 降至 `4.31 s`，同时保留完整 `LP-DTRE` 在机制检验与单测中直接对比 HiGHS MILP 精确排程验证可容许性（`test_dtre_ub_hint_does_not_clamp_below_true_bound` 通过）。
3. **Trap 模式容量定义修正与形式化边界（`src/tepo_scheduler.py` & `tests/test_dual.py`）**：
   - 明确修正并证明：在 Skyline 物理量子比特复用语义下，同一 Trap 的可行模式集合受限于 **单租户最大宽度上界 $\max_{t: p_t > 0} q_t \le C = 10$**（而非错误的线性宽度求和 $\sum_t q_t p_t \le 10$），同一批次同 Trap 可跨生命周期层复用同一组量子比特使 $\sum_t q_t p_t \gg 10$；仅批次 CX 总额受到原始 $\alpha=170$ 跨边界截断约束限制（单 Trap 至多承载 $\alpha + c_{\max} - 1$ CX）。单元测试 `test_skyline_reuse_above_capacity_sum_and_isomorphism` 直接构造宽度和为 `16 > 10` 的子集验证完全合法。
4. **类型多重集归约的无损等价性定理与碰撞安全机制**：
   - **定理（`(width, depth)` 单射条件下的严格同构等价性）**：`pack_trap_skyline` 在同 Trap 内部按 `(-width, -depth, job_id)` 确定性排序并放置 Skyline。经代码审计，原 9 种基准电路的 `(width, depth)` 对为 `{(3,23), (5,39), (5,13), (10,142), (4,23), (3,19), (2,16), (5,22), (3,18)}`——**两两互不相同**。因此，不同类型之间的排序绝对不依赖 `job_id` 平局打破，而同一类型内部任意实例替换仅置换完全同构的原生门 DAG、不改变 `Skyline` 映射、生命周期屏障边与 `ListScheduler` 节点平局顺序，**故类型多重集归约在 9 基准上严格无损等价**。
   - **未知电路防退化保护**：当 `ExactPatternSpace` 检测到队列存在不同类型共享 `(width, depth)` 时（`strict_type_isomorphism == False`，如 T5 中的 `unseen_qaoa6` 与 `unseen_mix6_col` 同为 `(6, 30)`），TEPO 自动禁用未经校正的 `EXACT_ENUMERATION` 与对偶全局最优性证明宣称，并基于实体 `placements` 重算及 `independent_validate_schedule` 保证 100% 真实合法性（且此机制正好在初版 T5 测试中帮我们捕获并修复了 `mip_lb is None` 的边界 Bug）。
5. **公平基线 `FG-A2-Incumbent` 建立（`src/baselines.py`）**：
   - 补齐 `run_fg_a2_incumbent`（取 `FG-B3` 与 `FG-A2` 较优者），消除此前 `FG-A2` 的 14 个负优化损失，使对照基线提升至 `3.2615%`（0 负）。

---

## 三、TEPO 数学理论：为什么 `Uniform` 距离 $W/4$ 并非真实空间？

### 定理 2（Width-$C$ 生命周期排斥与物理全局下界 $\text{LB}_{\text{phys}}$）
在每 Trap 容量 $C=10$ 且执行严格离子重用生命周期屏障的 QCCD 硬件上，若某电路类型 $t$ 宽度 $q_t = C$，则在其占用 Trap 内全部 $C$ 个物理比特的时段 $[t_s, t_e)$ 内，同 Trap 其余任何租户在 `build_fullgate_graph` 中均存在非空比特交集，从而被迫处于严格的拓扑前驱或后继串联关系中。设该类型单电路独占执行耗时 $f_{\text{singleton}}(t) \ge \text{cp}_t$、在资源槽位容量 $K_{\text{1trap}} \in \{1, 2\}$ 下的门工作量为 $w_t$，则该租户每出现一次即产生至少 $K_{\text{1trap}} \cdot f_{\text{singleton}}(t) - w_t$ 个**跨租户不可并发填充的空等槽位**（例如 `adder_n10` 满足 $q=10, f=355, w=532 \implies 2\times 355 - 532 = 178$ 个刚性损耗槽位）。从而任意合法排程的全局 Makespan 必满足：
$$
\text{LB}_{\text{phys}}(J) = \max\!\left(\max_{j\in J}\text{cp}_j,\; \text{LB}_{\text{fw}}(J),\; \left\lceil \frac{\sum_{t\in\mathcal{T}} N_t\, w^{\text{eff}}_t}{2\, K_{\text{1trap}}} \right\rceil \right),
\quad
w^{\text{eff}}_t = \begin{cases}
K_{\text{1trap}} \cdot f_{\text{singleton}}(t), & q_t = C, \\
w_t, & q_t < C,
\end{cases}
$$
其中 $\text{LB}_{\text{fw}}(J)$ 表示队列中全部 $q=C$ 电路在 2 个 Trap 上能达到的最小 $\max$-load 串行周期下界（若共 $m$ 个相同全宽电路则至少为 $\lceil m/2\rceil \cdot f_{\text{singleton}}$）。

### 定理 3（Dantzig-Wolfe 精确批次定价与有效全局下界 $\text{LB}_{\text{DW}}$）
令每批跨边界规则保证任意非尾批 CX 计数 $\ge \alpha$，于是全队列合法批次数满足先验双边不等式：
$$
B_{\min} = \left\lceil \frac{\sum_t N_t w^{\text{cx}}_t}{\alpha + c_{\max} - 1} \right\rceil \le B \le \left\lfloor \frac{\sum_t N_t w^{\text{cx}}_t}{\alpha} \right\rfloor + 1 = B_{\max}.
$$
在 RMP 任意对偶解 $(\pi, \mu)$（其中尾批约束 $\sum_{\tau=1}\lambda_k \le 1$ 对应 $\mu \le 0$）下，若 Batch-Space Branch-and-Bound 定价求得全可行批向量空间上的精确最小判别数下界 $rc^{\text{LB}}_{\min} \le 0$（利用 $\text{batch\_lb}(\mathbf{b}) - \pi^\top \mathbf{b} - \tau\mu$ 与对 $\delta_t < 0$ 类型后缀分数背包上界剪枝），则全局最紧数学下界可由下式严格更新：
$$
\text{LB}_{\text{DW}} = \max\!\left(\text{LB}_{\text{phys}},\; \left\lceil \pi^\top \mathbf{N} + \mu + B_{\max}\cdot rc^{\text{LB}}_{\min} \right\rceil \right).
$$
当完全枚举（Regime I）通过 `res.status == 0` 求解或 B&B 精确定价完备收敛且 $rc^{\text{LB}}_{\min} = 0$ 时，全局最紧下界与真实整数解差值即严格可证明最优性间隙。

---

## 四、TEPO 算法结构与伪代码

```text
Algorithm 2: TEPO (Type-Space Exact Pattern Optimization)
Input: Queue J, BenchmarkLibrary lib, resource, CPU budget B
Output: Verified schedule S*, certified global lower bound LB*, proven optimality gap

1. Compute ExactPatternSpace(J, lib): w_eff, LB_phys, b_min, b_max, strict_type_isomorphism
2. Initialize strict fair incumbent S* <- run_fg_b3(J, lib, resource)  // never seeded from FG-A2
3. [Regime I: Complete Enumeration]
   If |feasible_batches(N)| <= 650 and strict_type_isomorphism:
       For every batch comb b: compute optimal 2-Trap split exact_split_comb(b) -> pool P
       Solve full Integer Set Partitioning MILP over ALL columns in P
       Certify exact_proven via HiGHS status == 0 & mip_dual_bound -> return S*
4. [Regime II: Structured Exact B&B + LP-Diving + K-Batch Repair]
   Seed singletons + fast LPT/queue initial batches into TypeColumnPool P
   While cpu < 0.88 * B:
       Solve LP relaxation of P -> (pi_lp, mu_lp, lp_obj, x_lp); update Wentges pi_stab
       (a) Dual-Guided Full-Queue Rollout (1 cycling mode/iter) + 2/3-Batch Critical LNS
       (b) Horizon-Targeted Beam Partner Pricing (Trap-0 anchor -> complementary Trap-1)
       (c) Dual-Mode LP-Guided Residual Diving:
           - Odd iters: fix top LP columns (x_lp >= 0.30) until residual size <= target_rem (~25-36)
           - Even iters: fix confident core (x_lp >= 0.72/0.52) with probabilistic rounding
           - On residual rem_vec: if <= 24 jobs run exact sub-B&B pricing; run dual rollouts
       (d) Batch-Space Exact B&B Pricing -> register negative-rc cols + complement terminals;
           Update Dantzig-Wolfe global bound LB_DW = ceil(lp_obj + b_max * rc_min_lb)
       (e) Full-Pool Exact Integer Master MILP (up to 2500 cols, NO 150-col truncation) + refine_adjacent
       (f) K-Batch Exact Type Re-Partitioning (K=3,4 highest-slack batches + terminal)
   Final Exact B&B Pricing Certification pass + Full-Pool MILP polish -> return S* & LB*
```

---

## 五、全量实验结果（T1–T5）

### 5.1 T1：80 冻结队列主实验与全局最优性间隙（[tepo_e2_paired_summary.csv](file:///root/projects/circpack/experiments/servicepack_dual/results/tepo_e2_paired_summary.csv) & [tepo_e2_80queues.csv](file:///root/projects/circpack/experiments/servicepack_dual/results/tepo_e2_80queues.csv)）

#### 表 5.1.1：总体 80 队列均值对比（全部经独立合法性验证，0 违例）

| 方法 | 总 Makespan | 平均 Makespan | 总批次数 | 相对 `FG-B3` 改善 [95% CI] | W/T/L (vs B3) | 相对公平 `FG-A2-Incumbent` [95% CI] | W/T/L (vs A2I) |
|---|---:|---:|---:|---|---|---|---|
| `FG-B3` | 323,567 | 4044.59 | 747 | 0.0000% | — | — | — |
| `FG-A2-Incumbent` | 310,740 | 3884.25 | — | +3.2615% [2.11%, 3.91%] | 45 / 35 / 0 | 0.0000% | — |
| `CG-Basic` | 310,367 | 3879.59 | 733 | +3.5149% [2.36%, 4.16%] | 54 / 26 / 0 | +0.2649% [0.17%, 0.36%] | 39 / 28 / 13 |
| `Dual-DTRE` | 310,360 | 3879.50 | 733 | +3.5167% [2.37%, 4.16%] | 54 / 26 / 0 | +0.2668% [0.17%, 0.36%] | 40 / 28 / 12 |
| `Dual-Cuts` | 310,370 | 3879.62 | 732 | +3.5078% [2.38%, 4.15%] | 54 / 26 / 0 | +0.2561% [0.16%, 0.35%] | 39 / 28 / 13 |
| **`TEPO-5s`** | **310,214** | **3877.68** | **732** | **+3.6422%** [2.51%, 4.27%] | **56 / 24 / 0** | **+0.3948%** [0.31%, 0.49%] | **44 / 24 / 12** |
| **`TEPO-12s`** | **309,359** | **3866.99** | **729** | **+3.8814%** [2.85%, 4.46%] | **58 / 22 / 0** | **+0.6476%** [0.53%, 0.80%] | **54 / 22 / 4** |

> 补充直接对比：`TEPO-5s` 相对 `Dual-DTRE` 为 **`+0.1282%`**（CI `[+0.1004%, +0.1706%]`, 34W/28T/18L）；`TEPO-12s` 相对 `Dual-DTRE` 为 **`+0.3815%`**（CI `[+0.3056%, +0.4950%]`, 49W/24T/7L），相对 `Dual-Cuts` 为 **`+0.3922%`**（49W/24T/7L）。

#### 表 5.1.2：分 Workload / 分规模表现与可证明全局最优性间隙（`TEPO-12s`）

| 分组 | 取值 | 队列数 | `TEPO-12s` vs `FG-B3` (W/T/L) | `TEPO-12s` vs `FG-A2-Inc` (W/T/L) | 平均可证明 Gap | 平均 LP Gap | 绝对最优证明数 | 均值 CPU (s) |
|---|---|---:|---|---|---|---|---:|---:|
| `profile` | `uniform` | 20 | **+12.4482%** (20/0/0) | **+0.9357%** (17/0/3) | **0.425%** | 0.343% | 0 / 20 | 10.81 |
| `profile` | `heterogeneous` | 20 | **+1.4416%** (19/1/0) | **+0.8474%** (19/1/0) | **0.210%** | 0.189% | **5 / 20** | 9.19 |
| `profile` | `paper_small` | 20 | **+1.6357%** (19/1/0) | **+0.8075%** (18/1/1) | **0.443%** | 0.380% | **4 / 20** | 10.20 |
| `profile` | `homogeneous` | 20 | 0.0000% (0/20/0) | 0.0000% (0/20/0) | **0.000%** | 0.000% | **20 / 20** | 0.23 |
| `n` | `20` | 20 | +3.4041% (13/7/0) | **+0.7841%** (13/7/0) | — | — | — | — |
| `n` | `50` | 15 | +4.7017% (10/5/0) | **+0.7268%** (10/5/0) | — | — | — | — |
| `n` | `100` | 20 | +4.1617% (15/5/0) | **+0.7127%** (14/5/1) | — | — | — | — |
| `n` | `150` | 5 | +1.5938% (5/0/0) | **+0.6032%** (5/0/0) | — | — | — | — |
| `n` | `200` | 20 | +4.0349% (15/5/0) | **+0.3978%** (12/5/3) | — | — | — | — |
| **全体** | **all** | **80** | **+3.8814%** (58/22/0) | **+0.6476%** (54/22/4) | **0.270%** | **0.228%** | **29 / 80** | **7.61** |

---

### 5.2 T2：TEPO 内部数学机制控制消融（20 队列，`5.0s` 预算，[tepo_e3_ablation_summary.csv](file:///root/projects/circpack/experiments/servicepack_dual/results/tepo_e3_ablation_summary.csv)）

| 消融版本 | 相对 `FG-B3` 均值 [95% CI] | 相对公平 `FG-A2-Incumbent` [95% CI] | W/T/L (vs A2I) | 机制独立增量贡献（vs A2I） |
|---|---|---|---|---|
| `TEPO-NoDiving` | +5.2141% [4.97%, 5.59%] | +0.3235% [0.24%, 0.44%] | 11 / 8 / 1 | 剔除 LP-Diving 后损失 **`-0.0857%`**（最大独立收益源） |
| `TEPO-NoExactPricing` | +5.2578% [5.02%, 5.61%] | +0.3744% [0.31%, 0.47%] | 10 / 9 / 1 | 剔除 Exact B&B 定价后损失 **`-0.0348%`** 及 DW 下界证明 |
| `TEPO-NoKBatch` | +5.2803% [5.05%, 5.62%] | +0.3952% [0.33%, 0.49%] | 11 / 8 / 1 | 剔除 K-Batch 重划分后损失 **`-0.0140%`** |
| **`TEPO`（完整算法）** | **+5.2933% [5.07%, 5.62%]** | **+0.4092% [0.36%, 0.49%]** | **11 / 8 / 1** | 完整闭环，全组件均呈严格正贡献 |

---

### 5.3 T3：公平等时间预算扫描（16 分层队列，1.0s–15.0s，[tepo_e4_equal_budget_summary.csv](file:///root/projects/circpack/experiments/servicepack_dual/results/tepo_e4_equal_budget_summary.csv)）

| 预算 $B$ (s) | `TEPO` vs `FG-B3-Multistart` (W/T/L) | `TEPO` vs `FG-A2-EqualBudget` [95% CI] (W/T/L) | `TEPO` vs `Dual-Cuts` [95% CI] (W/T/L) | 诚实权衡说明 |
|---:|---|---|---|---|
| **1.0 s** | +1.1215% (5/10/1) | -2.5168% [-3.21%, -0.44%] (4/5/7) | +0.0720% [+0.04%, +0.08%] (5/10/1) | 极短预算下 `ExactPatternSpace` + LP 初始化未充分展开，不敌快速 `FG-A2` |
| **2.0 s** | +2.3885% (9/7/0) | -0.9626% [-1.20%, -0.24%] (5/6/5) | -1.0519% [-1.34%, -0.19%] (4/5/7) | 2.0s 下 1 个 $N=200$ 队列在首轮 Diving/MILP 前到期；中低规模全胜 |
| **5.0 s** | +3.3892% (9/6/1) | **+0.2877%** [+0.29%, +0.29%] (**9/5/2**) | **+0.1653%** [+0.10%, +0.36%] (**8/6/2**) | **交叉点实现全面反超** |
| **10.0 s** | +3.4498% (10/6/0) | **+0.3883%** [+0.33%, +0.55%] (**9/5/2**) | **+0.0467%** [+0.01%, +0.16%] (6/5/5) | 稳定全面超越 |
| **15.0 s** | **+3.5183%** (9/6/1) | **+0.4956%** [+0.45%, +0.62%] (**10/5/1**) | **+0.1452%** [+0.12%, +0.21%] (**9/5/2**) | 收敛阶段优势持续扩大，所有 95% CI 严格不跨零 |

---

### 5.4 T4：48 个独立新随机种子队列泛化检验（[tepo_e5_generalization_summary.csv](file:///root/projects/circpack/experiments/servicepack_dual/results/tepo_e5_generalization_summary.csv)）

| 分组 | 队列数 | `FG-A2-Incumbent` vs `FG-B3` | `Dual-Cuts` vs `FG-B3` | `TEPO-5s` vs `FG-B3` | `TEPO-12s` vs `FG-B3` (W/T/L) | `TEPO-12s` vs `FG-A2-Incumbent` [95% CI] (W/T/L) |
|---|---:|---|---|---|---|---|
| **全部 48 新队列** | **48** | +2.1672% (25/23/0) | +2.1241% (30/18/0) | **+2.3187%** (33/15/0) | **+2.7384%** [1.90%, 3.59%] (**35/13/0**) | **+0.5848%** [0.48%, 0.75%] (**32 / 15 / 1**) |
| `heterogeneous` | 12 | — | +0.8095% | +1.0409% | **+1.2033%** (11/1/0) | **+0.7934%** [0.76%, 0.82%] (**11 / 1 / 0**) |
| `paper_small` | 12 | — | +1.1626% | +1.3792% | **+1.7780%** (12/0/0) | **+0.8017%** [0.68%, 0.98%] (**10 / 1 / 1**) |
| `uniform` | 12 | — | +6.5242% | +6.8548% | **+7.9724%** (12/0/0) | **+0.7438%** [0.33%, 1.04%] (**11 / 1 / 0**) |
| `homogeneous` | 12 | 0.0000% | 0.0000% | 0.0000% | 0.0000% (0/12/0) | 0.0000% (0/12/0) |

48 新种子测试中，`TEPO-12s` 对 `Dual-Cuts` 均值净赢 **`+0.6244%`**（95% CI `[+0.2983%, +1.0540%]`, 29W/15T/4L），全集平均可证明最优性间隙仅 **`0.272%`**。

---

### 5.5 T5：16 个完全未见合成电路类型鲁棒性验证（[tepo_unseen_circuits_summary.csv](file:///root/projects/circpack/experiments/servicepack_dual/results/tepo_unseen_circuits_summary.csv) & [tepo_unseen_circuits.csv](file:///root/projects/circpack/experiments/servicepack_dual/results/tepo_unseen_circuits.csv)）

为严格排除“过拟合固定 9 种基准电路”嫌疑，构建了 6 种全门原生指令（`rx, ry, rz, rzz, measure`）全新合成电路（`unseen_qft4`, `unseen_ghz5`, `unseen_qaoa6`, `unseen_bv7`, `unseen_mix6_col` [刻意与 `unseen_qaoa6` 共享 `(width=6, depth=30)` 测试碰撞安全性], `unseen_wide10` [全宽独占]），并在 `n in {20, 60}` 的 16 个新队列上测试（100% 通过 `independent_validate_schedule`）：

| 算法 | 相对 `FG-B3` [95% CI] | W/T/L (vs B3) | 相对公平 `FG-A2-Incumbent` [95% CI] | W/T/L (vs A2I) | 相对 `Dual-DTRE` [95% CI] | W/T/L (vs Dual) |
|---|---|---|---|---|---|---|
| `FG-A2-Incumbent` | +2.8818% [2.57%, 3.20%] | 12 / 4 / 0 | 0.0000% | — | — | — |
| `Dual-DTRE` | +3.6628% [3.15%, 4.18%] | 14 / 2 / 0 | +0.7996% [0.60%, 1.00%] | 10 / 6 / 0 | 0.0000% | — |
| **`TEPO` (8s)** | **+4.2723%** [4.01%, 4.53%] | **16 / 0 / 0** | **+1.4281%** [1.37%, 1.49%] | **16 / 0 / 0** | **+0.6310%** [0.37%, 0.89%] | **16 / 0 / 0** |

在全部 16 个未见合成电路队列中，`TEPO` 取得 **16 胜 0 平 0 负的全面压制**，其中 **13/16 队列直接达到 `TEPO == LB_phys`（`0.00%` 差距）**，其余 3 队列距物理极限亦仅 `0.12%–0.24%`。

---

## 六、诚实边界与未克服局限

1. **短时间预算（`<= 2.0s`）下不占优**：由于 `ExactPatternSpace` 初始化与首次 LP/Diving 周期需要约 `2–3s` 建立全局视界，在 $1.0\text{–}2.0\text{ s}$ 极短预算下对 $N=200$ 队列仍劣于直接局部邻域搜索的 `FG-A2-EqualBudget`；仅当计算预算在 `5.0s` 及以上时 `TEPO` 才进入稳定全面超越区间（若工程上线要求 $< 1\text{ s}$ 响应，推荐直接使用 `FG-A2-Incumbent`）。
2. **仅剩的 4/80 与 1/48 微小负于 `FG-A2-Incumbent` 案例**：集中于 `n=200`（如 `holdout_s70008_n200_uniform: 7569 vs 7556`, `paper_small_s90008_n200: 4832 vs 4814`），因实验刻意坚持仅从 `FG-B3` 起步不抄袭 `FG-A2` 轨迹，在 `12s` 截止前最后一个 Diving/LP 迭代未触及 `FG-A2` 恰好经过的某条 LNS 轨迹（工程融合只需引入 `FG-A2` 作为列池初始种子即可消除这极少数尾例）。

---

## 七、复现与干净文件清单

- **新增/更新核心源码**：
  - [tepo_scheduler.py](file:///root/projects/circpack/experiments/servicepack_dual/src/tepo_scheduler.py)：`ExactPatternSpace`, `_exact_price_batch_bb`, `_solve_full_type_milp`, `_tepo_k_batch_repair`, `run_tepo`
  - [temporal_envelope.py](file:///root/projects/circpack/experiments/servicepack_dual/src/temporal_envelope.py)：修复 `ub_hint` 钳位并扩展断点上限至 `48`
  - [baselines.py](file:///root/projects/circpack/experiments/servicepack_dual/src/baselines.py)：新增公平 `run_fg_a2_incumbent`
  - [test_dual.py](file:///root/projects/circpack/experiments/servicepack_dual/tests/test_dual.py)：7/7 单元测试全部通过（`Ran 7 tests in 7.895s OK`）
- **复现实验入口与数据输出**：
  - [run_tepo.py](file:///root/projects/circpack/experiments/servicepack_dual/run_tepo.py)（`--workers 16 --stages t1 t2 t3 t4 t5`）
  - 结果文件：`results/tepo_e2_80queues.csv`、`results/tepo_e2_paired_summary.csv`、`results/tepo_e3_ablation.csv`、`results/tepo_e3_ablation_summary.csv`、`results/tepo_e4_equal_budget.csv`、`results/tepo_e4_equal_budget_summary.csv`、`results/tepo_e5_generalization.csv`、`results/tepo_e5_generalization_summary.csv`、`results/tepo_unseen_circuits.csv`、`results/tepo_unseen_circuits_summary.csv`（均完整保留历史 `e0..e7` 数据未覆盖）。
