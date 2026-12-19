// Partition, density and cooperative seeds (core/search/seed_construction.py).
//
// Python's seed functions are lazy generators that Runner._run_search consumes with `break` (initialization budget).
// partition_seeds draws from the RNG (shuffle) AFTER yielding the first num_agents seeds, so laziness is observable:
// if the loop breaks early the shuffle never happens. All three are therefore callback-style: each seed is built only
// when requested and `consume` returns false to stop (equivalent to `break`; nothing further is computed or drawn).
// Runner::run_search must call them as, for example:
//   density_seeds(direct, problem, [&](Solution s) {
//     if (initialization_exhausted()) return false;
//     evaluate(s, "density_seed"); return true; });
#pragma once
#include <functional>

#include "problem.hpp"
#include "pyrandom.hpp"
#include "runner.hpp"
#include "solution.hpp"

namespace top_icc {

using SeedConsumer = std::function<bool(Solution)>;

void density_seeds(const Solution& base, const Problem& problem, const SeedConsumer& consume);
void partition_seeds(const Solution& base, const Problem& problem, PyRandom& rng, const SeedConsumer& consume);
void cooperative_seeds(const Solution& base, const Problem& problem, const SeedConsumer& consume);

// The three _run_search seed loops (density, partition, cooperative unless route_only), each stopping at the first
// initialization_exhausted(), checked after the seed is generated and before it is evaluated (Python order).
void run_seed_phases(Runner& runner, const Solution& direct);

// `base` is the evaluated direct solution (base.evaluation must be set).
void construct_reward_seed(Runner& runner, const Solution& base);

}  // namespace top_icc
