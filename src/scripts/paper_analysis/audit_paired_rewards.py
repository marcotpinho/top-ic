"""Cross-check paired final rewards using independent route validators."""
import collections
import json
from pathlib import Path

from analysis_paths import SNAPSHOT, artifact_directory, output_directory

out = output_directory()
jobs = {j['job_id']:j for j in json.loads((SNAPSHOT/'manifest.json').read_bytes())['jobs']}
rows = json.loads((SNAPSHOT/'validated_jobs.json').read_bytes())
rewards = collections.defaultdict(dict)
for r in rows:
    j = jobs[r['job_id']]
    path = artifact_directory(r['artifact_dir'])
    if r['variant']=='SISR-TOP':
        validation=json.loads((path/'run-info.json').read_bytes())['validation']
        assert validation['verified']
        rewards[j['instance_id'],0.5]['SISR']=validation['reward']
    elif r['variant']=='TOPICC-full' and j['regime'] in ('C0','Off'):
        validation=json.loads((path/'independent-validation.json').read_bytes())
        assert validation['validated_count']==len(validation['reports'])
        valid=[s['reward'] for s in validation['reports'] if s['motion_valid'] and s['budget_valid'] and (j['regime']=='Off' or s['continuous_network_connected'])]
        if valid:
            rewards[j['instance_id'],j['alpha']][j['regime']]=max(valid)
def compare(a,baseline):
    gaps=[row['Off']-row[baseline] for (_,alpha),row in rewards.items() if a==alpha and 'Off' in row and baseline in row]
    return [sum(g>0 for g in gaps),sum(g==0 for g in gaps),sum(g<0 for g in gaps)]
check={'off_vs_c0':{a:compare(a,'C0') for a in (0.05,0.1,0.25,0.5)},'off_vs_sisr':compare(0.5,'SISR')}
(out/'independent-reward-pairs.json').write_text(json.dumps(check,indent=2)+'\n')
print(check)
