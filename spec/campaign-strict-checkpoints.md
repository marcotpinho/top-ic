# Registered TOP-ICC / TOP-CC campaign

The complete user protocol P1–P4, T1–T5 and E0/E2–E6 is required. Earlier runs under `pilot_1h`, `final_5h`, `chao_controlled` and `live_campaign` predate harmonization and cannot enter confirmatory tables.

## Checkpoints

1. Verify official Chao data from KU Leuven, header counts, units, depot and endpoint. Local maps `1.txt`–`5.txt` lack verified Chao provenance and remain legacy probes.
2. Preserve schema 1 temporal instances; use schema 2 distance instances without implicit reinterpretation. Evaluate and repair the same resource everywhere.
3. Use common geometric decoder (fraction 0.5, route-derived headings, fixed endpoint velocities), KOP connector, exact continuous contacts and vector clocks for matched search. Controlled objectives are reward and maximum geometric length. Native objectives remain unchanged.
4. Validate RSSI equivalence, two-agent connectivity, three-agent relay, budgets and decoder agreement before pilot or final campaign.
5. Run exploratory E3/E2/E6 with seeds 7/42 and 300 s caps. Select Plan A only if both controlled methods have feasible solutions and at least one complete search cycle by 300 s; otherwise use Plan B. Do not inspect relative rewards to select regime.
6. Execute the exact selected final schedule with seeds 19/31/53/79 (A) or 19/31/53 (B), maximum four concurrent single-worker runs, under caffeinate. Every experiment receives a separate immutable output folder.
7. Independently reconstruct and audit every solution used in a table. Save validation, physical metrics, failures, timeouts and provenance. E4 uses saved native routes; E5 uses a three-agent relay example; E6 uses native TOP-ICC objectives for both arms.
8. Generate E2–E6 figures, paired summaries and paper-ready text. Keep exploratory and confirmatory samples separate. Do not claim broad superiority from the small campaign.

Budget: six hours after implementation and preparation. Run durations include initialization. External supervisor records wall time, exit status, preparation/plot overhead, and cumulative optimization allocation. The final processing reserve is 33 minutes (A) or 35 minutes (B).
