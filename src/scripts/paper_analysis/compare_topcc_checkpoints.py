"""Audit the two time-dependent statements in E3 directly against saved histories."""
import csv
import gzip
import json
from pathlib import Path
import sys

from analysis_paths import SNAPSHOT, artifact_directory, output_directory
from saved_result_sections import read_raw

HERE=output_directory('e3-checkpoints')
jobs={j['job_id']:j for j in json.loads((SNAPSHOT/'manifest.json').read_bytes())['jobs']}
short={}; long=[]
for r in json.loads((SNAPSHOT/'validated_jobs.json').read_bytes()):
    j=jobs[r['job_id']]; arm=j['variant']; a=j['alpha']; i=j['instance_id']
    if (j['regime']!='C0' and arm!='TOPCC-matched') or a not in (.1,.5) or (a==.5 and arm=='TOPCC-matched'):continue
    path=artifact_directory(r['artifact_dir'])
    if arm=='TOPICC-full':
        history=read_raw(path,[('best_feasible_history',4,b']')])['best_feasible_history']
    else:
        result=read_raw(path)
        choices=[x for x in result['solutions'] if x.get('budget_valid') and x.get('constant_connected')]
        if not choices and not result.get('best_connected'):continue
        history=result['anytime_history']
    if not history:continue
    if a==.1:short.setdefault(i,{})[arm]=max((h['reward'] for h in history if h.get('reward') is not None and h['elapsed_seconds']<=60),default=0.0)
    else:
        at=max((h['reward'] for h in history if h['elapsed_seconds']<=300),default=None)
        if at is not None:long.append((i,at,max(h['reward'] for h in history)))
pairs=[(i,p['TOPICC-full'],p['TOPCC-matched']) for i,p in short.items() if len(p)==2]
for name,rs in [('short',pairs),('long',long)]:
    with (HERE/(name+'.csv')).open('w') as f:
        w=csv.writer(f);w.writerow(['instance','icc_60','matched_60'] if name=='short' else ['instance','icc_300','icc_final']);w.writerows(rs)
d=dict(short_pairs=len(pairs),icc_leads_at_60=sum(x>y for i,x,y in pairs),long_pairs=len(long),improved_after_300=sum(y>x for i,x,y in long))
print(d)
(HERE/'summary.json').write_text(json.dumps(d,indent=2)+'\n')
