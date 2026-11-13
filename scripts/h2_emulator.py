"""Prepare Figure 6 inputs; submit through Nexus only with --submit and configured access."""
import argparse,json,os
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--submit',action='store_true');p.add_argument('--qasm',type=Path,nargs='*',default=[]);a=p.parse_args()
out=Path('results/h2');out.mkdir(exist_ok=True,parents=True)
evidence={'requested_backend':'H2-Emulator','shots_per_circuit':1024,'credential_environment_variables_present':[k for k in os.environ if any(s in k.upper() for s in ('QUANTINUUM','QNEXUS','NEXUS_TOKEN'))],'credential_values_recorded':False,'status':'not_submitted','documentation':'https://docs.quantinuum.com/systems/trainings/h2/getting_started/','reason':'No configured Quantinuum/Nexus account or authenticated session supplied; legacy submission API sunset 2026-04-01. Cloud access requires account entitlement.'}
try:
 from pytket.extensions.quantinuum.backends.config import QuantinuumConfig
 cfg=QuantinuumConfig.from_default_config_file()
 evidence['legacy_pytket_stored_id_token_present']=bool(cfg.id_token)
 evidence['legacy_pytket_stored_refresh_token_present']=bool(cfg.refresh_token)
except Exception as exc:evidence['config_read_exception_type']=type(exc).__name__
(out/'access_evidence.json').write_text(json.dumps(evidence,indent=2));print(json.dumps(evidence,indent=2))
if a.submit:
 import qnexus as qnx
 from pytket.qasm import circuit_from_qasm
 project=qnx.projects.get_or_create('CircPack-reproduction')
 cfg=qnx.QuantinuumConfig(device_name='H2-Emulator')
 refs=[qnx.circuits.upload(circuit=circuit_from_qasm(str(f)),name=f.stem,project=project) for f in a.qasm]
 compile_job=qnx.start_compile_job(programs=refs,backend_config=cfg,optimisation_level=0,name='CircPack-compile',project=project)
 qnx.jobs.wait_for(compile_job)
 compiled=[r.get_output() for r in qnx.jobs.results(compile_job)]
 job=qnx.start_execute_job(programs=compiled,n_shots=[1024]*len(refs),backend_config=cfg,name='CircPack-Figure6',project=project)
 qnx.jobs.wait_for(job)
 for i,result in enumerate(qnx.jobs.results(job)):
  (out/f'counts_{i}.txt').write_text(str(result.download_result().get_counts()))
