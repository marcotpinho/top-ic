"""Verify the figure search configurations and replay each representative saved trajectory."""
import argparse
import os
from pathlib import Path
from itertools import combinations
import hashlib
import json
import math
import sys

from script_paths import PROJECT_ROOT as ROOT, TOPICC_ROOT

sys.path.insert(0, str(ROOT))

from src.core.evaluation.physical_audit import audit
from src.core.evaluation.rssi import rssi
from src.core.visualization.visualization import select_max_reward_route

SETTINGS = [
    ('fig1-ten-rewards-origin', 'maps/probes/ten_rewards_origin/instance.json', 90, ['C2', 'C3']),
    ('fig2-agriculture', 'maps/scenarios/05_agriculture.json', 465, ['C0', 'C1', 'C2', 'C3', 'Off']),
]
CAP_RATIOS = {'C0':0., 'C1':.1, 'C2':.25, 'C3':.5, 'Off':math.inf}


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check(runs, day_folder, source_name, budget, regimes):
    source = ROOT / source_name
    raw = json.loads(source.read_bytes())
    points = [raw['start'],raw['end']] + [t['position'] for t in raw['tasks']]
    diameter = max(math.dist(a,b) for a,b in combinations(points,2))
    reference_time = budget/3
    rows = []
    for regime in regimes:
        path = runs / day_folder / (regime + '-600s') / 'result.json'
        obj = json.loads(path.read_bytes())
        problem, cfg = obj['problem'], obj['config']
        actual_cap = float(cfg['recurrence_bound'])
        assert obj['status'] in ('ok','completed') and cfg['seed']==42
        assert cfg['max_seconds']==600 and cfg['max_iterations']==cfg['max_evaluations']==10**9
        assert cfg['relay_policy']=='full' and cfg['objective_mode']=='reward_time'
        assert math.isclose(cfg['comm_range'], .25*diameter)
        assert math.isclose(actual_cap, CAP_RATIOS[regime]*reference_time)
        assert problem['budget_unit']=='distance' and all(a['distance_budget']==budget for a in problem['agents'])
        assert problem['start']==raw['start'] and problem['end']==raw['end']
        assert [(a['id'],a['position'],a['reward']) for a in problem['tasks']]==[(a['id'],a['position'],a['reward']) for a in raw['tasks']]
        info = json.loads((path.parent/'run-info.json').read_bytes())
        assert info['exit_status']==0 and info['instance']['sha256']==digest(TOPICC_ROOT/info['instance']['path'])
        elapsed_search = obj['statistics']['stopping_limits']['elapsed_seconds']
        assert elapsed_search >= 599., (path, elapsed_search)
        assert all((path.parent/f).is_file() for f in ('README.md','run.log','reproduce.sh','result_neighborhoods.json','paths.png','paths-animation.mp4'))
        s = select_max_reward_route(obj)
        gamma = rssi(cfg['comm_range'],cfg['rssi_tx_power'],cfg['rssi_path_loss_exponent'],cfg['rssi_min_distance'])
        def replay(policy):
            return audit(s,problem,gamma,actual_cap,cfg['rssi_tx_power'],cfg['rssi_path_loss_exponent'],cfg['rssi_min_distance'],relay_policy=policy)
        a = replay('full')
        assert a['motion_valid'] and a['budget_valid'] and a['reward']==s['reward']
        assert a['peak_staleness']<=actual_cap+1e-7
        assert abs(a['peak_staleness']-s['peak_staleness'])<1e-5
        gaps = []
        if len(raw['agents'])==2:
            for l,h,links in a['contact_intervals']:
                if not links and h>l:
                    if gaps and abs(gaps[-1][1]-l)<1e-9:
                        gaps[-1][1]=h
                    else:
                        gaps.append([l,h])
        rows.append(dict(map=raw['name'],regime=regime,job=os.path.relpath(path.parent, ROOT),
                         front_index=next(i for i,z in enumerate(obj['front']) if z is s),
                         input_sha256=digest(source),result_sha256=digest(path),
                         search_config=dict(seed=cfg['seed'],seconds=cfg['max_seconds'],
                                            radius=cfg['comm_range'],tref=reference_time,cap=actual_cap if math.isfinite(actual_cap) else 'inf'),
                         budget_per_agent=budget,search_elapsed_seconds=elapsed_search,reward=a['reward'],lengths=a['route_lengths'],
                         completion_times=a['completion_times'],peak_age=a['peak_staleness'],
                         direct_only_peak_age=replay('direct')['peak_staleness'] if day_folder=='fig2-agriculture' and regime=='C2' else None,
                         pair_disconnects=gaps if len(raw['agents'])==2 else None))
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=Path, default=ROOT/'results/2026-12-12')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rows = [row for settings in SETTINGS for row in check(args.runs, *settings)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        stream.write(json.dumps(rows, indent=2, allow_nan=False)+'\n')
    for row in rows:
        print(row['map'],row['regime'],row['reward'],round(row['peak_age'],3))
