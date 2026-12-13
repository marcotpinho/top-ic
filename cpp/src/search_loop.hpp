// Local-search control flow for sampled MOVNS families (core/search/search_loop.py).
#pragma once
#include <utility>
#include <vector>

#include "runner.hpp"
#include "solution.hpp"

namespace topcc {

// _search_family: (CV reduction or front hypervolume gain, entrants).
std::pair<double, std::vector<Solution>> search_family(Runner& runner, const std::string& name, const Solution& base,
                                                       long long iteration, long long pass_index);

void run_iterations(Runner& runner);

}  // namespace topcc
