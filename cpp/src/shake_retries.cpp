#include "shake_retries.hpp"

#include <algorithm>

#include "shaking.hpp"

namespace topcc {

std::optional<Solution> evaluate_shake(Runner& runner, const Solution& base, int strength, Json& selection) {
  const int retry_limit = runner.config.shake_duplicate_retries;
  Json attempts = Json::array();
  Json outcomes = Json::array();
  selection.set("shake_duplicate_retry_limit", retry_limit);

  std::optional<Solution> evaluated;
  for (int attempt_index = 0; attempt_index < retry_limit + 1; ++attempt_index) {
    int attempt_strength = std::min(3, strength + attempt_index);
    Solution candidate = runner.config.reconstruction_policy == "expanded"
                             ? ruin_recreate(base, runner.config, runner.rng, attempt_strength, &runner.problem)
                             : ruin_recreate(base, runner.config, runner.rng, attempt_strength);

    long long duplicates_before = runner.counts.geti("duplicate");
    evaluated = runner.evaluate(candidate, "ruin_recreate");
    bool duplicate = runner.counts.geti("duplicate") > duplicates_before;
    Json item = Json::object();
    item.set("strength", attempt_strength);
    item.set("duplicate", duplicate);
    item.set("evaluated", evaluated.has_value());
    attempts.push_back(std::move(item));
    outcomes.push_back(duplicate);
    if (evaluated.has_value()) break;
    if (!duplicate || attempt_index == retry_limit || runner.exhausted()) break;
  }

  const long long count = static_cast<long long>(attempts.size());
  selection.set("shake_attempts", std::move(attempts));
  selection.set("shake_duplicate_outcomes", std::move(outcomes));
  selection.set("shake_retry_count", std::max(0LL, count - 1));
  return evaluated;
}

}  // namespace topcc
