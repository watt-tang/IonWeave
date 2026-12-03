# ServicePack-K 优化实验

在本目录运行 `./run_all.sh`。脚本读取同级 `servicepack_k_parallel/results/` 的冻结输入。原始 SHA-256 和 Git 状态见 `results/checkpoint.json`。Python 3.10 基础依赖沿用 ServicePack-K 的 requirements.txt。JIT 环境需要 Python 3.10、Numba 0.61.2、llvmlite 0.44.0 和兼容的 NumPy，本次用 2.2.6。可用 REPRO_PYTHON 和 JIT_PYTHON 指定解释器。

DAG 消融记录逐队列恢复点。Anytime 以队列、重复编号、方法和预算为恢复键，逐行落盘。用 REPEATS 增加重复数。单独运行 src/anytime.py --all80 可扩到历史 E2 的 80 个队列。预算实验记录可执行评估器下的完整方案，CPU 检查粒度为成本查询及方案提交。
