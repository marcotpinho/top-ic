"""Extend archived C1--C3 relay-policy replay using unchanged saved contact intervals."""
import csv
import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from analysis_paths import PROJECT as ROOT, SNAPSHOT, artifact_directory, output_directory

HERE=output_directory('relay')
sys.path.insert(0,str(ROOT))
from src.core.evaluation.relay_replay import replay_entry_rows


def main():
    source=ROOT/'results/analysis/paper-current/tables/E4/replay_entries.csv'
    old=defaultdict(list)
    with source.open() as f:
        reader=csv.DictReader(f)
        fields=reader.fieldnames
        for r in reader: old[r['job_id']].append(r)
    jobs={j['job_id']:j for j in json.loads((SNAPSHOT/'manifest.json').read_bytes())['jobs']}
    validated=json.loads((SNAPSHOT/'validated_jobs.json').read_bytes())
    targets=[j for j in validated if j['variant']=='TOPICC-full' and j['regime'] in {'C1','C2','C3'} and int(j['instance_id'].split('.')[1])>=3]
    with (HERE/'replay_entries.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=fields)
        writer.writeheader()
        for j in targets:
            r=jobs[j['job_id']]
            rows=old.get(j['job_id'])
            if rows is None:
                d=artifact_directory(j['artifact_dir'])
                plain=d/'result.json'
                raw=plain.read_bytes() if plain.exists() else gzip.decompress((d/'result.json.gz').read_bytes())
                left=b'\n  "front": '; start=raw.index(left)+len(left)
                end=raw.index(b',\n  "best_feasible_incumbent":',start)
                data={'front':json.loads(raw[start:end]),'config':{'recurrence_bound':r['config']['tc']}}
                del raw
                rows=replay_entry_rows(r,data)
            assert all(x['instance_id']==r['instance_id'] and float(x['alpha'])==r['alpha'] and x['regime']==r['regime'] for x in rows)
            writer.writerows(rows)
    groups=defaultdict(Counter); required=set(); used=set(); ids={r['instance_id'] for r in targets}
    with (HERE/'replay_entries.csv').open() as f:
        for r in csv.DictReader(f):
            g=groups[float(r['alpha'])]
            if r['full_feasible']!='True':
                g['full_failed']+=1
                continue
            used.add(r['job_id']); g['entries']+=1
            if r['direct_fails']=='True':g['direct']+=1
            if r['simultaneous_fails']=='True':
                assert r['direct_fails']=='True'
                g['temporal']+=1; required.add(r['instance_id'])
    (HERE/'summary.json').write_text(json.dumps(dict(cells=groups,instances=len(ids),jobs=len(targets),jobs_with_entries=len(used),temporal_instances=len(required),reused_jobs=sum(j['job_id'] in old for j in targets),prior_sha256=hashlib.sha256(source.read_bytes()).hexdigest()),indent=2)+'\n')
if __name__=='__main__': main()
