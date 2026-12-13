"""Select the best saved route under each tighter target, with archived physical replay."""
import csv
import gzip
import json
import math
import statistics
import sys
from collections import defaultdict
from dataclasses import asdict
from itertools import combinations
from pathlib import Path

from analysis_paths import PROJECT as ROOT, SNAPSHOT, artifact_directory, output_directory, use_archived_solver

use_archived_solver()
HERE=output_directory('planning')
from src.core.evaluation.physical_audit import audit
from src.core.problem.environment import problem_from_dict
from src.entities.evaluation.Evaluator import Evaluator
from src.entities.problem.Config import Config
from src.entities.routing.Solution import Solution
from src.entities.routing.Visit import Visit

REGIMES=['C0','C1','C2','C3','Off']
TOL=1e-9

def section(b,key,following,indent):
    spaces=b' '*indent
    marker=b'\n'+spaces+json.dumps(key).encode()+b': '
    start=b.index(marker)+len(marker)
    end=b.index(b',\n'+spaces+json.dumps(following).encode()+b':',start)
    return json.loads(b[start:end])

def qualify(report,target,bound):
    return report['continuous_network_connected'] if target=='C0' else report['peak_staleness']<=bound+TOL

def compute(j, path, bounds, deadline):
    valid=json.loads((path/'independent-validation.json').read_bytes())
    assert len(valid['reports'])==valid['validated_count']
    scores={t:(-1,None) for t in bounds}
    for r in valid['reports']:
        if r['motion_valid'] and r['budget_valid'] and statistics.mean(r['completion_times'])<=deadline+TOL:
            for t,b in bounds.items():
                if qualify(r,t,b) and r['reward']>scores[t][0]:
                    scores[t]=(r['reward'],f"front:{r['index']}")
    rp=path/'result.json'
    raw=rp.read_bytes() if rp.exists() else gzip.decompress((path/'result.json.gz').read_bytes())
    pdata=section(raw,'problem','config',2); cfg=section(raw,'config','status',2)
    snaps=section(raw,'incumbent_route_snapshots','evaluation_history',4)
    del raw
    problem=problem_from_dict(pdata); cfg['recurrence_bound']=max(bounds.values()); config=Config(**cfg); evaluator=Evaluator(problem,config)
    for s in sorted(snaps,key=lambda s:(-s['reward'],s['mean_completion_time'])):
        if s['mean_completion_time']>deadline+TOL: continue
        improves={t:b for t,b in bounds.items() if s['reward']>scores[t][0]}
        if not improves: break
        routes=tuple(tuple(Visit(v['id'],v['kind'],tuple(v['position']),tuple(v['velocity']),v['task_id']) for v in route) for route in s['routes'])
        solution=Solution(routes)
        ev=evaluator.evaluate(solution).evaluation
        if ev.valid and ev.motion_budget_valid:
            assert math.isclose(ev.reward,s['reward'],abs_tol=1e-8) and abs(statistics.mean(ev.completion_times)-s['mean_completion_time'])<1e-8
            if ev.peak_staleness>max(improves.values())+1e-6: continue
            trajectories=ev.trajectories
        else:
            # An unresolved link from the fast screen requires independent polynomial auditing.
            timing=evaluator.schedule_solution(solution)
            trajectories,_=evaluator.build_trajectories(solution,timing)
        a=audit({'routes':s['routes'],'trajectories':[asdict(tr) for tr in trajectories]},pdata,config.communication_rssi_threshold,config.recurrence_bound,config.rssi_tx_power,config.rssi_path_loss_exponent,config.rssi_min_distance,relay_policy=config.relay_policy)
        assert abs(statistics.mean(a['completion_times'])-s['mean_completion_time'])<1e-8
        if not ev.valid or not ev.motion_budget_valid:
            with (HERE/'independent_fallbacks.jsonl').open('a') as log:
                log.write(json.dumps(dict(job_id=j['job_id'],snapshot=s['snapshot_id'],reason=ev.reason,motion_valid=a['motion_valid'],budget_valid=a['budget_valid'],peak=a['peak_staleness']))+'\n')
        assert a['reward']==s['reward']
        if a['motion_valid'] and a['budget_valid'] and statistics.mean(a['completion_times'])<=deadline+TOL:
            for t,b in improves.items():
                if qualify(a,t,b): scores[t]=(s['reward'],s['snapshot_id'])
    return scores,sum(x['reward'] for x in pdata['tasks'])

def summarise(jobs, checkpoint):
    best={(r['instance'],r['alpha'],r['source']):r for r in checkpoint.values()}
    pairs=[]; summary=[]
    for target,source in combinations(REGIMES,2):
        by=defaultdict(list)
        for (i,a,s),base in best.items():
            if s!=target or (i,a,source) not in best:continue
            native,src=base['scores'][target][0],best[i,a,source]['scores'][target][0]
            delta=100*(native-src)/base['total'] if native is not None and src is not None and min(native,src)>=0 else None
            if delta is not None: by[a].append(delta)
            pairs.append(dict(instance=i,alpha=a,target=target,source=source,native=native,filtered=src,delta_pp=delta))
        pooled=[x for v in by.values() for x in v]
        for key,v in list(sorted(by.items()))+[('all',pooled)]:
            summary.append(dict(alpha=key,target=target,source=source,n=len(v),mean_gain_pp=statistics.mean(v)))
    for file,values in [('pairs',pairs),('summary',summary)]:
        with (HERE/(file+'.csv')).open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(values[0]));w.writeheader();w.writerows(values)

def main():
    path=SNAPSHOT
    jobs={j['job_id']:j for j in json.loads((path/'manifest.json').read_bytes())['jobs']}
    eligible=[r for r in json.loads((path/'validated_jobs.json').read_bytes()) if r['variant']=='TOPICC-full']
    old=defaultdict(dict)
    for file in ['scores.jsonl','c0_scores.jsonl']:
        for l in (ROOT/'results/analysis/paper131-age-planning'/file).read_text().splitlines():
            for r in json.loads(l):
                x=old[r['job_id']]; x[r['target']]=(r['best_reward'],r['retained_route']);x['total']=float(r['total_reward'])
    checkpoint=HERE/'scores.jsonl'
    data={r['id']:r for r in (json.loads(l) for l in checkpoint.read_text().splitlines())} if checkpoint.exists() else {}
    with checkpoint.open('a') as f:
        for r in eligible:
            jid=r['job_id']
            if jid in data:continue
            j=jobs[jid]; s=j['regime']; tref=j['config']['tref']
            bounds=dict(zip(REGIMES[:min(REGIMES.index(s)+1,4)],[0,.10*tref,.25*tref,.50*tref]))
            if jid in old:
                prev=old[jid]
                assert all(t in prev for t in bounds)
                scores={t:prev[t] for t in bounds}; total=prev['total']
            else:
                scores,total=compute(j,artifact_directory(r['artifact_dir']),bounds,1.5*tref)
            row=dict(id=jid,instance=j['instance_id'],alpha=j['alpha'],source=s,scores=scores,total=total)
            f.write(json.dumps(row,separators=(',',':'))+'\n');f.flush();data[jid]=row
    assert len(data)==len(eligible)
    summarise(jobs,data)
if __name__=='__main__':main()
