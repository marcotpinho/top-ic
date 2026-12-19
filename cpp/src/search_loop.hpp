// Local-search control flow for sampled MOVNS families (core/search/search_loop.py).
#pragma once
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "runner.hpp"
#include "solution.hpp"

namespace top_icc {

// _search_family: (CV reduction or front hypervolume gain, entrants).
std::pair<double, std::vector<Solution>> search_family(Runner& runner, const std::string& name, const Solution& base,
                                                       long long iteration, long long pass_index,
                                                       std::optional<long long> candidate_limit = std::nullopt);

void run_iterations(Runner& runner);

}  // namespace top_icc
