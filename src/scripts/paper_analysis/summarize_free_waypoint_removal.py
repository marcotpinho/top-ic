import csv,pathlib,collections,json
from analysis_paths import output_directory

out=output_directory('tables/free-waypoints'); rows=list(csv.DictReader(open(out/'runs.csv')))
assert len(rows)==5026, f'expected all 5,026 TOPICC-full jobs, got {len(rows)}'
assert len({r['job'] for r in rows})==len(rows), 'duplicate job IDs'
by=collections.defaultdict(list); byinst=collections.defaultdict(list)
for r in rows:
 a=float(r['alpha']);g=r['regime'];r['alpha']=a;r['survived']=int(r['survived']);r['tied_unique']=int(r['tied_unique']);r['initially_free_of_waypoints']=int(r['initially_free_of_waypoints']);by[(a,g)].append(r);byinst[(a,g,r['instance'])].append(r)
summary=[]
for (a,g),xs in sorted(by.items()):
 lost=sum(x['survived']==0 for x in xs)
 summary.append({'alpha':a,'regime':g,'planned_instances':252,'job_replays':len(xs),'instances':len(set(x['instance'] for x in xs)),'missing_instance_replays':252-len(set(x['instance'] for x in xs)),'replays_with_all_tied_routes_lost':lost,'job_loss_rate':lost/len(xs),'replays_with_any_tied_route_surviving':sum(x['survived']>0 for x in xs),'distinct_tied_routes':sum(x['tied_unique'] for x in xs),'already_free_routes':sum(x['initially_free_of_waypoints'] for x in xs),'surviving_tied_routes':sum(x['survived'] for x in xs)})
with (out/'summary.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(summary[0]));w.writeheader();w.writerows(summary)
inst=[]
for (a,g,iid),xs in sorted(byinst.items()):
 inst.append({'alpha':a,'regime':g,'instance_id':iid,'validated_seeds':len(xs),'all_replays_lost':all(x['survived']==0 for x in xs),'at_least_one_replay_lost':any(x['survived']==0 for x in xs),'at_least_one_replay_survived':any(x['survived']>0 for x in xs),'jobs_lost':sum(x['survived']==0 for x in xs),'jobs_surviving':sum(x['survived']>0 for x in xs)})
with (out/'instance_summary.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(inst[0]));w.writeheader();w.writerows(inst)
print('all rows',len(rows),'instances',len(set(r['instance'] for r in rows)))
for x in summary: print(x['alpha'],x['regime'],x['job_replays'],x['instances'],x['replays_with_all_tied_routes_lost'],round(x['job_loss_rate'],3))
