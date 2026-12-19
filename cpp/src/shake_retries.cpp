#include "shake_retries.hpp"

#include <algorithm>

#include "shaking.hpp"

namespace top_icc {

std::optional<Solution> evaluate_shake(Runner& runner, const Solution& base, int strength, SelectionRecord& selection) {
  const int retry_limit = runner.config.shake_duplicate_retries;
  std::vector<ShakeAttemptRow> attempts;

  std::optional<Solution> evaluated;
  for (int attempt_index = 0; attempt_index < retry_limit + 1; ++attempt_index) {
    int attempt_strength = std::min(3, strength + attempt_index);
    Solution candidate = ruin_recreate(base, runner.config, runner.rng, attempt_strength, runner.problem);

    long long duplicates_before = runner.counts.geti("duplicate");
    evaluated = runner.evaluate(candidate, "ruin_recreate");
    bool duplicate = runner.counts.geti("duplicate") > duplicates_before;
    attempts.push_back(ShakeAttemptRow{attempt_strength, duplicate, evaluated.has_value()});
    if (evaluated.has_value()) break;
    if (!duplicate || attempt_index == retry_limit || runner.exhausted()) break;
  }

  selection.shake_attempts = std::move(attempts);
  return evaluated;
}

}  // namespace top_icc
