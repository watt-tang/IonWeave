# Observed schedule vs. paper Table 4

Observed columns are this implementation's new logical scheduling run. Paper columns are reference values; fidelity/shuttle fields remain NA for observed runs.

| size | method | actual_makespan_layers | paper_makespan_layers | makespan_delta | actual_cutoffs | paper_cutoffs | cutoffs_delta | actual_utilization_percent | paper_utilization_percent | utilization_delta_pp | actual_lrf_percent | paper_lrf_percent | lrf_delta_pp | actual_scheduling_seconds | paper_scheduling_seconds | scheduling_seconds_delta |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 20 | serial | 390 | 395 | -5 | 20 | 20 | 0 | 21.7179 | 21.6000 | 0.1179 | None | None | None | 0.0001 | None | None |
| 20 | fifo | 113 | 120 | -7 | 0 | 0 | 0 | 74.9558 | 71.1200 | 3.8358 | 71.0256 | 69.6200 | 1.4056 | 0.0003 | 0.0384 | -0.0381 |
| 20 | rectpack | 93 | 91 | 2 | 0 | 0 | 0 | 91.0753 | 93.7900 | -2.7147 | 76.1538 | 76.9600 | -0.8062 | 0.0145 | 0.0405 | -0.0260 |
| 20 | circpack | 110 | 97 | 13 | 1 | 0 | 1 | 77.0000 | 87.9900 | -10.9900 | 71.7949 | 75.4400 | -3.6451 | 0.0004 | 0.1989 | -0.1985 |
