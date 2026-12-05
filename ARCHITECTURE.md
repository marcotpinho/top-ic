# TOP-ICC — Architecture map

A stable navigation aid, not an implementation specification. Use Graphify or targeted source inspection for current symbols, dependencies, active operators and defaults. The paths below were checked against `main` at `e07d785`; the active branch may differ.

## Scientific contract

TOP-ICC jointly selects and orders rewarded tasks, assigns them to agents and coordinates continuous kinematic trajectories with optional reward-free waypoints. The principal formulation maximizes unique team reward and minimizes mean agent completion time under individual polygonal route-length budgets. Temporal budgets are a complementary experimental mode, not the principal formulation.

- KOP-style double-integrator connectors respect componentwise velocity and acceleration limits. Intermediate boundary velocities use route geometry and speed fractions, including degenerate-heading and sharp-turn handling. The approved contract requires the resulting velocities to remain consistent after route edits; verify whether the active revision enforces this.
- Communication is modeled by deterministic RSSI/range contacts. Information propagates through connected components and later encounters. Every ordered source–receiver pair must satisfy its peak information-age bound `Tc`. `Tc=0` requires continuous network connectivity under the modeled assumptions; `Tc=inf` removes the age restriction without disabling motion or routing decisions.
- Reward is credited once per explicitly visited task. The feasible archive optimizes reward and mean completion time; communication violation guides the auxiliary pool and repair, not the reported mission objectives.

The manuscript in `paper/` and approved specs define the scientific intent. Code and validated run records establish actual behavior. Check both for scientific changes.

## Module map

| Area | Source entry points |
|---|---|
| CLI and result serialization | `src/core/application/main.py`, `solver.py` (same directory) |
| Problem and configuration | `src/entities/problem/Problem.py`, `Config.py`; `src/core/problem/` |
| Route representation and geometric headings | `src/entities/routing/`; `src/core/routing/` |
| Continuous kinematics | `src/core/motion/`; `src/entities/motion/` |
| Candidate evaluation and scheduling | `src/entities/evaluation/Evaluator.py`; `src/core/evaluation/` |
| Contact detection and information propagation | `src/core/evaluation/contacts.py`, `communication.py`, `rssi.py` |
| Search coordination | `src/entities/search/Runner.py`; `src/core/search/search_loop.py` |
| Candidate preparation and integration | `src/core/search/archive_updates.py` |
| Initialization, selection and perturbation | `src/core/search/seed_construction.py`, `selection.py`, `shaking.py` |
| Feasible archive and auxiliary pool | `src/entities/search/Archive.py`, `ParetoPool.py`, `epsilon/` |
| Repair | `src/core/repair/` |
| Neighborhoods | `src/core/neighborhoods/registry.py` and adjacent operators |
| Visualization | `src/core/visualization/` |

`src/entities/` contains data models and coordinating classes. `src/core/` contains domain operations and algorithm components. Both participate in the solver; directory placement alone does not imply execution order. Some files implement historical or optional paths: inspect the active registry and configuration before attributing behavior to a run.

## Solver flow

```text
problem + configuration
    -> Runner: initialization and adaptive search
    -> candidate preparation / route edits / resource repair
    -> kinematic reconstruction and resource checks
    -> contact extraction and chronological information propagation
    -> objectives + feasibility
    -> feasible archive / auxiliary pool / incumbent
    -> selection, perturbation, communication repair and neighborhoods
```

This is a conceptual flow: preparation, evaluation, repair and integration recur during initialization and search. Consult the actual call graph for ordering and exceptions. In particular, a change to route geometry or timing can affect connectors, resource usage, downstream contacts, directed information age and cached evaluations.

## Experiments and evidence

| Location | Responsibility |
|---|---|
| `scripts/run_experiment.py` | Single TOP-ICC run and reproducibility bundle |
| `scripts/chao_campaign.py` | Campaign protocol, stage planning and orchestration |
| `scripts/chao_campaign_jobs.py` | Manifest-driven jobs, validation and job-level resume |
| `scripts/chao_campaign_analysis.py`, `scripts/relay_offline.py` | Campaign analysis and relay replay |
| `scripts/prepare_sisr_top.py`, `scripts/run_sisr_top.py`, `baselines/sisr-top/` | SISR-TOP integration |
| `benchmarks/`, `maps/` | Benchmark sources, prepared instances and synthetic scenarios |
| `tst/` | Verification and experiment utilities; inspect before use |
| `results/` | Immutable run evidence, manifests, ledgers and derived analysis. Save `raw/` for execution results and `analysis/` for hypothesis results |
| `paper/`, `spec/`, `docs/` | Manuscript, task contracts and supporting documentation |

The Chao runner may require a separate TOP-CC checkout. Locate its active configuration rather than assuming the external checkout exists. Resolve current campaign parameters from manifests and run configurations, not from this file. Time checkpoints need not contain resumable solver state; verify resume semantics before distributing work.

Do not infer the method used in a completed run from the current branch. Resolve its revision and configuration from the saved run provenance. Historical artifacts remain valid evidence for their original protocol, not automatically for a new revision.