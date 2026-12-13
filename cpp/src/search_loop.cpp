#include "search_loop.hpp"

#include <algorithm>
#include <set>
#include <unordered_set>

#include "communication_repair.hpp"
#include "edit_helpers.hpp"
#include "generation_stop.hpp"
#include "profiling.hpp"
#include "selection.hpp"
#include "shaking.hpp"

namespace topcc {

std::pair<double, std::vector<Solution>> search_family(Runner& runner, const std::string& name, const Solution& base,
                                                       long long iteration, long long pass_index) {
  NeighborhoodTiming& timing = runner.profile.neighborhood(name);
  timing.calls += 1;
  std::unordered_set<std::string> initial_keys;
  for (const auto& solution : runner.archive.front()) initial_keys.insert(solution.key);
  double initial_hypervolume = runner.archive_hypervolume();
  double base_cv = base.evaluation->comm_violation;
  double best_cv = base_cv;
  std::vector<Solution> cv_entrants;
  {
    ScopedTimer total(timing.total_seconds);
    std::vector<Solution> candidates;
    {
      ScopedTimer generation(timing.generation_seconds);
      generate_until(runner.neighborhood, name, base, "search", iteration + 1, pass_index + 1,
                     [&](Solution candidate) {
                       candidates.push_back(std::move(candidate));
                       return true;
                     });
    }
    std::size_t execution_index = runner.neighborhood.executions.size() - 1;
    long long evaluated_before = runner.counts.geti("evaluated");
    std::vector<std::optional<Solution>> scored_candidates;
    {
      ScopedTimer evaluation(timing.evaluation_seconds);
      scored_candidates = runner.evaluate_batch(candidates, name, base);
    }
    for (const auto& scored : scored_candidates) {
      if (scored && scored->evaluation->valid) {
        double cv = scored->evaluation->comm_violation;
        if (cv < best_cv) {
          best_cv = cv;
          cv_entrants.assign(1, *scored);
        } else if (cv == best_cv && cv < base_cv) {
          cv_entrants.push_back(*scored);
        }
      }
    }
    runner.neighborhood.executions[execution_index].set("candidates_evaluated",
                                                        runner.counts.geti("evaluated") - evaluated_before);
  }
  if (base_cv > runner.config.numerical_tolerance) return {base_cv - best_cv, std::move(cv_entrants)};
  std::vector<Solution> entrants;
  for (const auto& solution : runner.archive.front())
    if (!initial_keys.count(solution.key)) entrants.push_back(solution);
  double improvement = runner.archive_hypervolume() - initial_hypervolume;
  return {improvement, std::move(entrants)};
}

namespace {

std::set<PoolVector> nondominated_pool_vectors(Runner& runner) {
  std::set<PoolVector> vectors;
  for (const auto& solution : nondominated_pool(runner.archive.pool(), runner.config.objective_mode))
    vectors.insert(pool_vector(solution, runner.config.objective_mode));
  return vectors;
}

}  // namespace

void run_iterations(Runner& runner) {
  long long stagnation = 0;
  ScopedTimer loop_timer(runner.profile.search_loop_seconds);
  for (long long iteration = 0; iteration < runner.config.max_iterations; ++iteration) {
    if (runner.exhausted() || !(!runner.archive.front().empty() || !runner.archive.pool().empty())) break;
    runner.iterations = iteration + 1;
    Solution base = runner.archive.select(iteration);
    std::size_t selection_index = runner.archive.selection_history.size() - 1;
    double selection_started = runner.now();
    long long evaluations_started = runner.counts.geti("exact_evaluations");
    double hypervolume_started = runner.archive_hypervolume();
    runner.active_base = base;
    runner.active_base_source = runner.archive.selection_history[selection_index].at("source").as_string();
    std::unordered_set<std::string> initial_front_keys;
    for (const auto& solution : runner.archive.front()) initial_front_keys.insert(solution.key);
    std::set<PoolVector> initial_pool_vectors = nondominated_pool_vectors(runner);
    Solution working;
    if (runner.config.ruin_recreate_enabled) {
      int strength = stagnation < 2 ? 1 : stagnation < 5 ? 2 : 3;
      Solution shaken = ruin_recreate(base, runner.config, runner.rng, strength);
      std::optional<Solution> result = runner.evaluate(shaken, "ruin_recreate");
      working = result ? *result : base;
    } else {
      working = base;
    }
    if (runner.config.communication_repair_enabled && working.evaluation->valid &&
        working.evaluation->comm_violation > runner.config.numerical_tolerance)
      working = repair_communication(runner, working);
    const std::vector<std::string> names = runner.neighborhood.names;
    for (const auto& name : names) {
      if (runner.exhausted()) break;
      bool kinematic = name == "velocity_change" || name == "free_segment";
      bool refine_now = iteration % runner.config.kinematic_refinement_interval == 0 ||
                        working.evaluation->comm_violation > runner.config.numerical_tolerance;
      if (kinematic && !refine_now) continue;
      Solution pass_base = working;
      for (long long pass_index = 0; pass_index < runner.config.neighborhood_max_passes; ++pass_index) {
        if (runner.exhausted()) break;
        double threshold = pass_base.evaluation->comm_violation > runner.config.numerical_tolerance
                               ? runner.config.numerical_tolerance
                               : runner.config.neighborhood_hv_tau;
        auto [improvement, entrants] = search_family(runner, name, pass_base, iteration, pass_index);
        if (improvement <= threshold || entrants.empty()) break;
        pass_base = runner.rng.choice(entrants);
        working = pass_base;
      }
    }
    bool new_front = false;
    for (const auto& solution : runner.archive.front())
      if (!initial_front_keys.count(solution.key)) { new_front = true; break; }
    bool pool_improvement = false;
    for (const auto& vector : nondominated_pool_vectors(runner)) {
      if (initial_pool_vectors.count(vector)) continue;
      bool dominated = false;
      for (const auto& previous : initial_pool_vectors)
        if (vector_dominates(previous, vector)) { dominated = true; break; }
      if (!dominated) { pool_improvement = true; break; }
    }
    Json& selection = runner.archive.selection_history[selection_index];
    selection.set("exact_evaluations_spent", runner.counts.geti("exact_evaluations") - evaluations_started);
    selection.set("elapsed_seconds", runner.now() - selection_started);
    selection.set("hypervolume_gain", runner.archive_hypervolume() - hypervolume_started);
    selection.set("front_changed", new_front);
    selection.set("pool_improved", pool_improvement);
    runner.archive.mark_expansion(base, new_front || pool_improvement);
    stagnation = (new_front || pool_improvement) ? 0 : stagnation + 1;
    runner.active_base.reset();
    runner.active_base_source.reset();
    runner.record_archive_objectives(iteration + 1);
    runner.record_metrics(iteration + 1);
  }
}

}  // namespace topcc
