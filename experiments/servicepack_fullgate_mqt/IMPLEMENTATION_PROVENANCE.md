# 实现来源

| 功能 | 来源与边界 |
|---|---|
| 默认时延 | MQT `mqt.ionshuttler.linear.config.HardwareTiming().gates.duration_for` |
| 线性物理编译 | MQT `Architecture`、`LinearCompiler.compile`、`CompilationResult.save`、`ActionSchedule.scheduled_actions` |
| 原生资源重放 | MQT `linear.parser.parse_circuit`、`linear.expand.replay_path` |
| 前端与分解 | pytket 原有 rebase，Qiskit `transpile`、`qasm2.load`、`Operator.equiv`，以及 TK1 欧拉角适配 |
| 冻结映射 | 原 CircPack B0。旧 CX 严格模型在相同输入重建 B1/B3/A1/A2，其中 B3/A1/A2 与历史严格 makespan 逐队列核对 |
| 冻结评价 | 本实验的变时长事件调度适配，使用 ServicePack-K 的关键路径优先思路和完整生命周期屏障。无运输。共享双槽、分离双槽以及单槽是抽象资源设置 |
| 切换与读出 | 本实验参数化模型，非 MQT 原生能力 |

在 v0.3.0 中，本研究可直接用的实现位于 `mqt.ionshuttler.linear`。其 `ScheduledAction` 提供 action ID 和 Action，时刻由原生路径的 `AdvanceTime` 推导。默认实体单比特和双比特门同时锁定所用离子与 Processing Zone。原生线路入口接受末尾读出，但它不产生读出 Action。统一冻结实验中的全门指完整单、双比特门与明确保留的非酉节点，基准读出取零时长，另扫非零读出。

[Linear Compiler](https://mqt.readthedocs.io/projects/ionshuttler/en/stable/linear_compiler.html) · [实现架构](https://mqt.readthedocs.io/projects/ionshuttler/en/stable/linear_design.html) · [硬件模型](https://mqt.readthedocs.io/projects/ionshuttler/en/stable/linear_hardware_model.html)
