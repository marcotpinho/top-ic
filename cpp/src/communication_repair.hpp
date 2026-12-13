// Bounded communication repair driven by the ordered-pair bottleneck (core/repair/communication_repair.py).
#pragma once
#include <optional>

#include "runner.hpp"
#include "solution.hpp"

namespace topcc {

// solution.evaluation must be set. Evaluates candidates through runner.evaluate and appends runner.repair_history rows.
Solution repair_communication(Runner& runner, const Solution& solution,
                              std::optional<long long> candidate_limit = std::nullopt);

}  // namespace topcc
