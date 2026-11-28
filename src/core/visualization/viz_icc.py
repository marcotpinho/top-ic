"""Stage-4 comparisons and communication timelines from portable JSON."""
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt
from .viz_team import plot_result
from .viz_paths import add_speed_colorbars, draw_speed_paths, draw_task_markers


def plot_fronts(named,destination,title):
    fig,ax=plt.subplots(figsize=(9,6))
    for label,front in named.items():
        ordered=sorted(front,key=lambda s:s['objectives'][1])
        ax.plot([s['objectives'][1] for s in ordered],[s['reward'] for s in ordered],'.-',label=label)
    ax.set(xlabel='Mean completion time (s; minimize)',ylabel='Unique team reward (maximize)',title=title)
    ax.grid(alpha=.25);ax.legend(fontsize=8);fig.tight_layout();fig.savefig(destination,dpi=160);plt.close(fig)


def plot_communication(data,directory,prefix='full'):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    if not data['front']:return
    row=next((row for row in data.get('tc_slices',[]) if row['tc']==data['config']['recurrence_bound']),None)
    options=[data['front'][i] for i in row['front_indices']] if row and row['front_indices'] else data['front']
    chosen=max(options,key=lambda s:(s['reward'],-s['objectives'][1]))
    # Reuse actual quadratic paths / speed rendering; add free-visit markers
    # and FREE visit positions to a separate geometry figure.
    plot_result({**data,'front':options},directory,prefix)
    fig,axes=plt.subplots(2,1,figsize=(10,7),sharex=True)
    records=chosen['communication']['contacts']
    for i,record in enumerate(records):
        for s,e in record['raw']:axes[0].plot([s,e],[i,i],color='lightgray',linewidth=7)
        for s,e in record['effective']:axes[0].plot([s,e],[i,i],color='tab:blue',linewidth=3,marker='.' if s==e else None)
    axes[0].set(yticks=range(len(records)),yticklabels=[f"{r['agents'][0]+1}–{r['agents'][1]+1}" for r in records],ylabel='Agent pair',title='Instantaneous RSSI-qualified links (blue)')
    trace=chosen['communication']['history'];times=[];ages=[]
    for t,left,event in trace:times.extend([t,t]);ages.extend([left,event])
    axes[1].plot(times,ages,label='Peak instantaneous information age')
    tc = data['config']['recurrence_bound']
    if tc not in ('inf', 'infinity'):
        axes[1].axhline(float(tc),color='tab:red',linestyle='--',label='Tc')
    for m,c in enumerate(chosen['completion_times']):axes[1].axvline(c,color='gray',alpha=.3)
    axes[1].set(xlabel='Mission time (s)',ylabel='Information staleness (s)',title=f"Supremum Δ={chosen['peak_staleness']:.4g}s; arrival markers include free terminal presence")
    axes[1].legend();axes[1].grid(alpha=.25);fig.tight_layout();fig.savefig(directory/f'{prefix}-communication.png',dpi=160);plt.close(fig)
    fig,ax=plt.subplots(figsize=(8,7));problem=data['problem']
    reached=set().union(*(set(ids) for ids in chosen.get('reached_tasks',[])))
    draw_task_markers(ax,problem['tasks'],reached)
    _, speed_colors = draw_speed_paths(
        ax, chosen['trajectories'], communication=chosen.get('communication')
    )
    for m,tr in enumerate(chosen['trajectories']):
        for v in chosen['routes'][m]:
            if v['kind']=='FREE':ax.scatter(*v['position'],marker='D',facecolors='none',edgecolors='tab:red',s=70)
    ax.scatter(*problem['start'],marker='s',color='#ff6361',edgecolors='black',s=130,label='Start',zorder=5);ax.scatter(*problem['end'],marker='X',color='#58508d',edgecolors='black',s=130,label='Goal',zorder=5)
    ax.scatter([],[],marker='D',facecolors='none',edgecolors='tab:red',label='Free waypoint')
    ax.set(xlabel='x (m)',ylabel='y (m)',title='Continuous paths and freely positioned rendezvous visits');ax.set_aspect('equal');ax.legend();ax.grid(alpha=.2);fig.patch.set_facecolor('white');ax.set_facecolor('white')
    add_speed_colorbars(fig, ax, speed_colors)
    fig.savefig(directory/f'{prefix}-free-waypoints.png',dpi=160);plt.close(fig)
