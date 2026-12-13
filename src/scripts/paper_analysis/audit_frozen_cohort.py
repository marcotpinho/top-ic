"""Verify frozen job identities, source map hashes, and the recorded validation outcome."""
import hashlib
import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

from analysis_paths import SNAPSHOT, artifact_directory, instance_file, output_directory

out=output_directory()
js={j['job_id']:j for j in json.loads((SNAPSHOT/'manifest.json').read_bytes())['jobs']}
ledger=json.loads((SNAPSHOT/'ledger.json').read_bytes())['jobs']
included=json.loads((SNAPSHOT/'validated_jobs.json').read_bytes())
ids={x['job_id'] for x in included}
assert ids=={k for k,v in ledger.items() if v['status']=='completed'} and len(ids)==len(included)
@lru_cache(maxsize=None)
def digest(file):
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()
counts=Counter(); n=Counter()
for row in included:
    k=row['job_id']; job=js[k]; path=artifact_directory(row['artifact_dir'])
    valid=json.loads((path/'validation.json').read_bytes())
    info=json.loads((path/'job-info.json').read_bytes())
    assert (valid['status'],valid['exit_code'],info['job_id'])==('passed',0,k)
    assert (path/'result.json').exists() or (path/'result.json.gz').exists()
    assert job['seed']==42 and job['time_limit_seconds']==600 and digest(instance_file(job['instance']))==job['instance_sha256']
    counts[job['variant'],job['revision']]+=1;n[job['instance_id']]+=1
d={'counts_and_revisions':[[*k,v] for k,v in sorted(counts.items())], 'frozen_ledger_sha256':digest(SNAPSHOT/'ledger.json'),'manifest_sha256':digest(SNAPSHOT/'manifest.json'),'job_states':dict(Counter(r['status'] for r in ledger.values())),'partial_instances':{i:x for i,x in n.items() if x<29}}
(out/'verified-cohort.json').write_text(json.dumps(d,indent=2)+'\n')
print(d)
