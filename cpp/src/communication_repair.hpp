// Bounded communication repair driven by the ordered-pair bottleneck (core/repair/communication_repair.py).
#pragma once

#include "runner.hpp"
#include "solution.hpp"

namespace top_icc {

// solution.evaluation must be set. Evaluates candidates through runner.evaluate and appends runner.repair_history rows.
Solution repair_communication(Runner& runner, const Solution& solution, long long candidate_limit);

}  // namespace top_icc
