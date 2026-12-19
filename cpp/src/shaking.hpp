// Seeded ruin & regret-2 recreate (mirrors core/search/shaking.py).
#pragma once
#include <utility>
#include <vector>

#include "config.hpp"
#include "problem.hpp"
#include "pyrandom.hpp"
#include "solution.hpp"

namespace top_icc {

Solution ruin_recreate(const Solution& solution, const Config& config, PyRandom& rng, int strength,
                       const Problem& problem);

// Iteration order of a CPython 3.12 set of (int, int) tuples built by inserting `items` in order
// (non-negative ints only). Exposed for validation.
std::vector<std::pair<long long, long long>> py_set_order(const std::vector<std::pair<long long, long long>>& items);

}  // namespace top_icc
