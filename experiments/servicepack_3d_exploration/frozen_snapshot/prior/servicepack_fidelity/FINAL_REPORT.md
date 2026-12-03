# ServicePack Fidelity 验证

## 结论

在本轮可执行的 MTS/QCCDSim 模型内，ServicePack F 相对本地 CircPack 将 CX 加运输事件模型的 Makespan 降低，同时没有引入 Shuttle；主 Analyzer 的配对 Fidelity 汇总差异接近数值精度。N=20/100/150/200 的三种子样本中，平均 Makespan 分别降低 **7.62%、8.18%、7.59%、9.01%**。这支持“当前模型中效率收益没有以额外 CX/运输噪声为代价”，但**不能证明完整电路的输出 Fidelity 不变**：MTS/QCCDSim 这条路径没有对 1Q、测量、Reset、Cooling 或空闲噪声建模。

本轮 Figure 4 的可复现随机电路重建在 2Q 深度 60 处得到 MTS 内置 Analyzer 平均分数 **89.43% ± 0.91 个百分点**，与论文用 α=170 锚定约 90% 的趋势相符。由于论文没有公开电路生成器、随机种子和完整 Analyzer 配置，这属于有来源依据的**近似重建**，不是逐样本复现。

## Fidelity 模型与复现边界

论文 §III-B.2 说明以 30 个随机 CNOT 电路扫描 2Q 深度 10–100，并以深度 60 时约 170 个 2Q 门对应约 90% Fidelity 为依据选择 α=170；§V-A/Table IV 将 QCCDSim 结果称为 Fidelity。[论文 Figure 4 与 α 选择依据](https://arxiv.org/html/2512.20554v2) 本地运行显示，MTS 的 `run.py` 调用的是 MTS 仓库内置 Analyzer；其默认 `honeywell_mode=False`，门模型从 1 开始扣除门时长和链加热项。上游 QCCDSim Analyzer 默认 `honeywell_mode=True`，门基准为 0.992，参数并不相同。[MTS Analyzer](</root/projects/external/MTS-QCCD-Compiler/mts/analyzer.py:32>)、[上游 QCCDSim Analyzer](</root/projects/external/QCCDSim/analyzer.py:28>)。

两者的核心打分是逐门项的对数累加再取指数：每个门分数由基准门 Fidelity 减去门时长项及链加热项得到；GateSwap 另外计入三次门项，Split/Move/Merge 更新后续门使用的加热状态。源码把这个值称作上界/估计分数；它是 MTS/QCCDSim 的乘积式启发模型，**不是 H2 的 PST，也不是完整量子态模拟**。MTS Analyzer 仅处理 Gate、Split、Move、Merge，遇到其他事件会断言失败，因此它不能计算单量子门、测量、Reset、Cooling 或 idle error。[MTS Analyzer 的事件循环与汇总](</root/projects/external/MTS-QCCD-Compiler/mts/analyzer.py:52>)。

QASM 合并文件保留每个租户的源门、独立 classical register、测量，并按论文 §III-C 在测量后插入 Reset；Qiskit 解析及源/输出操作计数在运行中校验。[论文 §III-C](https://arxiv.org/html/2512.20554v2)、[QASM 构造与独立解析](</root/projects/circpack/experiments/servicepack_fidelity/fidelity_experiment.py:177>)。MTS 实际接收的是**明确保存的编译 CX shadow QASM**，用于运输与 Gate 事件生成；完整合并 QASM 没有被静默裁剪后冒充 MTS 输入。该分工意味着本轮 Fidelity 只覆盖 CX 与运输引起的模型效应。

Analyzer 没有 Cooling/Reset 事件。实验分别记录每批用全新 Analyzer 计算的“冷启动批次分数”，以及把所有批次事件顺序拼接、仅初始化一次 Analyzer 的“无冷却连续分数”。前者只在真实批次间确实重新初始化时才可解释为冷启动估计；本模拟器本身没有验证这个 reset/cooling 过程。两种汇总均未称作整队列 PST。队列中各批次对应不同租户任务，批次分数的算术平均只作描述统计，批次分数乘积也仅保留为条件性派生量。

## Figure 4 重建

每个深度运行 30 条 20-qubit 随机 CNOT 电路。论文没有给出电路生成的具体随机规则；本实验以每层一条随机 backbone CNOT 保证准确 DAG 深度，再加入不冲突的随机 CNOT，使 D=60 的门数期望为 170。每条电路以 MTS 2-trap 线性拓扑实际编译并经物理事件重放检查。MTS `EJFSchedule` 会把 `comm_cap` 加到每个 Trap 容量；按其 `run.py` 默认值使用 `comm_cap=2` 时，模型有效容量为每 Trap 12，而数据离子仍是 10 个。[MTS 通信容量实现](</root/projects/external/MTS-QCCD-Compiler/mts/ejf_schedule.py:63>)、[机器容量更新](</root/projects/external/MTS-QCCD-Compiler/mts/machine.py:72>)。这是 MTS 的缓冲区配置，不应误写成论文硬件只有 12 个数据离子。

| 2Q DAG 深度 | 平均 CX 数 | MTS Analyzer Fidelity 均值 ± SD | 平均 Shuttle 数 |
|---:|---:|---:|---:|
| 10 | 28.20 | 98.64% ± 0.20 | 12.13 |
| 20 | 58.10 | 97.03% ± 0.47 | 24.30 |
| 30 | 87.20 | 95.30% ± 0.48 | 37.03 |
| 40 | 113.00 | 93.64% ± 0.60 | 47.83 |
| 50 | 142.23 | 91.59% ± 0.74 | 59.40 |
| 60 | 171.33 | **89.43% ± 0.91** | 71.07 |
| 70 | 199.30 | 86.94% ± 1.45 | 85.20 |
| 80 | 224.57 | 85.24% ± 1.16 | 91.70 |
| 90 | 256.70 | 81.60% ± 1.22 | 111.20 |
| 100 | 281.07 | 79.42% ± 1.64 | 119.77 |

MTS 内置 Analyzer 的均值随深度总体近线性下降，D=60 的平均 CX 为 171.33，接近论文所述 170，平均分数接近 90%。作为模型差异诊断，同一轨迹上游 QCCDSim 默认 Honeywell 模式在 D=60 只有约 **0.00055%**，上游 Analyzer 的非 Honeywell 模式约 **63.23%**；这一量级差异证明不能把 Analyzer 默认值混用。Figure 4 主结果因此采用论文工作流中 MTS `run.py` 实际调用的 bundled Analyzer，并把上游两种模式作为敏感性输出，而非据此挑选更接近论文的结果。

## CircPack 与 ServicePack F 配对结果

输入使用已有 ServicePack v2 保存的论文小电路池队列快照，种子为 90001、90002、90003；每一对方法使用相同租户和同一份 pytket 1.33.1 编译 CX 清单。对照是在本地 CircPack 复现版与 ServicePack F 之间进行，不是作者未公开实现的二进制复现。配对执行使用 2×10 Trap、`comm_cap=0`、α=170、FM Gate、GateSwap；每个电路整 Trap 放置，因此两种方法均没有 Shuttle/Split/Merge。MTS FM 门时延在该配置下为 100 μs，模型内批次时长与 Trap CX 服务下界逐项一致。[FM 门时长实现](</root/projects/external/MTS-QCCD-Compiler/mts/machine.py:80>)。

下表中的 Fidelity 为 MTS bundled Analyzer 的**批次级分数**：均值是各批次分数的描述性平均；最低值是每条队列最低批次分数再跨种子平均。`Δ` 是配对队列的 CX 服务 Makespan 降幅。全部方法总 CX 数相同，事件中 CX 完整无缺。

| 队列 N | CircPack / ServicePack Makespan 均值 | 降幅均值（SD） | 赢 / 配对数 | CircPack / ServicePack 批次数均值 | 批次 Fidelity 均值 A / F | 最低批次均值 A / F | Shuttle A / F |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 20 | 13.90 / 12.73 ms | 7.62%（8.36） | 2 / 3 | 2.00 / 2.00 | 97.496% / 97.497% | 96.560% / 96.528% | 0 / 0 |
| 100 | 64.63 / 59.37 ms | 8.18%（2.48） | 3 / 3 | 7.33 / 7.00 | 96.819% / 96.675% | 96.335% / 96.232% | 0 / 0 |
| 150 | 98.27 / 90.80 ms | 7.59%（0.79） | 3 / 3 | 10.67 / 10.67 | 96.654% / 96.653% | 96.297% / 96.207% | 0 / 0 |
| 200 | 138.33 / 125.93 ms | 9.01%（1.76） | 3 / 3 | 14.67 / 14.67 | 96.634% / 96.632% | 96.155% / 96.149% | 0 / 0 |

MTS bundled Analyzer 的批次平均分差（F−CircPack）依次为 **+0.0003、−0.144、−0.0011、−0.0011 个百分点**。N=100 的平均批次分数有小幅下降，最低批次均值差异也很小；其余规模的平均值几乎相同。因为这批对照没有任何运输事件，所有 2Q 门面对相同 10-ion Trap、相同时长和零加热状态，故在 MTS 主模型下，按所有门连乘的冷启动批次乘积与无冷却连续分数均和 CX 总数一致，A/F 差异仅为浮点误差。批次划分会改变“批次平均”和“最低批次”这类描述统计，但并未改变全局模型乘积。

上游 QCCDSim Honeywell 模式显示更大的批次平均变化：N=100/150/200 的 F 相对 A 分别约 −2.59/−0.72/−0.78 个百分点；但同一模型下全队列冷启动乘积仍相同至数值精度。这来自固定门数被重新分配到不同大小的批次、以及不同 Analyzer 基准，不代表观察到了租户间串扰或完整系统误差。上游 Analyzer 结果与 MTS bundled 结果分开保存，**不将它们合并成一个 Fidelity 数字**。

论文 Table IV 的 CircPack Fidelity 参考值依次为 N=20/100/150/200 的 **94.50/93.92/93.16/93.66%**；本地同组 CircPack 队列的 MTS bundled 平均批次分数为 **97.50/96.82/96.65/96.63%**。这些值不是严格同口径对照：论文未公开随机队列、种子及多批 Fidelity 汇总规则；本地 N=200 的 Shuttle/Cutoff 也为 0/约 13.67，而论文表列 2/8。[论文 Table IV 与随机队列描述](https://arxiv.org/html/2512.20554v2) 因此不能把分差解释为模型误差或算法差异；作者表格 Fidelity 尚未逐值复现。

### α 敏感性

以下为种子 90001 的额外配对实验。保持原算法“完整放入电路后，累计 CX 达到或越过 α 才关闭非末批”的语义，strict-cap 未混入。小样本下 F 有时多一个批次，但 Makespan 仍较低；MTS bundled 分数与 A 接近。

| N | α | Makespan A / F (ms) | F 降幅 | 批次数 A / F | 批次 Fidelity 均值 A / F | 最低批次 A / F |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 80 | 63.5 / 55.8 | 12.13% | 13 / 14 | 98.307% / 98.427% | 97.843% / 98.196% |
| 100 | 170 | 61.9 / 55.7 | 10.02% | 7 / 7 | 96.881% / 96.883% | 96.464% / 96.213% |
| 100 | 250 | 59.4 / 55.5 | 6.57% | 5 / 5 | 95.666% / 95.667% | 94.894% / 94.781% |
| 200 | 80 | 136.6 / 116.1 | 15.01% | 27 / 29 | 98.298% / 98.414% | 97.961% / 97.883% |
| 200 | 170 | 130.5 / 116.1 | 11.03% | 14 / 14 | 96.746% / 96.745% | 96.098% / 96.155% |
| 200 | 250 | 126.0 / 116.1 | 7.86% | 10 / 10 | 95.481% / 95.479% | 94.705% / 94.970% |

该扫描每种设置只有一个种子，作为趋势和 cutoff 行为检查，不作为稳定性结论。它也没有给批次 Reset/Cooling 计入任何时间；这些时间在本地工具链中没有可信参数或事件。

## 合法性、成本与限制

- 300 条 Figure 4 轨迹的目标 DAG 深度均由 MTS 解析图重新计算确认；CX 数与输入相同，全部独立物理重放通过。
- 配对主实验与 α 扫描共 362 个批次；所有 MTS Gate 数与输入 CX 数一致。独立检查器检查 Trap 内 Gate 位置、离子操作依赖、Gate Zone/Trap/Segment/Junction 的资源冲突、Trap 与 Segment 容量及离子守恒；所有重放通过。Trap-local 对照总 Shuttle 为 0。
- 所有 362 个完整合并 QASM 均经 Qiskit 0.44.0 解析，解析指令计数与输出操作计数一致；运行时还逐源电路核对操作计数。这个检查验证语法、寄存器隔离和操作保留，不等同于对每个多租户 QASM 进行 noiseless 状态等价证明。
- 平均调度 CPU 时间（CircPack / F）为：N=20 **0.00055 / 0.01487 s**，N=100 **0.00747 / 0.10787 s**，N=150 **0.01588 / 0.17722 s**，N=200 **0.02711 / 0.25345 s**。F 用更高的离线搜索开销换取服务负载均衡；绝对时间仍低于一秒。该 CPU 值来自保存的调度运行记录，MTS Analyzer/Fidelity 运行时间不包含在内。
- 当前 MTS/QCCDSim 事件模型不含 1Q、测量误差、Reset/Cooling、idle decoherence、串扰或 shot sampling。论文 §III-C 的合并 QASM 有测量后 Reset，但 QCCDSim Analyzer 不消费这些指令。任何“ServicePack 保持完整电路可靠性”的结论都超出本轮证据范围。

## 可复现文件与判断

一键重跑命令：

```bash
cd /root/projects/circpack
experiments/servicepack_fidelity/run_all.sh
```

环境要求见 [requirements.txt](</root/projects/circpack/experiments/servicepack_fidelity/requirements.txt>)；本轮 Python 3.10.12、Qiskit 0.44.0、NetworkX 2.5、NumPy 1.25.0、Matplotlib 3.8.4。CX 编译清单来自已有 pytket 1.33.1 产物，Fidelity 脚本直接复用该清单。QCCDSim commit、MTS/Analyzer 文件 SHA-256、拓扑、门参数、种子和完整命令记录在 [config.json](</root/projects/circpack/experiments/servicepack_fidelity/results/config.json>)。

- [Figure 4 原始数据](</root/projects/circpack/experiments/servicepack_fidelity/results/figure4_raw.csv>)、[均值与误差](</root/projects/circpack/experiments/servicepack_fidelity/results/figure4_summary.csv>)、[曲线图](</root/projects/circpack/experiments/servicepack_fidelity/results/figures/figure4_fidelity.png>)。
- [配对队列记录](</root/projects/circpack/experiments/servicepack_fidelity/results/paired_queues.csv>)、[逐批 Analyzer/Fidelity 与轨迹索引](</root/projects/circpack/experiments/servicepack_fidelity/results/paired_batches.csv>)、[按 N 汇总](</root/projects/circpack/experiments/servicepack_fidelity/results/paired_summary_by_size.csv>)、[α 扫描](</root/projects/circpack/experiments/servicepack_fidelity/results/alpha_sensitivity_summary.csv>)。
- [事件轨迹目录](</root/projects/circpack/experiments/servicepack_fidelity/results/events>)、[完整合并 QASM](</root/projects/circpack/experiments/servicepack_fidelity/results/paired_full_qasm>)、[MTS CX shadow QASM](</root/projects/circpack/experiments/servicepack_fidelity/results/paired_cx_shadow>)、[合法性汇总](</root/projects/circpack/experiments/servicepack_fidelity/results/validation_summary.json>)。

**判断：在 MTS bundled CX+运输启发模型内，ServicePack F 在本轮样本上提高了执行效率，未观察到整体 Fidelity 分数损失；证据等级为条件性支持。** 由于模型没有批次冷却、测量/Reset 噪声和其他完整电路通道，不能据此宣称全电路可靠性与硬件 PST 已验证。若下一步要作完整输出 Fidelity 主张，应先扩展或校准这些噪声通道，再对合并 QASM 做端到端验证；H2 Emulator 可作为独立交叉检查，但不能补足 MTS 模拟运行时间模型。
