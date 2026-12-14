#include "search_loop.hpp"

#include <algorithm>
#include <set>
#include <unordered_set>

#include "communication_repair.hpp"
#include "edit_helpers.hpp"
#include "generation_stop.hpp"
#include "profiling.hpp"
#include "selection.hpp"
#include "shake_retries.hpp"
#include "shaking.hpp"

namespace topcc {

std::pair<double, std::vector<Solution>> search_family(Runner& runner, const std::string& name, const Solution& base,
                                                       long long iteration, long long pass_index,
                                                       std::optional<long long> candidate_limit) {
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
      runner.neighborhood.generate(name, base, "search", iteration + 1, pass_index + 1, candidate_limit,
                                   [&](Solution candidate) { candidates.push_back(std::move(candidate)); });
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
    runner.neighborhood.executions[execution_index].candidates_evaluated =
        runner.counts.geti("evaluated") - evaluated_before;
  }
  if (base_cv > runner.config.numerical_tolerance) return {base_cv - best_cv, std::move(cv_entrants)};
  std::vector<Solution> entrants;
  for (const auto& solution : runner.archive.front())
    if (!initial_keys.count(solution.key)) entrants.push_back(solution);
  double improvement = runner.archive_hypervolume() - initial_hypervolume;
  return {improvement, std::move(entrants)};
}

namespace {

long long floor_div(long long a, long long b) {
  long long q = a / b;
  return (a % b != 0 && ((a < 0) != (b < 0))) ? q - 1 : q;
}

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
    bool reward_based_reset = runner.config.elite_reward_stagnation &&
                              runner.archive.selection_history[selection_index].source == SelectionSource::Elite;
    std::optional<double> best_before;
    if (reward_based_reset && runner.best_feasible) best_before = runner.best_feasible->evaluation->reward();
    std::optional<long long> remaining_neighbors;
    if (runner.config.max_neighbors_per_iteration) remaining_neighbors = *runner.config.max_neighbors_per_iteration;
    long long repair_before = runner.counts.geti("capped_repair_neighbors_generated");
    double selection_started = runner.now();
    long long evaluations_started = runner.counts.geti("exact_evaluations");
    double hypervolume_started = runner.archive_hypervolume();
    runner.active_base = base;
    runner.active_base_source = source_name(runner.archive.selection_history[selection_index].source);
    std::unordered_set<std::string> initial_front_keys;
    for (const auto& solution : runner.archive.front()) initial_front_keys.insert(solution.key);
    std::set<PoolVector> initial_pool_vectors = nondominated_pool_vectors(runner);
    Solution working;
    if (runner.config.ruin_recreate_enabled) {
      int strength = stagnation < 2 ? 1 : stagnation < 5 ? 2 : 3;
      std::optional<Solution> result;
      if (runner.config.shake_duplicate_retries) {
        result = evaluate_shake(runner, base, strength, runner.archive.selection_history[selection_index]);
      } else if (runner.config.reconstruction_policy == "expanded") {
        Solution shaken = ruin_recreate(base, runner.config, runner.rng, strength, &runner.problem);
        result = runner.evaluate(shaken, "ruin_recreate");
      } else {
        Solution shaken = ruin_recreate(base, runner.config, runner.rng, strength);
        result = runner.evaluate(shaken, "ruin_recreate");
      }
      if (runner.config.max_cpu_seconds) {
        SelectionRecord& sel = runner.archive.selection_history[selection_index];
        sel.removal_strength = strength;
        sel.shake_evaluated = result.has_value();
        sel.flags |= SelectionRecord::HasRemoval;
      }
      working = result ? *result : base;
    } else {
      working = base;
    }
    if (runner.config.communication_repair_enabled && working.evaluation->valid &&
        working.evaluation->comm_violation > runner.config.numerical_tolerance) {
      std::optional<long long> repair_limit;
      if (remaining_neighbors) repair_limit = floor_div(*remaining_neighbors, 2);
      working = repair_communication(runner, working, repair_limit);
    }
    long long repair_generated = runner.counts.geti("capped_repair_neighbors_generated") - repair_before;
    long long local_generated = 0;
    if (remaining_neighbors) *remaining_neighbors -= repair_generated;
    const std::vector<std::string> names = runner.neighborhood.names;
    long long families_left = 0;
    for (std::size_t name_index = 0; name_index < names.size(); ++name_index) {
      const std::string& name = names[name_index];
      if (runner.exhausted()) break;
      bool kinematic = name == "velocity_change" || name == "free_segment";
      bool refine_now = iteration % runner.config.kinematic_refinement_interval == 0 ||
                        working.evaluation->comm_violation > runner.config.numerical_tolerance;
      if (kinematic && !refine_now) continue;
      std::optional<long long> family_quota;
      if (remaining_neighbors) {
        families_left = 0;
        for (std::size_t k = name_index; k < names.size(); ++k)
          if (!(names[k] == "velocity_change" || names[k] == "free_segment") || refine_now) ++families_left;
        family_quota = floor_div(*remaining_neighbors + families_left - 1, families_left);
      }
      Solution pass_base = working;
      for (long long pass_index = 0; pass_index < runner.config.neighborhood_max_passes; ++pass_index) {
        if (runner.exhausted() || (family_quota && *family_quota == 0)) break;
        std::optional<long long> pass_quota = family_quota;
        if (pass_quota && families_left > 1 && pass_index + 1 < runner.config.neighborhood_max_passes)
          pass_quota = floor_div(3 * *pass_quota + 3, 4);
        double threshold = pass_base.evaluation->comm_violation > runner.config.numerical_tolerance
                               ? runner.config.numerical_tolerance
                               : runner.config.neighborhood_hv_tau;
        auto [improvement, entrants] = search_family(runner, name, pass_base, iteration, pass_index, pass_quota);
        if (family_quota) {
          long long generated = runner.neighborhood.executions.back().candidates_generated;
          local_generated += generated;
          *family_quota -= generated;
          *remaining_neighbors -= generated;
        }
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
    SelectionRecord& selection = runner.archive.selection_history[selection_index];
    if (remaining_neighbors) {
      selection.repair_neighbors_generated = repair_generated;
      selection.local_neighbors_generated = local_generated;
      selection.flags |= SelectionRecord::HasNeighbors;
    }
    selection.exact_evaluations_spent = runner.counts.geti("exact_evaluations") - evaluations_started;
    selection.elapsed_seconds = runner.now() - selection_started;
    selection.hypervolume_gain = runner.archive_hypervolume() - hypervolume_started;
    selection.front_changed = new_front;
    selection.pool_improved = pool_improvement;
    selection.flags |= SelectionRecord::HasExecution;
    runner.archive.mark_expansion(base, new_front || pool_improvement);
    bool reset_stagnation = new_front || pool_improvement;
    if (reward_based_reset) {
      reset_stagnation = runner.best_feasible &&
                         (!best_before || runner.best_feasible->evaluation->reward() > *best_before);
    }
    stagnation = reset_stagnation ? 0 : stagnation + 1;
    if (runner.config.max_cpu_seconds) {
      selection.stagnation_reset = reset_stagnation;
      selection.flags |= SelectionRecord::HasStagnation;
    }
    if (runner.record_mode != RecordMode::Full) runner.recorder.tally(selection, runner.config.ruin_recreate_enabled);
    runner.active_base.reset();
    runner.active_base_source.reset();
    runner.record_archive_objectives(iteration + 1);
    runner.record_metrics(iteration + 1);
  }
}

}  // namespace topcc
