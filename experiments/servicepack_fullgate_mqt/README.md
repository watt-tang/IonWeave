# ServicePack-K 完整门评价

用 CPython 3.11 建立隔离环境 `.venv-ionshuttler`，安装 `requirements.lock`。在本目录运行 `./run_all.sh`。通过 TKET_PYTHON、LEGACY_PYTHON、MQT_PYTHON 覆盖三个环境的解释器。默认使用已有 pytket 1.33.1 环境以及 ServicePack-K Numba 环境。MQT_WORKERS 可调整并行评价进程数。

输入为项目已有源码 QASM 和 80 个历史队列，队列映射在 results/schedules 逐队列保存。中断后已生成的冻结映射可以复用。结果单位、模型和统计定义见报告。实验图为 figures/sensitivity.pdf；原生 MQT 编译和轨迹分别以 results/mqt_ 与 results/timeline_ 开头。
