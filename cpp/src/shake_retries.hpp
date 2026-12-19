// Retry shaken candidates rejected as duplicates (mirrors core/search/shake_retries.py of the variant).
#pragma once
#include <optional>

#include "history.hpp"
#include "runner.hpp"
#include "solution.hpp"

namespace top_icc {

// `selection` is the current row of runner.archive.selection_history (mutated: shake_* keys).
std::optional<Solution> evaluate_shake(Runner& runner, const Solution& base, int strength, SelectionRecord& selection);

}  // namespace top_icc
