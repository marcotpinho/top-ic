// Run result and stable search diagnostics (mirrors entities/search/RunResult.py + core/search/statistics.py).
#pragma once
#include <optional>
#include <string>
#include <vector>

#include "config.hpp"
#include "json.hpp"
#include "problem.hpp"
#include "runner.hpp"
#include "solution.hpp"

namespace top_icc {

struct RunResult {
  Problem problem;
  Config config;
  std::vector<Solution> front;
  Json statistics;  // object, Python key order
  double elapsed_seconds = 0.0;
  std::string status;
  std::vector<Solution> candidate_bank;
  std::vector<Solution> dominated_archive;
  std::optional<Solution> best_feasible;
  Json minimal_core;  // effort, counters, checkpoints (minimal and check record modes)
};

// Python computes reward = sum(task.reward ...) over the reached tasks: the int 0 when none is reached. Then
// objectives[0] = -reward and Evaluation.reward are the int 0 as well; these helpers reproduce that JSON type.
bool reward_is_int_zero(const Evaluation& ev);
Json reward_json(const Evaluation& ev);            // Evaluation.reward
Json objectives_json(const Evaluation& ev);        // list(objectives)

// statistics.median for floats (sorted, middle or mean of the two middle values); throws ValueError when empty.
double py_median(std::vector<double> values);

double mean_task_jaccard(const Runner& runner);  // _mean_task_jaccard
double mean_task_jaccard(const std::vector<Solution>& front);
RunResult finish(Runner& runner, const std::string& status);

}  // namespace top_icc
