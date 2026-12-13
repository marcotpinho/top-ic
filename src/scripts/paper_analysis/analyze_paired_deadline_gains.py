#!/usr/bin/env python3
"""Recompute paired deadline gains and fixed-Off trajectory retention from the frozen validation cohort."""
import csv, json, statistics
from pathlib import Path
from analysis_paths import SNAPSHOT, artifact_directory, output_directory

OUT=output_directory('extended')
MANIFEST=json.load(open(SNAPSHOT/'manifest.json'))['jobs']
VJOBS={x['job_id']:x for x in json.load(open(SNAPSHOT/'validated_jobs.json')) if x['variant']=='TOPICC-full'}
BY={(j['instance_id'],float(j['alpha']),j['regime']):j for j in MANIFEST if j.get('experiment')=='E1' and j.get('variant')=='TOPICC-full' and j.get('alpha') is not None}
# Paired normalized deadline gains are derived from the validated per-job table.
rows=list(csv.DictReader(open(OUT/'deadline_reward_by_job.csv')))
lookup={(r['instance'],float(r['alpha']),r['regime']):r for r in rows}
pairs=[]; summaries=[]
for alpha in (.05,.1,.25,.5):
 gains=[]
 for instance in sorted({r['instance'] for r in rows}):
  c0=lookup.get((instance,alpha,'C0'));c3=lookup.get((instance,alpha,'C3'))
  if not c0 or not c3 or c0['deadline_supported']!='1' or c3['deadline_supported']!='1':continue
  diff=(float(c3['deadline_q'])-float(c0['deadline_q']))*100;gains.append(diff)
  pairs.append(dict(alpha=alpha,instance=instance,c0_job_id=c0['job_id'],c3_job_id=c3['job_id'],c0_q=c0['deadline_q'],c3_q=c3['deadline_q'],gain_pp=diff))
 summaries.append(dict(alpha=alpha,n=len(gains),mean_gain_pp=statistics.mean(gains),median_gain_pp=statistics.median(gains),wins=sum(x>1e-12 for x in gains),ties=sum(abs(x)<=1e-12 for x in gains),losses=sum(x< -1e-12 for x in gains)))
def write(name,rs):
 with (OUT/name).open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rs[0]));w.writeheader();w.writerows(rs)
write('paired_c3_c0_deadline.csv',pairs);write('paired_c3_c0_summary.csv',summaries)
# Re-evaluate each highest-reward Off report at 1.5 Tref, preserving all ties.
ret=[]
for instance in sorted({r['instance'] for r in rows}):
 j=BY.get((instance,.25,'Off')); c3=BY.get((instance,.25,'C3'))
 if not j or not c3 or j['job_id'] not in VJOBS or c3['job_id'] not in VJOBS:continue
 iv=json.load(open(artifact_directory(VJOBS[j['job_id']]['artifact_dir'])/'independent-validation.json'));tref=float(j['config']['tref']);limit=float(c3['config']['tc']);candidate=[]
 for i,r in enumerate(iv['reports']):
  if r.get('motion_valid') is not True or r.get('budget_valid') is not True:continue
  mt=statistics.mean(map(float,r['completion_times']))
  if mt<=1.5*tref+1e-9:candidate.append((float(r['reward']),i,r,mt))
 if not candidate:continue
 best=max(x[0] for x in candidate)
 for reward,i,r,mt in candidate:
  if reward!=best:continue
  ret.append(dict(instance=instance,off_job_id=j['job_id'],report_index=i,reward=reward,mean_completion_tref=mt/tref,c3_tc=limit,c0_connected=bool(r.get('continuous_network_connected')),c3_age_feasible=float(r.get('peak_staleness',float('inf')))<=limit+1e-9,peak_staleness=r.get('peak_staleness')))
write('off_highest_trajectory_retention_025.csv',ret)
print('paired means pp:',[(r['alpha'],r['n'],r['mean_gain_pp']) for r in summaries])
print('retention cells:',len(ret))
