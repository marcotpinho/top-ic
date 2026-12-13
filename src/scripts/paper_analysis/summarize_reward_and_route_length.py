import csv,json,collections
import numpy as np
from analysis_paths import SNAPSHOT as root, output_directory

ep=output_directory('E1')
manifest=json.load(open(root/'manifest.json'))['jobs'];jobs={j['job_id']:j for j in manifest};all_instances=sorted({x['instance_id'] for x in json.load(open(root/'validated_jobs.json'))})
rows=list(csv.DictReader(open(ep/'base_instance_results.csv')))
for r in rows:
 j=jobs[r['job_id']]; r['alpha']=j.get('alpha'); r['diameter']=j.get('config',{}).get('diameter') or j.get('diameter'); r['normalized_mean_route_length']=float(r['mean_route_length'])/float(r['diameter']) if r.get('mean_route_length') and r.get('diameter') else None
reg=['C0','C1','C2','C3','Off']; alphas=sorted({float(r['alpha']) for r in rows}); inst_groups=collections.defaultdict(list)
for r in rows:
 if r.get('q') not in ('',None) and r['regime'] in reg: inst_groups[(float(r['alpha']),r['regime'],r['instance_id'])].append(r)
summary=[]; heat=np.full((len(alphas),len(reg)),np.nan); length=np.full_like(heat,np.nan)
for ai,a in enumerate(alphas):
 for gi,g in enumerate(reg):
  pairs=[]
  planned=all_instances
  for iid in planned:
   x=inst_groups.get((a,g,iid),[])
   if x:
    qs=[float(r['q']) for r in x if r.get('q') not in ('',None)]
    ls=[float(r['normalized_mean_route_length']) for r in x if r.get('normalized_mean_route_length') not in ('',None)]
    if qs:pairs.append((iid,float(np.mean(qs)),float(np.mean(ls)) if ls else None,len(qs)))
  heat[ai,gi]=np.mean([x[1] for x in pairs]) if pairs else np.nan
  lens=[x[2] for x in pairs if x[2] is not None]; length[ai,gi]=np.mean(lens) if lens else np.nan
  summary.append({'alpha':a,'regime':g,'instances_planned':len(planned),'instances_with_feasible_q':len(pairs),'feasible_jobs':sum(x[3] for x in pairs),'instances_with_route_length':len(lens),'mean_instance_q':heat[ai,gi] if np.isfinite(heat[ai,gi]) else '', 'mean_instance_normalized_route_length':length[ai,gi] if np.isfinite(length[ai,gi]) else ''})
with (ep/'regime_summary.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(summary[0]));w.writeheader();w.writerows(summary)
with (ep/'instance_results_enriched.csv').open('w',newline='') as f:
 cols=list(rows[0])+['alpha','diameter','normalized_mean_route_length'];w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(rows)
print('alpha,regime,instances planned/observed,mean q,mean normalized length')
for r in summary:print(r['alpha'],r['regime'],r['instances_planned'],r['instances_with_feasible_q'],r['mean_instance_q'],r['mean_instance_normalized_route_length'])
