// Candidate evaluation and epsilon-front/pool updates (core/search/archive_updates.py).
#pragma once
#include <optional>
#include <string>

#include "counter.hpp"
#include "runner.hpp"
#include "solution.hpp"

namespace top_icc {

struct PreparedCandidate {
  Solution candidate;
  Counter* row;         // runner.by_family[family]
  Counter* repair_row;  // runner.by_family["budget_repair_drop"] or nullptr
};

// Returns nullopt where Python returns None. `parent` may be nullptr.
std::optional<PreparedCandidate> prepare_candidate(Runner& runner, const Solution& solution,
                                                   const std::string& family, const Solution* parent = nullptr);

std::optional<Solution> integrate_candidate(Runner& runner, const Solution& scored, const std::string& family,
                                            Counter& row, Counter* repair_row);

std::optional<Solution> evaluate_candidate(Runner& runner, const Solution& solution, const std::string& family,
                                           const Solution* parent = nullptr);

}  // namespace top_icc
