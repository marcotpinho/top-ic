// Restore explicit resource budgets (core/repair/budget_repair.py + entities/repair/RoutePreview.py).
#pragma once
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "history.hpp"
#include "runner.hpp"
#include "solution.hpp"

namespace top_icc {

struct RoutePreview {
  std::vector<double> completion_times;
  std::vector<std::vector<double>> connection_times;
  std::vector<double> resource_values;
};

// Throws MotionError/ValueError like Python (callers catch ValueError).
RoutePreview preview_solution(Runner& runner, const Solution& solution);

// _preview_removal: `index` is the removed visit index in the original route.
RoutePreview preview_removal(Runner& runner, const RoutePreview& current, const Solution& candidate, int agent,
                             int index);

// Tuple (ratio, reward_lost, -resource_saved, agent, visit_index, candidate, preview).
struct DropChoice {
  double ratio;
  double reward_lost;
  double neg_resource_saved;
  int agent;
  int visit_index;
  Solution candidate;
  RoutePreview preview;
};

std::vector<DropChoice> drop_choices(Runner& runner, const Solution& solution, const RoutePreview& current,
                                     const std::string& kind);

// Returns (repaired solution or nullopt, record dict with Python's key order).
std::pair<std::optional<Solution>, BudgetRepairRow> repair_over_budget(Runner& runner, const Solution& solution,
                                                            const RoutePreview& preview);

}  // namespace top_icc
