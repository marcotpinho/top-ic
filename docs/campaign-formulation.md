# Formulation used by the registered comparison

The primary resource for new instances is geometric route length, the sum of Euclidean distances between consecutive visits. Every agent has an individual distance budget. This resource differs from the actual arclength of its curved cinematic trajectory, which is exported separately. The native TOP-ICC objectives remain maximum unique team reward and minimum mean completion time, with per-axis velocity and acceleration limits and intermittent multi-hop communication. Jerk is unbounded.

Schema 1 retains temporal budgets in seconds. Schema 2 supports explicit `budget_unit: distance` with `distance_budget` per agent. Old numerical time budgets are never implicitly reinterpreted as distance. The explicit conversion utility requires new distance values. Budget previews, feasibility and repair use the declared resource; removals rank reward lost per resource saved.

RSSI is `Ptx - 10*n*log10(max(distance, dmin))`, with Ptx=-30 dBm, n=2 and dmin=0.1 m for this campaign. Noise is disabled. Contact is defined by the explicit RSSI threshold, mathematically equivalent to a distance threshold. Motion contacts are continuously evaluated over constant-acceleration pieces and information propagates through connected components, including relay.

The controlled benchmark is isolated on branch `top-icc-vs-top-cc`. Both route searches use the same deterministic decoder: endpoints use the problem's nonzero endpoint velocity; intermediate headings derive from adjacent route geometry and a fixed directional speed fraction 0.5. FREE visits are omitted. Both searches use the same KOP connector and continuous communication evaluator, distance budget, feasibility tolerance, and reward/maximum-geometric-length objectives. The full TOP-ICC ablation keeps its native reward/mean-time objectives in both arms.

Official Chao coordinates are interpreted at one metre per coordinate unit. Limits are 3 m/s and 1.5 m/s² per axis for all agents. The communication radius is one quarter of the instance's geometric diameter, fixed before pilot outcomes. Rounding is not applied to source coordinates, rewards or budgets. These physical/communication parameters extend the original benchmark and do not replace its route budgets or agent counts.

Only the registered campaign outputs and independently validated solutions may enter confirmatory tables. Earlier results labelled matched used incomplete harmonization and are excluded.
