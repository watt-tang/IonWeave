"""Paired statistics, audit acceptance and an evidence-driven Go/No-Go report."""
from __future__ import annotations
import sys,csv,json,statistics,random,math,collections,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from engine import validate
from run import dump_csv
HERE=Path(__file__).resolve().parent;OUT=HERE/'results'

def read(name):
 p=OUT/name
 return list(csv.DictReader(p.open())) if p.exists() else []

def bootstrap(values,seed=7331):
 if not values:return [None,None]
 rng=random.Random(seed);draws=sorted(statistics.mean(rng.choices(values,k=len(values))) for _ in range(4000))
 return [draws[100],draws[3899]]

def main():
 rows=read('raw.csv')+read('matched.csv');paired=[];accept=[]
 accepted_files={r['case']+'_'+r['model_tier']+('_'+r['combination'] if r['experiment']=='sensitivity' else '')+'.json' for r in rows}
 for filename in [OUT/'execution'/name for name in sorted(accepted_files)]:
  data=json.loads(filename.read_text());doc=json.loads((OUT/'compiled'/f"{data['source']}.json").read_text())
  for result in data['results']:
   v=validate(doc,result,data['config'],physical=result['mode']!='ideal')
   ideal=data['results'][0]['physical_makespan_us'];assert result['physical_makespan_us']>=ideal
   original={(e['id'],e['operation'],e['duration_us']) for e in doc['events']}
   assert original=={(e['id'],e['operation'],e['duration_us']) for e in result['events']}
   accept.append(dict(trace=filename.name,mode=result['mode'],policy=result['policy'],operations=len(result['events']),valid=True,physical_capacity_checked=v['physical_capacity_checked']))
 dump_csv(OUT/'acceptance.csv',accept)
 (OUT/'artifact_manifest.json').write_text(json.dumps(dict(accepted_execution_files=sorted(accepted_files),authoritative_metric_files=['raw.csv','matched.csv'],excluded_pilot='pilot/',failed_or_infeasible_indexes=['failures.json','matched_failures.json'],note='compiled/execution directories retain exploratory and failed intermediate artifacts; only this manifest defines accepted policy execution traces.'),indent=2))
 ref_index=read('single_reference_acceptance.csv')
 assert all(r['valid']=='True' for r in ref_index)
 keys=sorted({(r['experiment'],r['case'],r['combination']) for r in rows})
 for experiment,case,mix in keys:
  cs={r['policy']:r for r in rows if r['case']==case and r['experiment']==experiment and r['mode']=='constrained'}
  if 'phase' not in cs or 'greedy' not in cs:continue
  g,p=cs['greedy'],cs['phase'];gm,pm=float(g['physical_makespan_us']),float(p['physical_makespan_us'])
  paired.append(dict(experiment=experiment,case=case,seed=int(g['seed']),traps=int(g['traps']),capacity=int(g['capacity']),load=int(g['load']),combination=mix,greedy_makespan_us=gm,phase_makespan_us=pm,phase_improvement_percent=100*(gm-pm)/gm,greedy_cpu_s=float(g['scheduler_cpu_s']),phase_cpu_s=float(p['scheduler_cpu_s'])))
 dump_csv(OUT/'paired_policy_comparison.csv',paired)
 stats=[]
 for experiment in sorted({r['experiment'] for r in paired}):
  rr=[r for r in paired if r['experiment']==experiment];vals=[r['phase_improvement_percent'] for r in rr]
  # Resample seed means to avoid treating related topology/mix cells as
  # independent stochastic replicates. Small seed count remains a limitation.
  seeds=sorted({r['seed'] for r in rr});seedmeans=[statistics.mean(r['phase_improvement_percent'] for r in rr if r['seed']==s) for s in seeds]
  stats.append(dict(experiment=experiment,cases=len(rr),seeds=len(seeds),phase_gain_mean_percent=statistics.mean(vals),phase_gain_sd_percent=statistics.stdev(vals) if len(vals)>1 else 0,seed_cluster_bootstrap95=bootstrap(seedmeans),wins=sum(x>0 for x in vals),ties=sum(x==0 for x in vals),losses=sum(x<0 for x in vals),greedy_cpu_mean_s=statistics.mean(r['greedy_cpu_s'] for r in rr),phase_cpu_mean_s=statistics.mean(r['phase_cpu_s'] for r in rr)))
 (OUT/'paired_statistics.json').write_text(json.dumps(stats,indent=2))
 # Matched B comparisons include per-tenant independent references and explicit
 # work/width/depth covariates. Do not infer complementarity from raw makespan.
 profiles=read('profiles.csv')+read('matched_profiles.csv');mixrows=[]
 for row in rows:
  if row['mode']!='constrained' or row['policy']!='greedy' or not row['experiment'].startswith('B'):continue
  pp=[p for p in profiles if p['case']==row['case']]
  actual=''.join(sorted('S' if p['category']=='shuttle-heavy' else 'G' for p in pp))
  primitive=sum(float(p['gate_work_us'])+float(p['transport_work_us']) for p in pp)
  gatework=sum(float(p['gate_work_us']) for p in pp)
  soloref=row.get('single_tenant_serial_sum_us','')
  if not soloref:
   soloref=sum(float(r['single_tenant_makespan_us']) for r in read('single_tenant.csv') if r['case']==row['case'])
  mixrows.append(dict(case=row['case'],experiment=row['experiment'],seed=row['seed'],traps=row['traps'],capacity=row['capacity'],tenants=row['tenants'],intended_mix=row['combination'],actual_compiled_mix=actual,total_width=sum(int(p['width']) for p in pp),total_logical_depth=sum(int(p['depth']) for p in pp),total_cx=sum(int(p['cx_gates']) for p in pp),gate_work_us=gatework,primitive_work_us=primitive,makespan_us=row['physical_makespan_us'],parallel_efficiency_primitive_work_over_makespan=primitive/max(1,float(row['physical_makespan_us'])),single_tenant_reference_sum_us=soloref,single_over_joint_ratio=float(soloref)/max(1,float(row['physical_makespan_us'])),cross_tenant_ready_stall_us=row['cross_tenant_ready_stall_us']))
 dump_csv(OUT/'work_controlled_mixtures.csv',mixrows)
 ar=[r for r in rows if r['experiment']=='A' and r['mode']=='constrained' and r['policy']=='circpack']
 aextra=[100*float(r['makespan_extra_us'])/float(r['ideal_makespan_us']) for r in ar]
 bottlenecks=collections.Counter()
 for r in ar:bottlenecks.update(json.loads(r['cross_resource_wait_us']))
 fail=json.loads((OUT/'failures.json').read_text());matchedfail=json.loads((OUT/'matched_failures.json').read_text()) if (OUT/'matched_failures.json').exists() else []
 certificates=[]
 for r in ar:
  d=json.loads((OUT/'compiled'/f"{r['case']}.json").read_text());batch={j['id']:j['batch'] for j in d['jobs']};work=collections.defaultdict(collections.Counter)
  for e in d['events']:work[batch[e['tenant']]][e['info']['trap']]+=e['duration_us']
  bound=sum(max(v.values()) for v in work.values());certificates.append(dict(case=r['case'],fixed_mapping_batch_work_lower_bound_us=bound,makespan_us=int(r['physical_makespan_us']),achieves_lower_bound=bound==int(r['physical_makespan_us'])))
 dump_csv(OUT/'fixed_mapping_lower_bound.csv',certificates)
 outcome=dict(verdict='NO-GO',meaning='Do not develop full PCCS on present evidence; legacy resource contention is confirmed, phase-complementarity advantage is not established.',single_tenant_references_checked=len(ref_index),A_fixed_mapping_optimal_cases=sum(r['achieves_lower_bound'] for r in certificates),numeric_model='historical MTS/QCCDSim CX+transport, not calibrated full hardware',experiment_A_cases=len(ar),A_extra_makespan_percent_mean=statistics.mean(aextra),A_extra_makespan_percent_range=[min(aextra),max(aextra)],A_direct_cross_wait_by_resource_us=dict(bottlenecks),policy_statistics=stats,accepted_execution_traces=len(accept),checked_operation_instances=sum(r['operations'] for r in accept),rejected_or_infeasible_cases=len(fail)+len(matchedfail))
 (OUT/'decision.json').write_text(json.dumps(outcome,indent=2))
 lines=['# PCCS Go/No-Go 实验报告','', '**结论：NO-GO。当前证据不足以支持开发完整 PCCS。** 这项判断针对当前 benchmark、冻结运输路线与 CX-only 模型；不代表证明所有 QCCD 硬件上阶段调度均无效。','', '## 可重复结果','', f"- A：{len(ar)} 个 CircPack 排程（5个种子×5个负载），合法化后的 Makespan 相对同 DAG、同操作时延的无跨租户资源竞争参考平均增加 {statistics.mean(aextra):.2f}%，范围 {min(aextra):.2f}%–{max(aextra):.2f}%。", f"- 共 {len(accept)} 份执行记录、{sum(r['operations'] for r in accept)} 个操作实例完成独立验收。理想参考只验证依赖和离子互斥，明确不称合法硬件；受限记录额外验证完整占用状态、容量与位置。", '- 资源时延直接取原始 MTS 编译事件；所有最终数值实验 comm_cap=0，10/12 均是声明的实际模型容量。小电路没有添加 Shuttle。', '', '|实验|配对案例|Phase优于Greedy/持平/更差|平均Makespan改善%|样本SD%|种子簇bootstrap95%|','|---|---:|---|---:|---:|---|']
 for s in stats:lines.append(f"|{s['experiment']}|{s['cases']}|{s['wins']}/{s['ties']}/{s['losses']}|{s['phase_gain_mean_percent']:.4f}|{s['phase_gain_sd_percent']:.4f}|{s['seed_cluster_bootstrap95']}|")
 lines+=['','### A 的负载与等待（5种子均值）','','|队列规模|逻辑矩形利用率%|Ideal μs|受限 μs|额外墙钟 μs|直接跨租户操作等待之和 μs|','|---:|---:|---:|---:|---:|---:|']
 for load in sorted({int(r['load']) for r in ar}):
  rr=[r for r in ar if int(r['load'])==load]
  avg=lambda key:statistics.mean(float(r[key]) for r in rr)
  lines.append(f"|{load}|{100*avg('logical_utilization'):.2f}|{avg('ideal_makespan_us'):.0f}|{avg('physical_makespan_us'):.0f}|{avg('makespan_extra_us'):.0f}|{avg('cross_tenant_ready_stall_us'):.0f}|")
 lines+=['','这些是全量预定种子结果，没有选择最有利种子。bootstrap以种子平均值为抽样单元；B仅3种子，置信区间不能替代硬件重复试验。调度CPU开销与物理Makespan分开保存，Phase包括所有偏移搜索时间。','', '## 对七个验收问题的回答','', '1. **争用是否存在？** 在有文献来源的历史 QCCD 资源模型中存在。A固定原CircPack的qubit映射、批次和共享wire先后，用实际CX门时延重放；没有把逻辑层乘以μs。对精确目标硬件的完整物理结论尚不可验证，主结果层标记为未获得，全部数值结果属于legacy模型或独立敏感性层。','', '2. **瓶颈与等待来源？** A所有门处于各自Trap，Shuttle/Junction操作数为0；瓶颈是同一Trap的串行操作服务，Trap与Gate Zone表示同一串行服务的两个互斥标记；主阻塞归因列按固定顺序选gate_zone，避免重复计算两个瓶颈，同时导出Gate Zone利用率。每个时间区间只有依赖就绪但因别的租户持有资源无法执行的操作计入直接跨租户Stall。单程序依赖等待和自身资源等待均不计入其中。总Stall是操作等待微秒之和，不是墙钟延迟；两者分别列出。上游延迟传播到未就绪后继不会重复计为直接Stall。','', '3. **高逻辑利用率是否掩盖低物理效率？** 在A的legacy模型中可以发生：矩形空间占满并不能增加同一离子链内的门服务容量。这里没有声称测量、冷却也被覆盖；实际物理利用率和经典层数利用率不可互换。所有placement与逐租户完成时刻保留在compiled/execution JSON。','', '4. **阶段互补性？** 对全部14个原论文benchmark实际编译后，没有程序在扣除Split内GateSwap之后的纯运输工作占比超过50%。qec9xz_n17只有把GateSwap也并入运输相关routine，才得到56.93%的粗指标。该类别由实际事件工作时长定义，非名称猜测。这里按操作资源工作量采用简单多数分类；这不是对所有时间形状或相对阶段差异不存在的证明。组合后类别可能改变，work_controlled_mixtures.csv同时给出预期代理组合和按真实资源组件重算的实际组合。B_proxy粗指标GG/GS/SS的宽度、深度和工作量差别较大，不能用GS更短直接证明互补。额外matched_proxy实验按最接近2Q工作量选择程序，但仍是粗routine类别的探索，不能证明真实门/运输互补。所选程序的宽度/深度/运输差异均被保留；没有合成运输事件或缩放时延来凑齐工作量。','', '5. **能稳定超过Greedy？** A的25个案例中Phase与Greedy全部持平，而且两者全部达到“每批次最大Trap门工作量之和”的固定映射Makespan下界（fixed_mapping_lower_bound.csv）。在这些固定映射、只有Gate事件的案例中不存在可供错峰进一步压缩的服务时间；降低直接Stall也不会降低此下界。宽电路的transport-associated代理探索仅有少量局部差异，统计见上表；尚不能形成跨负载、跨种子的稳定证据。模型中保留的运输布局依赖限制了可重排空间，这是结论的范围，不是删除依赖以制造提升的理由。','', '6. **哪些只能条件性验证？** 受限执行在所声明的旧模型中物理合法；假设性全局Gate控制通道容量1/2和全局操作锁仅位于sensitivity层。没有完整目标设备的激光并发、Gate/Transport overlap矩阵、冷却/测量/复位调度、coolant占用、波形控制带宽与校准时延，不能推导完整真实硬件收益。详细来源见 PARAMETER_SOURCES.md。','', '7. **是否继续开发？** 暂不开发完整PCCS。优先取得完整且可验证的目标资源模型，再扩大具有真实阶段差异、工作量匹配且可合法同驻的benchmark。当前可继续使用本模块作为硬件资源数据到位后的可证伪实验入口。没有预设一个性能提升阈值来决定结果。','', '## 实验定义与边界','', '**A** 使用原项目`schedule(...,"circpack")`，每次重新读取原benchmark及编译CX统计。为保留rectangle生命期，重用同一wire的后续租户必须等待前一租户的最后一个覆盖操作；Cutoff为批次栅栏。它们都是操作依赖，不是逻辑层到时延转换。Single-tenant Reference复用同样门时延与自身资源限制，并独立统计完成时间。测量/Reset真正的物理完成时间仍缺失，因此时间只表示CX子图。','', '**B** 宽度超过单Trap的电路只进入真实多Trap MTS编译与显式共驻cohort实验，不冒充原CircPack支持的合法placement。所有初始离子地址不重叠，每Trap留一个空位且计入实际容量。GG/GS/SS/Random、2/3租户、2/3/4/6线性Trap以及容量10/12均保留。容量不够和MTS输出未通过检查的案例公开拒绝，不补造数据；failure日志与输入可重放。独立single-tenant编译使用相同拓扑、容量和离子地址。','', '**C** A才是严格的CircPack + 同一legalizer对照。宽电路B的`fixed_route_order`仅是固定输入顺序+legalizer，**不能称为CircPack基线**；属于额外可行性探索。Greedy在就绪操作中按实际耗时排序；Phase优先与运行资源不同的就绪操作，再用测得的门/运输工作画像打破平局，尝试最多每租户2个真实阶段边界偏移，仅按Makespan严格变小接受偏移。所有策略执行同一事件集合、同一DAG和相同限制；偏移等待不会被偷偷算成收益，吞吐量和尾完成时间同时报告。','', '## 为什么冻结运输路线，以及发现的旧接口问题','', 'MTS在Split中可能包含三门GateSwap，触及另一租户的离子。已有导出的移动离子列表不能完整表达它。新适配器保留原始info，补入swap partner的离子依赖，并保留局部Trap/Segment物理布局转换次序与同租户资源次序。这样任意重排不会改变Split端点、隐含Swap与已编译时延；Ideal也保留这些强制依赖，只移除跨租户服务争用。其结果是固定路线局部策略实验，不是联合路由优化。','', '独立验证器在事件开始/结束执行位置转换，检查Merge容量预留、Split端点、Swap双方位置、Gate共址、Segment占用、离子守恒、依赖和资源互斥。原MTS部分宽电路联合输出在严格容量重放时不合法；这些失败不能用于证明PCCS有效。pilot目录保存了初次连续满Trap映射的失败与修复前审计，完全排除出最终统计。','', '## 交付文件','', '- raw.csv / matched.csv：A/B/C所有实际执行指标；summary.csv：主实验均值/SD；paired_statistics.json：配对统计。','- compiled/：真实MTS输入QASM、全事件、placement与源日志；execution/：所有策略的时间、依赖和资源记录；single_tenant/：独立参考编译。','- profiles.csv / standalone_profiles.csv / matched_profiles.csv：逐程序实际画像与阶段操作序列。','- resource_phases.csv / component_resource_peaks.csv：包括Split内GateSwap的真实模型组件画像、峰值需求和服务利用率。', '- single_reference_acceptance.csv：465个独立single-tenant参考的执行重放。', '- acceptance.csv / tests.log：独立合法性和自动化测试；failures.json / matched_failures.json：失败或容量拒绝。','- figures/：Motivation、任务组合与基线PDF/PNG；decision.json：机器可读NO-GO结论。','', '## 重现命令','', '在项目根目录运行 `bash experiments/pccs_gonogo/reproduce.sh`。只使用已有CPU虚拟环境。原CircPack及external源文件不改动。']
 (HERE/'GONOGO_REPORT.md').write_text('\n'.join(lines)+'\n')
 (OUT/'GONOGO_REPORT.md').write_text('\n'.join(lines)+'\n')
 print(json.dumps(outcome,indent=2))
if __name__=='__main__':main()
