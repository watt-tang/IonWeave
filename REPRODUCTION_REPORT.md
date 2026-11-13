# CircPack 复现与独立验收报告

本报告记录实际运行结果。论文参考值来自 https://arxiv.org/pdf/2512.20554v2 。checkpoint 为 `7a80f82`；原始结果仍保留在 `results/run-seed-20554/`。CPU 环境、源仓库 commit 和 MTS 源码 SHA256 见 `results/environment.json`；依赖锁见 requirements-physical.lock 与 requirements-tket.lock。

## 完成状态

- 已实现并测试 Algorithm 1/2 的逻辑解释、Trap Skyline、α=170、真实 rectpack 0.2.2 基线、JSON/CSV/QASM 导出。
- Table 3 全部 14 项已在 pytket 1.33.1 上实际编译；宽度和 2Q 数量全部吻合。原生门 pass 未公开，深度不能全部精确复现。
- Table 4 全部 16 项已实际运行 MTS 运输编译和其 Analyzer；同时运行原始 QCCDSim Analyzer 的 honeywell_mode=True/False，保留逐批日志。
- 30 个固定连续种子运行 Table 4 逻辑统计，3个种子完成Table4物理编译统计；10 个种子运行 5 Workers、1000/2000/3000 circuits。Figure 7 为三个种子、10–150 电路的 MTS 实验。
- H2 没有获得认证或设备权限，未提交云作业；mixed14的CircPack因13–18宽输入超过单Trap而明确阻塞，输入与其他方法QASM已保留；Table 5 只作为论文参考，未称本地复现。

## 1. 14 次 Cutoff 与 8 次差异

当前 seed20554、N=200 队列有 2627 个 CX；逐批门数和频次见 `results/cutoff_audit.json`。14 个阈值边界符合逐电路放置后检查 `CNOT >= 170` 的伪代码。Skyline 的坐标不会改变总门数；从阈值后检查改成阈值前检查也不会把该队列可靠地变成 8 次。

八类小电路的门数为 [2,8,6,17,10,11,30,16]，均匀独立抽样期望 N=200 共 2500 门。8 次或更少边界至多容纳 9×199=1791 门。精确整数卷积给出的概率上界为 6.8233e-12；这证明不能将差异简单解释为普通随机种子波动。论文未给出队列、抽样权重、种子或统计代码，无法确定它是否使用了不同队列、不同计数或不同 α 处理。没有为了凑 8 次修改阈值或选择种子。

修复了确实存在的差异：四个 RevLib 源文件没有测量，原合并器因而没有复位这些离子。现加入终态读出和读出后 Reset，四个深度正好与 Table 3 一致；N=200 makespan 从旧 981 变为 1010，Cutoff 仍是14。当前利用率77.11%，没有伪称达到89.35%。

Algorithm 2 另有明显伪代码错误：mini=0 后比较非负候选 < mini；skyline 切片把时间 mini 当 qubit 下标；重置 G 后计算 Tw 导致漏算批次；分母 qi 应为设备容量。实现按正文的 minimax 放置、qubit_start 切片、逐批 makespan 累加和 Q=20 计算。阈值按伪代码允许最后一个完整电路越过170，严格公式(7)与此存在差异。

## 2. Table 3 编译

源文件指标（raw_source_metrics.csv）、CX 分解指标和 Quantinuum 原生门编译要分别解释。固定 pipeline 是 DecomposeBoxes → DecomposeMultiQubitsCX → AutoRebase(TK1,CX,Measure,Reset,Barrier)，适合 MTS 的 CX 输入，但 TK1/CX 并非 H2 实际原生门集。Quantinuum 扩展0.38.0 的 machine_debug 编译仅用于离线 pass 敏感性分析，绝不作为 H2 模拟结果。其 optimisation_level 0/1/2 结果见 `quantinuum_native_sensitivity.csv`。

|电路|论文深度|CX/TK1编译深度|论文2Q|编译2Q|
|---|---:|---:|---:|---:|
|grover_n2|16|12|2|2|
|fredkin_n3|19|12|8|8|
|toffoli_n3|18|13|6|6|
|3_17_13|23|23|17|17|
|adder_n4|23|12|10|10|
|4mod5-v1_22|13|13|11|11|
|4gt13_92|39|39|30|30|
|mod5mils_65|22|22|16|16|
|adder_n10|142|100|65|65|
|multiply_n13|98|43|40|40|
|bv_n14|41|17|13|13|
|multiplier_n15|574|256|246|246|
|qec9xz_n17|53|16|32|32|
|bigadder_n18|284|153|130|130|

所有源文件由成熟 Qiskit QASM2 parser 读取，包括 custom majority/unmajority 的 adder。adder_n10 错误404下载已替换为 QASMBench small/adder_n10 的真实文件。其余中型电路来自 medium/；SHA256 已更新。四个 RevLib 无测量输入增加终态读出；其余差异来自原生门展开、1Q 合并/优化、barrier 深度定义和缺失的原论文 pass 配置。没有直接采用论文深度作为程序输入。

## 3. Table 4 实测逻辑与运输结果

种子20554；各规模沿同一个 Random RNG 流；8类均匀有放回采样。CPU调度时间只包含调度，不含物理编译；见CSV。

|N|方法|本地层数|论文层数|Cutoff|Shuttle本地/论文|MTS默认批均分数%|论文分数%|
|---:|---|---:|---:|---:|---:|---:|---:|
|20|serial|390|395|20|0/0|99.710|99.72|
|20|fifo|113|120|0|5/2|94.178|94.32|
|20|rectpack|93|91|0|1/7|94.350|93.63|
|20|circpack|110|97|1|0/0|97.145|94.5|
|100|serial|1832|1757|100|0/0|99.740|99.75|
|100|fifo|438|422|0|21/30|74.919|71.73|
|100|rectpack|409|379|0|7/23|76.938|74.04|
|100|circpack|499|405|7|0/1|96.804|93.92|
|150|serial|2795|2620|150|0/0|99.738|99.76|
|150|fifo|670|596|0|52/33|60.165|63.98|
|150|rectpack|589|529|0|5/19|67.269|66.76|
|150|circpack|724|575|10|0/3|96.481|93.16|
|200|serial|3809|3762|200|0/0|99.731|99.74|
|200|fifo|892|870|0|34/41|54.830|49.38|
|200|rectpack|802|779|0|9/20|57.916|54.84|
|200|circpack|1010|852|14|0/2|96.474|93.66|

该表的本地分数不是端到端保真度，也不是 PST。MTS analyzer 默认 honeywell_mode=False，原始 QCCDSim 默认 True；两者加热常数也不同。results/qccdsim_model_comparison.csv 展示所有设置：N=200 CircPack 原始默认批均分数仅24.03%，显式关闭 honeywell_mode 才为96.47%；因此论文未公开的噪声开关/聚合设置会实质改变结论。真实原始 Analyzer 的两种设置已对同一物理事件执行，输出在每批日志和 physical_schedule.json。MTS 使用其原有 FM/GateSwap、split/merge=80、shuttle=5、2路junction=5，单位继承原工具微秒模型。这些是旧工具模型参数，不是 H2 校准数据。

每批采用新 Analyzer（冷初始化）；无冷却时间或复位错误。跨批输出 batch_fidelity_mean 与独立批次乘积两个量；论文未公布其批次平均方式，所以不以任一量宣称完全复现。乘积表示整队列在独立模型下全部成功的分数，与用户平均输出质量不同。

## 4. 物理接口与合法性范围

适配器生成固定物理qubit映射的 CX shadow QASM，由原 MTS InputParse/EJFSchedule 运行，逐条输出 Gate/Split/Move/Merge、时间、资源和依赖。孤立根CX未加入DAG的上游缺陷通过 add_nodes_from 修复；L6硬编码邻接通过实例的实际邻接配置修复。原仓库文件没有改动。

MTS 默认 comm_cap=2，会将10容量Trap扩为12。初始20个离子固定为0–9、10–19；验证按操作容量12和Segment容量16执行。在严格2×10、20离子全占满条件下，该运输编译器依赖缓冲位的假设不成立，因此本结果不能证明严格容量10时的基线合法性。CircPack无跨Trap门，不需要运输缓冲。论文没有公开其缓冲容量设置。严格容量10的单跨Trap CX最小实例已实际运行并在上游rebalance路径失败，完整输入/异常见 results/strict_capacity_probe。

MTS只编译CX子图，排除1Q/测量/Reset；shadow保存每根物理wire上的CX先后，但没有把逻辑层转换成物理release time。事件检查证明的是该子图的离子守恒、门共址、运输依赖和资源互斥；完整多租户电路的物理测量/复位生命周期尚未被MTS建模，不能宣称已完成全物理语义验收。

独立验证：Qiskit QASM2 解析全部14个源文件与514份Table4合并QASM；20电路×4方法的80个输出在Aer无噪声1024 shots下与独立执行一致。全部规模的语义结果见 validation/qasm_all/validation_report.json；自动化单元测试14项，含阈值恰好170、最后一项不新增空批、第二Trap放置和RevLib Reset回归。

## 5. 多种子、Figure 7 与 Table 6

results/sampling_sweep 包含30种子原始结果、均值/标准差和逐类频率；results/multiworker_sweep 含10种子×3规模×5worker。Figure 7 的点来自实际MTS Move事件，结果位于results/figure7，图位于figures。论文Figure7没有发布逐点数字和种子，未从图片编造精确数值。

Table6 当前是小电路池的可复现对照，不能声称精确重现。论文Table6没有公开电路组成，报告每worker约9k–28k层，当前小电路池约1k–3k层；差异明显，不能归结为CPU或随机种子。中型13–18宽电路超出单Trap，Algorithm2没有给出此情况的完整放置规则。本轮没有发明新的跨Trap调度优化；因此原Table6的输入与大电路策略仍缺失。

## 6. H2、Table5、PartIIProject 与后续缺口

H2访问检查没有发现Quantinuum/Nexus凭据变量；access_evidence.json记录无密钥值的证据。官方文档说明云访问需要账户权限，旧API于2026-04-01终止，当前提交路径为Nexus。scripts/h2_emulator.py保留1024 shots真实云提交入口；只有获得已登录Nexus session和合法设备权限后可执行 --submit。没有将Aer/machine_debug分数标成H2数据。

Table5的Toronto/Manhattan硬件、校准噪声与原始作业均不可得；原论文自身采用前人发表的输入与保真度数据，故本项目只保留有来源参考，不称独立硬件复现。

PartIIProject QCCDCircuit继承stim.Circuit；其QEC/Clifford工作流不能无损表示包含T/Tdg的RevLib通用电路。源码确认后采用MTS通用CX运输与QCCDSim原有模型复用，未以PartII结果替代原论文数据。

继续开展物理时间/Junction/Gate Zone实验，已有旧工具的Move/Junction互斥与单Trap串行门事件可直接作为接口。真正缺少：目标设备的Gate Zone位置/并发门容量、严格容量与运输缓冲拓扑、分裂/合并/穿越/冷却/测量/复位的实测分布、同时运输与激光操作限制、真实退相干和热复位参数，以及H2私有运输编译器。可在明确声明旧QCCDSim模型假设下做事件实验，但不能将旧参数标注为H2硬件预测。

## 一键运行

执行 `bash scripts/install_environments.sh`，然后 `bash scripts/reproduce_all.sh`。环境使用Python3.10，完全CPU。原始仓库只读；产生的临时文件与日志均写入本项目。
