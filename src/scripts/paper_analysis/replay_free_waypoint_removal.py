import csv,json,sys,pathlib,hashlib
from analysis_paths import (
    CAMPAIGN, SNAPSHOT as ROOT, artifact_directory, output_directory, read_result_bytes,
    use_archived_solver,
)

use_archived_solver()
from src.core.problem.environment import problem_from_dict
from src.core.routing.headings import align_headings
from src.entities.evaluation.Evaluator import Evaluator
from src.entities.problem.Config import Config
from src.entities.routing.Solution import Solution
from src.entities.routing.Visit import Visit

def section(data,name,next_name,tail=False):
 marker=b'\n  "'+name.encode()+b'": '; index=data.rfind(marker) if tail else data.find(marker); assert index>=0,name
 start=index+len(marker); stop=data.find(b',\n  "'+next_name.encode()+b'":',start); assert stop>start,next_name
 return json.loads(data[start:stop])
def replay(row):
 data=read_result_bytes(artifact_directory(row['artifact_dir'])/'result.json')
 problem=problem_from_dict(section(data,'problem','config')); config=section(data,'config','status'); front=section(data,'front','best_feasible_incumbent',True); best=section(data,'best_feasible_incumbent','tc_slices',True)
 if config['recurrence_bound'] in ('inf','infinity'): config['recurrence_bound']=float('inf')
 evaluator=Evaluator(problem,Config(**config)); candidates=[s for s in front+([best] if best else []) if s['feasible']]; target=float(row['reward']); assert max(s['reward'] for s in candidates)==target,row['job_id']
 seen=set(); preserved=unchanged=0
 for item in candidates:
  if item['reward']!=target: continue
  routes=tuple(tuple(Visit(v['id'],v['kind'],tuple(v['position']),tuple(v['velocity']),v['task_id']) for v in route) for route in item['routes']); original=Solution(routes)
  if original.key in seen: continue
  seen.add(original.key); before=evaluator.evaluate(original).evaluation
  assert before.valid and before.comm_violation<=1e-13 and before.reward==target,row['job_id']
  stripped=tuple(tuple(v for v in route if v.kind!='FREE') for route in routes)
  if routes==stripped: unchanged+=1; preserved+=1
  else:
   after=evaluator.evaluate(align_headings(Solution(stripped),problem)).evaluation
   preserved+=int(after.valid and after.comm_violation<=1e-13 and after.reward==target)
 return [row['instance_id'],row['alpha'],row['regime'],row['job_id'],target,len(seen),unchanged,preserved]

jobs=json.load(open(ROOT/'validated_jobs.json')); manifest={j['job_id']:j for j in json.load(open(ROOT/'manifest.json'))['jobs']}; oldpath=CAMPAIGN/'results/analysis/paper-20261208-114839/tables/free-waypoints/runs.csv'
old=list(csv.DictReader(open(oldpath))); cached={r['job']:r for r in old}; todo=[x for x in jobs if manifest[x['job_id']].get('variant')=='TOPICC-full' and x['job_id'] not in cached]
print('cached',len(cached),'todo',len(todo),flush=True)
out=output_directory('tables/free-waypoints')
new=[]
for n,x in enumerate(todo):
 j=manifest[x['job_id']]; p=artifact_directory(x['artifact_dir']); b=read_result_bytes(p/'result.json')
 try:
  front=section(b,'front','best_feasible_incumbent',True); best=section(b,'best_feasible_incumbent','tc_slices',True)
  candidates=[s for s in front+([best] if best else []) if s.get('feasible')]
  if not candidates: continue
  row={'instance_id':j['instance_id'],'alpha':j['alpha'],'regime':j['regime'],'job_id':j['job_id'],'artifact_dir':str(p),'reward':max(float(s['reward']) for s in candidates)}
  vals=replay(row); new.append(vals)
 except Exception as e:
  with (out/'failures.csv').open('a') as f: f.write(f"{x['job_id']},{type(e).__name__},{str(e).replace(',', ';')}\n")
  continue
 if n%25==0:
  with (out/'new_runs.tmp').open('w',newline='') as f:
   w=csv.writer(f);w.writerow(['instance','alpha','regime','job','reward','tied_unique','initially_free_of_waypoints','survived']);w.writerows(new)
  print('replayed',n+1,'of',len(todo),'success',len(new),flush=True)
with (out/'new_runs.tmp').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['instance','alpha','regime','job','reward','tied_unique','initially_free_of_waypoints','survived']);w.writerows(new)
with (out/'runs.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['instance','alpha','regime','job','reward','tied_unique','initially_free_of_waypoints','survived']);
 for r in old: w.writerow([r['instance'],r['alpha'],r['regime'],r['job'],r['reward'],r['tied_unique'],r['initially_free_of_waypoints'],r['survived']])
 w.writerows(new)
print('DONE cached',len(old),'new',len(new),'failures',len(todo)-len(new),flush=True)
