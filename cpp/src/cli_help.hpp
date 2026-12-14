// Generated from the Python argparse parser (prog "topcc", 80 columns); do not edit.
#pragma once
namespace topcc {
inline constexpr const char* CLI_USAGE = R"HELP(usage: topcc [-h] [--campaign-output] [--instance INSTANCE] [--seed SEED]
             [--evaluation-cache-size EVALUATION_CACHE_SIZE]
             [--route-cache-size ROUTE_CACHE_SIZE]
             [--disable-incremental-evaluation] [--verify-incremental]
             [--max-seconds MAX_SECONDS] [--max-cpu-seconds MAX_CPU_SECONDS]
             [--reconstruction-policy {legacy,expanded}]
             [--elite-reward-stagnation] [--shake-duplicate-retries {0,1,2}]
             [--max-neighbors-per-iteration MAX_NEIGHBORS_PER_ITERATION]
             [--max-evaluations MAX_EVALUATIONS]
             [--max-iterations MAX_ITERATIONS]
             [--initialization-budget-fraction INITIALIZATION_BUDGET_FRACTION]
             [--neighborhood-hv-tau NEIGHBORHOOD_HV_TAU]
             [--neighborhood-max-passes NEIGHBORHOOD_MAX_PASSES]
             [--archive-size ARCHIVE_SIZE] [--eps-reward EPS_REWARD]
             [--eps-time EPS_TIME] [--headings HEADINGS]
             [--speed-fractions SPEED_FRACTIONS [SPEED_FRACTIONS ...]]
             [--velocity-segment-lengths VELOCITY_SEGMENT_LENGTHS [VELOCITY_SEGMENT_LENGTHS ...]]
             [--disable [DISABLE ...]]
             [--kinematic-refinement-interval KINEMATIC_REFINEMENT_INTERVAL]
             [--comm-range COMM_RANGE] [--rssi-threshold RSSI_THRESHOLD]
             [--recurrence-bound RECURRENCE_BOUND]
             [--relay-policy {direct,simultaneous,full}]
             [--contact-kernel {python,numba}]
             [--dominated-archive-size DOMINATED_ARCHIVE_SIZE]
             [--communication-repair-rounds COMMUNICATION_REPAIR_ROUNDS]
             [--disable-communication-repair] [--disable-ruin-recreate]
             [--disable-pool]
             [--elite-selection-probability ELITE_SELECTION_PROBABILITY]
             [--pool-selection-probability POOL_SELECTION_PROBABILITY]
             [--elite-cooldown-after ELITE_COOLDOWN_AFTER]
             [--elite-cooldown-iterations ELITE_COOLDOWN_ITERATIONS]
             [--waypoint-workspace XMIN XMAX YMIN YMAX]
             [--waypoint-steps WAYPOINT_STEPS [WAYPOINT_STEPS ...]]
             [--neighborhood-candidates NEIGHBORHOOD_CANDIDATES]
             [--output OUTPUT] [--free-segment-radius FREE_SEGMENT_RADIUS]
             [--disable-free-moves] [--route-only] [--fixed-velocities]
             [--structural-decoder]
             [--objective-mode {reward_time,reward_length,reward_only}]
             [--record-mode {full,minimal,check}]
)HELP";
inline constexpr const char* CLI_HELP = R"HELP(usage: topcc [-h] [--campaign-output] [--instance INSTANCE] [--seed SEED]
             [--evaluation-cache-size EVALUATION_CACHE_SIZE]
             [--route-cache-size ROUTE_CACHE_SIZE]
             [--disable-incremental-evaluation] [--verify-incremental]
             [--max-seconds MAX_SECONDS] [--max-cpu-seconds MAX_CPU_SECONDS]
             [--reconstruction-policy {legacy,expanded}]
             [--elite-reward-stagnation] [--shake-duplicate-retries {0,1,2}]
             [--max-neighbors-per-iteration MAX_NEIGHBORS_PER_ITERATION]
             [--max-evaluations MAX_EVALUATIONS]
             [--max-iterations MAX_ITERATIONS]
             [--initialization-budget-fraction INITIALIZATION_BUDGET_FRACTION]
             [--neighborhood-hv-tau NEIGHBORHOOD_HV_TAU]
             [--neighborhood-max-passes NEIGHBORHOOD_MAX_PASSES]
             [--archive-size ARCHIVE_SIZE] [--eps-reward EPS_REWARD]
             [--eps-time EPS_TIME] [--headings HEADINGS]
             [--speed-fractions SPEED_FRACTIONS [SPEED_FRACTIONS ...]]
             [--velocity-segment-lengths VELOCITY_SEGMENT_LENGTHS [VELOCITY_SEGMENT_LENGTHS ...]]
             [--disable [DISABLE ...]]
             [--kinematic-refinement-interval KINEMATIC_REFINEMENT_INTERVAL]
             [--comm-range COMM_RANGE] [--rssi-threshold RSSI_THRESHOLD]
             [--recurrence-bound RECURRENCE_BOUND]
             [--relay-policy {direct,simultaneous,full}]
             [--contact-kernel {python,numba}]
             [--dominated-archive-size DOMINATED_ARCHIVE_SIZE]
             [--communication-repair-rounds COMMUNICATION_REPAIR_ROUNDS]
             [--disable-communication-repair] [--disable-ruin-recreate]
             [--disable-pool]
             [--elite-selection-probability ELITE_SELECTION_PROBABILITY]
             [--pool-selection-probability POOL_SELECTION_PROBABILITY]
             [--elite-cooldown-after ELITE_COOLDOWN_AFTER]
             [--elite-cooldown-iterations ELITE_COOLDOWN_ITERATIONS]
             [--waypoint-workspace XMIN XMAX YMIN YMAX]
             [--waypoint-steps WAYPOINT_STEPS [WAYPOINT_STEPS ...]]
             [--neighborhood-candidates NEIGHBORHOOD_CANDIDATES]
             [--output OUTPUT] [--free-segment-radius FREE_SEGMENT_RADIUS]
             [--disable-free-moves] [--route-only] [--fixed-velocities]
             [--structural-decoder]
             [--objective-mode {reward_time,reward_length,reward_only}]
             [--record-mode {full,minimal,check}]

TOP-ICC sampled MOVNS search

options:
  -h, --help            show this help message and exit
  --campaign-output     save scientific campaign artifacts (default: False)
  --instance INSTANCE   instance JSON path; omitting it runs the built-in two-
                        agent smoke map (default: None)
  --seed SEED           seed for the run's random generator (default: 42)
  --evaluation-cache-size EVALUATION_CACHE_SIZE
  --route-cache-size ROUTE_CACHE_SIZE
  --disable-incremental-evaluation
                        evaluate complete candidate trajectories without
                        reusing their parent (default: False)
  --verify-incremental  compare incremental evaluations with an independent
                        complete evaluation (default: False)
  --max-seconds MAX_SECONDS
                        search wall-time limit in seconds (default: 30.0)
  --max-cpu-seconds MAX_CPU_SECONDS
                        optional search CPU time limit in seconds (default:
                        None)
  --reconstruction-policy {legacy,expanded}
                        task selection and placement during ruin and
                        reconstruction (default: legacy)
  --elite-reward-stagnation
                        reset stagnation after elite expansions only for a
                        best feasible reward gain (default: False)
  --shake-duplicate-retries {0,1,2}
                        additional ruin/recreate attempts after a duplicate
                        (default: 0)
  --max-neighbors-per-iteration MAX_NEIGHBORS_PER_ITERATION
                        combined per-iteration proposal limit for
                        communication repair and local search (default: None)
  --max-evaluations MAX_EVALUATIONS
                        maximum distinct candidates sent through the evaluator
                        (default: 2000)
  --max-iterations MAX_ITERATIONS
                        maximum outer local-search iterations (default: 100)
  --initialization-budget-fraction INITIALIZATION_BUDGET_FRACTION
                        maximum fraction of time and exact-evaluation budgets
                        used by initialization (default: 0.2)
  --neighborhood-hv-tau NEIGHBORHOOD_HV_TAU
                        minimum normalized archive hypervolume gain required
                        to repeat a neighborhood (default: 0.0)
  --neighborhood-max-passes NEIGHBORHOOD_MAX_PASSES
                        maximum passes per neighborhood in each outer
                        iteration (default: 3)
  --archive-size ARCHIVE_SIZE
                        maximum epsilon-front representatives before box
                        coarsening (default: 100)
  --eps-reward EPS_REWARD
                        epsilon-box width for negative reward units (default:
                        1.0)
  --eps-time EPS_TIME   epsilon-box width for mean completion time in seconds
                        (default: 0.1)
  --headings HEADINGS   number of heading directions in the visit-velocity
                        menu (default: 8)
  --speed-fractions SPEED_FRACTIONS [SPEED_FRACTIONS ...]
                        fractions of each axis speed limit used in the
                        velocity menu (default: [0.1, 0.25, 0.5, 0.75, 1])
  --velocity-segment-lengths VELOCITY_SEGMENT_LENGTHS [VELOCITY_SEGMENT_LENGTHS ...]
                        visit counts for contiguous velocity-change blocks
                        (default: [2, 3])
  --disable [DISABLE ...]
                        ICC neighborhood family names to omit from the search
                        (default: [])
  --kinematic-refinement-interval KINEMATIC_REFINEMENT_INTERVAL
                        run velocity and FREE refinement every N structural
                        iterations (default: 3)
  --comm-range COMM_RANGE
                        distance mapped to the TOP-CC log-distance RSSI
                        contact threshold (default: 2.0)
  --rssi-threshold RSSI_THRESHOLD
                        explicit RSSI contact threshold in dBm (default: None)
  --recurrence-bound RECURRENCE_BOUND
                        maximum allowed information staleness T_c in seconds;
                        use inf for no finite bound (default: 5.0)
  --relay-policy {direct,simultaneous,full}
                        information relay semantics used during search and
                        evaluation (default: full)
  --contact-kernel {python,numba}
                        contact computation backend; numba is an optional
                        float64 compiled kernel (default: python)
  --dominated-archive-size DOMINATED_ARCHIVE_SIZE
                        maximum physically valid dominated solutions kept for
                        search bases (default: 100)
  --communication-repair-rounds COMMUNICATION_REPAIR_ROUNDS
                        maximum communication-repair rounds; 0 disables repair
                        (default: 3)
  --disable-communication-repair
  --disable-ruin-recreate
                        start each iteration from its selected base without
                        ruin-and-recreate (default: False)
  --disable-pool
  --elite-selection-probability ELITE_SELECTION_PROBABILITY
                        probability of expanding the maximum-reward minimum-
                        time elite (default: 0.3)
  --pool-selection-probability POOL_SELECTION_PROBABILITY
                        pool probability under elite_mixture (default: 0.3)
  --elite-cooldown-after ELITE_COOLDOWN_AFTER
                        unsuccessful elite expansions before cooldown
                        (default: 3)
  --elite-cooldown-iterations ELITE_COOLDOWN_ITERATIONS
                        iterations that suppress elite selection after
                        stagnation (default: 3)
  --waypoint-workspace XMIN XMAX YMIN YMAX
                        bounds for free waypoints; inferred from the instance
                        when omitted (default: None)
  --waypoint-steps WAYPOINT_STEPS [WAYPOINT_STEPS ...]
                        distance steps used to propose or move free waypoints
                        (default: [1.0, 0.25])
  --neighborhood-candidates NEIGHBORHOOD_CANDIDATES
                        maximum sampled proposals generated per neighborhood
                        call (default: 120)
  --output OUTPUT       path for the complete JSON run result (default: None)
  --free-segment-radius FREE_SEGMENT_RADIUS
                        maximum lateral FREE offset from a route segment;
                        defaults to communication range (default: None)
  --disable-free-moves
  --route-only
  --fixed-velocities
  --structural-decoder
  --objective-mode {reward_time,reward_length,reward_only}
  --record-mode {full,minimal,check}
                        full: complete result JSON; minimal: compact per-run
                        record computed online, no history (written to
                        --output); check: full result plus the minimal record
                        under minimal_record (default: full)
)HELP";
}
