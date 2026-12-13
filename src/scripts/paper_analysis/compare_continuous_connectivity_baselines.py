import csv,json,pathlib,sys,collections,math
import numpy as np
from analysis_paths import SNAPSHOT as root, artifact_directory, instance_file, output_directory, read_result_bytes
jobs=json.load(open(root/'validated_jobs.json')); manifest={j['job_id']:j for j in json.load(open(root/'manifest.json'))['jobs']}
def section(text,n):
 m='\n  "'+n+'": ';i=text.find(m);assert i>=0,n;start=i+len(m);return json.JSONDecoder().raw_decode(text,start)[0]
def hv(points):
 pts=[(x,y) for x,y in points if math.isfinite(x) and math.isfinite(y) and x<=1 and y<=1]
 xs=sorted({x for x,y in pts}|{1.});area=0.
 for l,r in zip(xs,xs[1:]):
  by=min((y for x,y in pts if x<=l),default=1.);area+=(r-l)*max(0,1-by)
 return area
cache={}; all_points=[]; problems={}
selected=[x for x in jobs if manifest[x['job_id']].get('variant') in {'TOPICC-full','TOPCC-native','TOPCC-matched'} and (manifest[x['job_id']].get('regime')=='C0' or manifest[x['job_id']].get('variant','').startswith('TOPCC-'))]
for k,x in enumerate(selected):
 j=manifest[x['job_id']]; a=float(j.get('alpha',j.get('config',{}).get('alpha'))); iid=j['instance_id']; var=j['variant']; p=artifact_directory(x['artifact_dir']); text=read_result_bytes(p/'result.json').decode()
 prob=problems.get(iid)
 if prob is None: prob=json.load(open(instance_file(j['instance']))); problems[iid]=prob
 total=sum(float(t['reward']) for t in prob['tasks']); budgets=[float(z.get('distance_budget',z.get('time_budget',0))) for z in prob['agents']]
 if var=='TOPICC-full':
  front=section(text,'front'); best=section(text,'best_feasible_incumbent');
  reward_sols=[s for s in front+([best] if best else []) if s and s.get('feasible') and s.get('motion_budget_valid',True)]
  hv_sols=[s for s in front if s and s.get('feasible') and s.get('motion_budget_valid',True)]
 else:
  solutions=section(text,'solutions'); best=section(text,'best_connected')
  reward_sols=[s for s in solutions if s.get('budget_valid') and s.get('constant_connected')]
  if not reward_sols and best: reward_sols=[best]
  hv_sols=[s for s in solutions if s.get('budget_valid') and s.get('constant_connected')]
  if var=='TOPCC-matched': hv_sols=[s for s in hv_sols if s.get('budget_valid') and s.get('constant_connected') and (s.get('kinematic_solution') or {}).get('feasible')]
 def metrics(s, for_hv=False):
  if var=='TOPICC-full': reward=float(s.get('reward',0)); lens=s.get('route_lengths') or s.get('path_lengths') or []
  elif for_hv and var=='TOPCC-matched':
   phys=s.get('kinematic_solution') or {}; reward=float(phys.get('reward',s.get('reward',0))); lens=phys.get('route_lengths') or s.get('path_lengths') or []
  else: reward=float(s.get('reward',0)); lens=s.get('path_lengths') or []
  ell=max((float(l)/budget for l,budget in zip(lens,budgets) if budget>0),default=None)
  return {'reward':reward,'q':reward/total if total else None,'ell':ell}
 pts=[metrics(s) for s in reward_sols]; choice=max(pts,key=lambda r:r['reward'],default=None)
 archive_pts=[metrics(s,True) for s in hv_sols]; points=[(1-p['q'],p['ell']) for p in archive_pts if p['q'] is not None and p['ell'] is not None]
 cache[(iid,a,j.get('seed'),var)]={'job_id':x['job_id'],'instance_id':iid,'alpha':a,'seed':j.get('seed'),'variant':var,'regime':j.get('regime'),'reward':choice['reward'] if choice else None,'q':choice['q'] if choice else None,'ell':choice['ell'] if choice else None,'hv':hv(points),'archive_points':len(points),'feasible':bool(choice)}
 if k%250==0: print('parsed',k+1,'/',len(selected),flush=True)
# Pair by instance, seed, alpha
reg=['TOPCC-native','TOPCC-matched']; pairs=[]; planned=[]
cohort_ids=sorted({x['instance_id'] for x in jobs})
keys=sorted({(iid,a,42) for iid in cohort_ids for a in (.05,.10,.25,.50)},key=str)
for iid,a,seed in keys:
 t=cache.get((iid,a,seed,'TOPICC-full'))
 for b in reg:
  base=cache.get((iid,a,seed,b)); planned.append((iid,a,seed,b))
  ok=bool(t and base and t['feasible'] and base['feasible'])
  pairs.append({'instance_id':iid,'alpha':a,'seed':seed,'baseline':b,'topicc_job_id':t['job_id'] if t else None,'baseline_job_id':base['job_id'] if base else None,'paired':ok,'topicc_reward':t['reward'] if t else None,'baseline_reward':base['reward'] if base else None,'topicc_q':t['q'] if t else None,'baseline_q':base['q'] if base else None,'reward_difference':t['reward']-base['reward'] if ok else None,'topicc_hv':t['hv'] if t else None,'baseline_hv':base['hv'] if base else None,'hv_difference':t['hv']-base['hv'] if t and base else None,'exclusion_reason':None if ok else 'no_validated_feasible_incumbent'})
E=output_directory('E3')
with (E/'paired_results.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(pairs[0]));w.writeheader();w.writerows(pairs)
summary=[]
for a in sorted({r['alpha'] for r in pairs}):
 for b in reg:
  z=[r for r in pairs if r['alpha']==a and r['baseline']==b];valid=[r for r in z if r['paired']]
  for metric in ['reward','hv']:
   d=[r['reward_difference' if metric=='reward' else 'hv_difference'] for r in valid];summary.append({'alpha':a,'baseline':b,'metric':metric,'planned':len(z),'paired':len(valid),'excluded':len(z)-len(valid),'topicc_wins':sum(x>1e-12 for x in d),'ties':sum(abs(x)<=1e-12 for x in d),'topicc_losses':sum(x < -1e-12 for x in d),'median_difference':float(np.median(d)) if d else ''})
with (E/'summary.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(summary[0]));w.writeheader();w.writerows(summary)
with (E/'projected_hypervolume.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=['instance_id','alpha','seed','variant','regime','reward','q','ell','projected_hv','archive_points','feasible','job_id','hv']);w.writeheader()
 for (iid,a,seed,var),r in cache.items():w.writerow({**r,'projected_hv':r['hv']})
print('instances',len({r['instance_id'] for r in pairs}),'pairs',len(pairs));print(summary)
