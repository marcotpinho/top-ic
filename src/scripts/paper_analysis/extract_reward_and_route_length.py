import csv,json
from collections import defaultdict
import numpy as np
from analysis_paths import SNAPSHOT, artifact_directory, output_directory, read_result_bytes
jobs=json.load(open(SNAPSHOT/'validated_jobs.json')); manifest={j['job_id']:j for j in json.load(open(SNAPSHOT/'manifest.json'))['jobs']}; inv={r['id']:r for r in csv.DictReader(open(SNAPSHOT/'inventory.csv'))}
def sec(b,name,next_name,tail=False):
 marker=b'\n  "'+name.encode()+b'": '; i=b.rfind(marker) if tail else b.find(marker); assert i>=0,name; s=i+len(marker); e=b.find(b',\n  "'+next_name.encode()+b'":',s); assert e>s,next_name; return json.loads(b[s:e])
rows=[]; valid=[]
for n,x in enumerate(jobs):
 j=manifest[x['job_id']]
 if j.get('variant')!='TOPICC-full' or j.get('regime') not in {'C0','C1','C2','C3','Off'}: continue
 p=artifact_directory(x['artifact_dir']); rp=p/'result.json'; b=read_result_bytes(rp)
 try:
  problem=sec(b,'problem','config'); cfg=sec(b,'config','status'); front=sec(b,'front','best_feasible_incumbent',True); best=sec(b,'best_feasible_incumbent','tc_slices',True)
 except Exception as e: print('bad schema',x['job_id'],e); continue
 candidates=[s for s in front+([best] if best else []) if s.get('feasible') and s.get('motion_budget_valid',True)]
 chosen=max(candidates,key=lambda s:(float(s.get('reward',-1e99)),-float(s.get('mean_completion_time',1e99)))) if candidates else None
 total=sum(float(t['reward']) for t in problem.get('tasks',[])); reward=float(chosen['reward']) if chosen else None
 lengths=(chosen or {}).get('route_lengths') or (chosen or {}).get('path_lengths') or []
 budgets=[float(a.get('distance_budget',a.get('time_budget',0))) for a in problem.get('agents',[])]
 ell=max((l/b for l,b in zip(lengths,budgets) if b>0),default=None)
 r={'job_id':x['job_id'],'instance_id':j['instance_id'],'family':inv.get(j['instance_id'],{}).get('family'),'agents':inv.get(j['instance_id'],{}).get('agents'),'regime':j['regime'],'seed':j.get('seed'),'reward':reward,'total_reward':total,'q':reward/total if reward is not None and total>0 else None,'mean_route_length':sum(lengths)/len(lengths) if lengths else None,'maximum_route_length':max(lengths) if lengths else None,'ell':ell,'has_feasible':bool(chosen)}
 rows.append(r)
 if r['has_feasible']:valid.append(r)
 if len(rows)%250==0: print('parsed',len(rows),flush=True)
out=output_directory('E1')
with (out/'base_instance_results.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
reg=['C0','C1','C2','C3','Off']; inst=sorted({r['instance_id'] for r in rows}); vals=defaultdict(list)
for r in valid:
 if r['q'] is not None: vals[(r['instance_id'],r['regime'])].append(r['q'])
mat=np.array([[np.mean(vals[(i,g)]) if vals[(i,g)] else np.nan for g in reg] for i in inst])
with (out/'mean_reward_heatmap.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['instance_id']+reg); w.writerows([[i]+[np.mean(vals[(i,g)]) if vals[(i,g)] else '' for g in reg] for i in inst])
with (out/'mean_length_by_regime.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['regime','n_feasible','mean_agent_route_length','median_agent_route_length','mean_max_route_length','median_max_route_length','mean_ell']);
 for g in reg:
  z=[r for r in valid if r['regime']==g]; lengths=[r['mean_route_length'] for r in z if r['mean_route_length'] is not None]; mx=[r['maximum_route_length'] for r in z if r['maximum_route_length'] is not None]; ell=[r['ell'] for r in z if r['ell'] is not None];w.writerow([g,len(z),np.mean(lengths) if lengths else '',np.median(lengths) if lengths else '',np.mean(mx) if mx else '',np.median(mx) if mx else '',np.mean(ell) if ell else ''])
print('parsed',len(rows),'feasible',len(valid),'instances',len(inst),'heatmap observed',np.isfinite(mat).sum(),flush=True)
