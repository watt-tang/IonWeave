# Physical adapter audit

Upstream MTS source is loaded without changing its .py files.

1. `InputParse.process_gate` adds dependency edges but never explicitly adds isolated root CX nodes. A one-CX QASM therefore yields an empty DAG. The adapter calls `gate_graph.add_nodes_from(cx_gate_map)`. A one-CX integration test verifies exactly one physical gate.
2. `EJFSchedule.__init__` hardcodes `neighbors={0:[1],1:[0,2],...,5:[4]}`. The original two-trap compile failed in `excess_cap_calc(2)` with `IndexError: list index out of range`. The adapter configures `neighbors={0:[1],1:[0]}` immediately after construction.
3. NetworkX 2.5 lacks `topological_generations`. Layers are computed from the actual CX DAG by predecessor depth in topological order.
4. `Analyzer.move_check` passes initial mapping dictionaries directly to mutable MachineState, altering the lists during replay. Every Analyzer is now given a deep copy, so MTS and both original QCCDSim modes replay the same initial physical state.
5. MTS adds `comm_cap=2` to each machine trap. The adapter reports that fact; occupancy checks use 12 and the experiment is not presented as proof of strict capacity-10 validity.

The official MTS `maxcut.qasm L6 15 Greedy Naive 1 0 0 FM GateSwap 1` sample completed: 1248 gates, 903 Move events, legacy score 0.04637152692578986. Full log is in `results/physical_validation/mts_official/mts_official_sample.log`.
