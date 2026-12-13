"""Replay the superior SISR itineraries against the paired archived Off configuration."""
import csv
import json
import math
import statistics
import subprocess
import sys
from pathlib import Path

from analysis_paths import CAMPAIGN, SNAPSHOT, artifact_directory, output_directory, use_archived_solver

from saved_result_sections import read_raw

use_archived_solver()
HERE = output_directory('sisr-losses')
from src.core.problem.environment import problem_from_dict
from src.core.routing.benchmark import decode_structural
from src.entities.evaluation.Evaluator import Evaluator
from src.entities.problem.Config import Config
from src.entities.routing.Solution import Solution
from src.entities.routing.Visit import Visit


def anytime_reward_rows(instance, off_history, sisr_directory, off_reward, sisr_reward, checkpoints):
    sisr_history = [
        json.loads(line) for line in (sisr_directory / 'events.jsonl').read_text().splitlines()
    ]
    info = json.loads((sisr_directory / 'run-info.json').read_bytes())
    total_reward = info['validation']['available_reward']
    assert total_reward > 0
    for method, history, final in (
        ('TOP-ICC Off', off_history, off_reward),
        ('SISR-TOP', sisr_history, sisr_reward),
    ):
        assert max(event['reward'] for event in history) == float(final)
        for time in checkpoints:
            best = max(
                (event['reward'] for event in history if event['elapsed_seconds'] <= time),
                default=None,
            )
            yield dict(instance=instance, method=method, seconds=time,
                       q=best / total_reward if best is not None else None)


def main():
    ledger = json.loads((SNAPSHOT/'ledger.json').read_bytes())['jobs']
    manifest = json.loads((SNAPSHOT/'manifest.json').read_bytes())
    pairs = {}
    for j in manifest['jobs']:
        status = ledger[j['job_id']]
        if status['status'] != 'completed':
            continue
        method = j['variant']
        if method != 'SISR-TOP' and not (method == 'TOPICC-full' and j['regime']=='Off' and float(j['alpha'])==0.5):
            continue
        directory = artifact_directory(status['artifact_dir'])
        val = json.loads((directory/'validation.json').read_bytes())
        assert val['status'] == 'passed' and val['exit_code']==0
        pairs.setdefault((j['instance_id'],j['seed']), {})[method]=(j,directory)

    outcomes = []
    anytime = []
    for (instance,seed), pair in sorted(pairs.items()):
        if len(pair)!=2:
            continue
        sj,sd = pair['SISR-TOP']
        oj,od = pair['TOPICC-full']
        assert oj['instance_sha256']==sj['instance_sha256']
        assert oj['revision']==subprocess.check_output(['git','-C',str(CAMPAIGN),'rev-parse','HEAD'],text=True).strip()
        sisr = read_raw(sd)
        ref = float(sisr['SolutionStats']['TotalScore'])
        actual = read_raw(od,[('problem',2,b'}'),('config',2,b'}'),('best_feasible_history',4,b']')])
        history=actual['best_feasible_history']
        reward=max(h['reward'] for h in history)
        anytime.extend(anytime_reward_rows(
            instance, history, sd, reward, ref, oj['expected_checkpoints']
        ))
        row=dict(instance=instance,seed=seed,off_job=oj['job_id'],sisr_job=sj['job_id'],off_reward=reward,sisr_reward=ref,
                 deficit_pct=100*(ref-reward)/ref if ref>0 else None, first_final_seconds=min(h['elapsed_seconds'] for h in history if h['reward']==reward),
                 replay_valid=None,replay_reward=None)
        if reward < ref:
            problem=problem_from_dict(actual['problem'])
            config=actual['config']
            config['recurrence_bound']=float(config['recurrence_bound'])
            assert math.isinf(config['recurrence_bound']) and problem.budget_unit=='distance'
            routes=[None]*problem.num_agents
            for r in sisr['Routes']:
                m=int(r['Vehicle']['Id'])
                assert routes[m] is None
                stops=[s['Location'] for s in r['Stops']]
                assert stops[0]==0 and stops[-1]==len(problem.tasks)+1
                vs=[Visit(f'{m}:start','START',problem.start,problem.initial_velocities[m])]
                for n,k in enumerate(stops[1:-1]):
                    assert 0<k<=len(problem.tasks)
                    task=problem.tasks[k-1]
                    vs.append(Visit(f'{m}:task:{n}','TASK',task.position,problem.initial_velocities[m],task.id))
                vs.append(Visit(f'{m}:end','END',problem.end,problem.initial_velocities[m]))
                assert abs(sum(math.dist(a.position,b.position) for a,b in zip(vs,vs[1:]))-r['Distance'])<1e-7
                routes[m]=tuple(vs)
            assert all(routes)
            decoded=decode_structural(Solution(tuple(routes)),problem)
            scored=Evaluator(problem,Config(**config)).evaluate(decoded).evaluation
            row['replay_valid']=scored.valid and scored.motion_budget_valid
            row['replay_reward']=scored.reward if scored.valid else None
        outcomes.append(row)

    with (HERE/'paired_results.csv').open('w') as out:
        w=csv.DictWriter(out,fieldnames=list(outcomes[0])); w.writeheader();w.writerows(outcomes)
    with (HERE/'anytime.csv').open('w', newline='') as out:
        writer = csv.DictWriter(out, fieldnames=['instance', 'method', 'seconds', 'q'])
        writer.writeheader()
        writer.writerows(anytime)
    losses=[r for r in outcomes if r['off_reward']<r['sisr_reward']]
    gaps=[r['deficit_pct'] for r in losses]
    summary=dict(paired=len(outcomes),won=sum(r['off_reward']>r['sisr_reward'] for r in outcomes),tied=sum(r['off_reward']==r['sisr_reward'] for r in outcomes),
                 lost=len(losses),reproduced=sum(r['replay_valid'] and r['replay_reward']==r['sisr_reward'] for r in losses),
                 loss_quartiles_pct=statistics.quantiles(gaps,n=4,method='inclusive'),max_loss_pct=max(gaps),
                 losses_improved_after_300=sum(r['first_final_seconds']>300 for r in losses),
                 losses_improved_after_540=sum(r['first_final_seconds']>540 for r in losses))
    (HERE/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(summary)

if __name__=='__main__':
    main()
