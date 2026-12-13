import csv,json,gzip,math,statistics,os
from pathlib import Path
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor,as_completed
from multiprocessing import get_context
from analysis_paths import SNAPSHOT, artifact_directory, instance_file, output_directory

OUT=output_directory('extended')
manifest=json.load(open(SNAPSHOT/'manifest.json'))['jobs']; byid={j['job_id']:j for j in manifest if j.get('experiment')=='E1' and j.get('variant')=='TOPICC-full'}
vjobs={v['job_id']:v for v in json.load(open(SNAPSHOT/'validated_jobs.json')) if v['variant']=='TOPICC-full'}
instances=sorted({j['instance_id'] for j in byid.values()}); alphas=[.05,.1,.25,.5]; regs=['C0','C1','C2','C3','Off']; old=list(csv.DictReader(open(SNAPSHOT/'extended/team_hull_legacy_matched.csv'))); oldinst={r['instance'] for r in old}; xs=[i/10 for i in range(5,51)]
# report scan: produce fixed-rank curves and selected indices for hull recomputation.
points={}; selected=[]; deadline_rows=[]
for no,(jid,v) in enumerate(vjobs.items(),1):
 j=byid.get(jid)
 if not j:continue
 a=float(j['alpha']);reg=j['regime'];inst=j['instance_id'];d=artifact_directory(v['artifact_dir']); iv=json.load(open(d/'independent-validation.json')); tref=float(j['config']['tref']); mapd=json.load(open(instance_file(j['instance']))); total=sum(float(t['reward']) for t in mapd['tasks'])
 pts=[]
 for idx,r in enumerate(iv['reports']):
  if r.get('motion_valid') is not True or r.get('budget_valid') is not True:continue
  mt=statistics.mean(map(float,r['completion_times']));q=float(r['reward'])/total;t=mt/tref;pts.append((t,q,float(r['reward']),idx))
 points[(inst,a,reg)]=pts
 cand=[p for p in pts if p[0]<=1.5+1e-9]
 best=min(pts,key=lambda p:(-p[2],p[0],p[3]),default=None)
 z=min(cand,key=lambda p:(-p[2],p[0],p[3]),default=None)
 deadline_rows.append(dict(
  job_id=jid,instance=inst,alpha=a,regime=reg,tref=tref,total_reward=total,
  deadline_reward=z[2] if z else None,deadline_q=z[1] if z else None,
  deadline_mean_tref=z[0] if z else None,deadline_supported=int(z is not None),
  best_reward=best[2] if best else None,best_q=best[1] if best else None,
  best_ct_tref=best[0] if best else None,
  peak_staleness=iv['reports'][best[3]]['peak_staleness'] if best else None,
  artifact_dir=str(d),n_reports=len(pts),
 ))
 if z and inst not in oldinst:
  rp=d/'result.json.gz';rp=rp if rp.exists() else d/'result.json'
  selected.append(dict(job_id=jid,instance=inst,alpha=a,regime=reg,report_index=z[3],reward=z[2],mean_completion_tref=z[0],result_path=str(rp),instance_path=str(instance_file(j['instance']))))
 if no%500==0: print('scanned validations',no,flush=True)
with (OUT/'deadline_reward_by_job.csv').open('w',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(deadline_rows[0]));w.writeheader();w.writerows(deadline_rows)
# Curves: arm N is count of validated executed jobs; fixed rank 126. Attainment blank until 126 feasible reports support a deadline.
curve=[]
for a in alphas:
 for reg in regs:
  arm=[i for i in instances if (i,a,reg) in points];N=len(arm);k=126
  for x in xs:
   vals=[]
   for i in arm:
    q=[p[1] for p in points[(i,a,reg)] if p[0]<=x+1e-9]
    if q:vals.append(max(q))
   vals.sort(reverse=True);curve.append(dict(alpha=a,regime=reg,deadline_tref=x,N=N,supported=len(vals),rank_desc=k,attainment_q=vals[k-1] if len(vals)>=k else ''))
with (OUT/'deadline_reward_curves.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(curve[0]));w.writeheader();w.writerows(curve)
# hull helper and selective front entry extraction

def get_front(path,index):
 op=gzip.open if str(path).endswith('.gz') else open
 class Reader:
  def __init__(self,f):self.f=f;self.b=b'';self.i=0
  def get(self):
   if self.i>=len(self.b):self.b=self.f.read(65536);self.i=0
   if not self.b:return b''
   c=self.b[self.i:self.i+1];self.i+=1;return c
  def find(self,n):
   tail=b''
   while 1:
    if self.i>=len(self.b):self.b=self.f.read(65536);self.i=0
    if not self.b:raise ValueError('front absent')
    z=tail+self.b[self.i:];k=z.find(n)
    if k>=0:self.i+=k+len(n)-len(tail);return
    tail=z[-len(n)+1:];self.i=len(self.b)
  def value(self,save):
   while 1:
    c=self.get()
    if c not in (b' ',b'\t',b'\n',b'\r',b','):break
   out=bytearray(c) if save else None
   if c in (b'{',b'['):
    depth=1;quote=False;esc=False
    while depth:
     c=self.get()
     if not c:raise EOFError('truncated front')
     if save:out.extend(c)
     if quote:
      if esc:esc=False
      elif c==b'\\':esc=True
      elif c==b'"':quote=False
     elif c==b'"':quote=True
     elif c in (b'{',b'['):depth+=1
     elif c in (b'}',b']'):depth-=1
   else:
    while 1:
     c=self.get()
     if not c or c in (b',',b']'):break
     if save:out.extend(c)
   return json.loads(out) if save else None
 with op(path,'rb') as f:
  r=Reader(f);r.find(b'\n  "front"')
  while r.get() not in (b'[',b''):pass
  for i in range(index+1):
   z=r.value(i==index)
   if i==index:return z

def hullarea(points):
 pts=sorted(set(tuple(map(float,p)) for p in points))
 if len(pts)<3:return 0.
 def cross(o,a,b):return (a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0])
 lo=[]
 for p in pts:
  while len(lo)>=2 and cross(lo[-2],lo[-1],p)<=0:lo.pop()
  lo.append(p)
 hi=[]
 for p in reversed(pts):
  while len(hi)>=2 and cross(hi[-2],hi[-1],p)<=0:hi.pop()
  hi.append(p)
 h=lo[:-1]+hi[:-1]
 return abs(sum(h[i][0]*h[(i+1)%len(h)][1]-h[(i+1)%len(h)][0]*h[i][1] for i in range(len(h)))/2)

def one_route(x):
 fr=get_front(x['result_path'],x['report_index']); inst=json.load(open(x['instance_path'])); tasks={t['id']:t for t in inst['tasks']}; positive={tid:t for tid,t in tasks.items() if float(t['reward'])>0}; denominator=hullarea(t['position'] for t in positive.values()); visited={v['task_id'] for route in fr['routes'] for v in route if v.get('kind')=='TASK' and v.get('task_id') in positive}; reward=sum(float(positive[t]['reward']) for t in visited)
 if not math.isclose(reward,float(x['reward']),abs_tol=1e-7):raise ValueError((x['job_id'],reward,x['reward']))
 numerator=hullarea(positive[t]['position'] for t in visited)
 return dict(job_id=x['job_id'],instance=x['instance'],alpha=x['alpha'],regime=x['regime'],report_index=x['report_index'],reward=x['reward'],mean_completion_tref=x['mean_completion_tref'],visited_sites=len(visited),positive_sites=len(positive),hull_fraction=numerator/denominator if denominator else 0)
# checkpoint all new selections as they finish; exactly 131-instance old table is validated against this run's reports/job IDs.
newh=[]; pth=OUT/'team_hull_new_checkpoint.csv'
with ProcessPoolExecutor(max_workers=8,mp_context=get_context('fork')) as pool:
 futs=[pool.submit(one_route,x) for x in selected]
 for i,fut in enumerate(as_completed(futs),1):
  newh.append(fut.result())
  if i%100==0:
   with pth.open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(newh[0]));w.writeheader();w.writerows(newh)
   print('computed new hull routes',i,'/',len(selected),flush=True)
if newh:
 with pth.open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(newh[0]));w.writeheader();w.writerows(newh)
# Match archived 131 subset exactly to deterministic job IDs and use saved task-spread metric.
oldh=[]
for r in old:
 j=next(z for z in byid.values() if z['instance_id']==r['instance'] and z['regime']==r['regime'] and float(z['alpha'])==float(r['radius']))
 if j['job_id'] not in vjobs:continue
 pts=points.get((r['instance'],float(r['radius']),r['regime']),[])
 eligible=[p for p in pts if p[0]<=1.5+1e-9]
 if not eligible:continue
 mx=max(p[2] for p in eligible); ix=min((p for p in eligible if p[2]==mx),key=lambda p:(p[0],p[3]))[3]
 assert j['job_id']==r['job_id'] and ix==int(r['report_index']) and abs(mx-float(r['reward']))<1e-9,(r['instance'],r['radius'],r['regime'],ix,r['report_index'])
 oldh.append(dict(job_id=j['job_id'],instance=r['instance'],alpha=r['radius'],regime=r['regime'],report_index=ix,reward=mx,mean_completion_tref='',visited_sites=r['visited_count'],positive_sites='',hull_fraction=r['site_spread']))
allh=oldh+newh
with (OUT/'team_hull_selected_routes.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(allh[0]));w.writeheader();w.writerows(allh)
means=[]
for a in alphas:
 for reg in regs:
  h=[r for r in allh if float(r['alpha'])==a and r['regime']==reg];means.append(dict(alpha=a,regime=reg,n=len(h),mean_hull_fraction=statistics.mean(float(r['hull_fraction']) for r in h)))
with (OUT/'team_hull_summary.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(means[0]));w.writeheader();w.writerows(means)
# The paper renderer reads these analysis tables.
print('old matches',len(oldh),'new hull rows',len(newh),'total hull',len(allh));print('hull means',means)
