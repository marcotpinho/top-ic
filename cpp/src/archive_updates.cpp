#include "archive_updates.hpp"

#include <cmath>
#include <set>
#include <unordered_map>

#include "budget_repair.hpp"
#include "edit_helpers.hpp"
#include "profiling.hpp"
#include "routing.hpp"

namespace top_icc {

namespace {

bool is_initialization_family(const std::string& family) {
  return family == "initialization" || family == "construction" || family == "cooperative_seed" ||
         family == "density_seed" || family == "partition_seed";
}

void record_initialization(Runner& runner, const std::string& family, const Solution& solution,
                           const std::string& outcome) {
  if (!runner.keep_history() || !is_initialization_family(family)) return;
  ScopedTimer timer(runner.profile.recording_seconds);
  const Evaluation* evaluation = solution.evaluation.get();
  std::set<std::string> task_ids;
  for (const auto& route : solution.r())
    for (const auto& visit : route)
      if (visit.kind == Kind::Task) task_ids.insert(visit.task_id);
  std::vector<double> rewards;
  for (const auto& task : runner.problem.tasks)
    if (task_ids.count(task.id)) rewards.push_back(task.reward);
  // sum() of an empty generator is the int 0
  InitializationRow row;
  row.sequence = static_cast<long long>(runner.initialization_history.size()) + 1;
  row.elapsed_seconds = runner.now() - runner.started;
  row.family = family;
  row.exact_evaluations = runner.counts.geti("exact_evaluations");
  row.outcome = outcome;
  row.valid = evaluation ? evaluation->valid : false;
  // sum() of an empty generator is the int 0
  if (rewards.empty()) {
    row.declared_reward_kind = NumKind::IntZero;
  } else {
    row.declared_reward = py_sum(rewards);
  }
  if (evaluation) {
    double reward = evaluation->reward();
    if (std::isfinite(reward)) {
      row.evaluated_reward = reward;
      row.evaluated_reward_kind = NumKind::Double;
    }
    if (std::isfinite(evaluation->comm_violation)) {
      row.cv = evaluation->comm_violation;
      row.cv_kind = NumKind::Double;
    }
    bool finite = true;
    for (double v : evaluation->objectives) finite = finite && std::isfinite(v);
    if (finite) {
      if (evaluation->objectives.size() != 2) throw std::logic_error("objective vector must have two entries");
      row.has_objectives = true;
      row.objectives = {evaluation->objectives[0], evaluation->objectives[1]};
    }
  }
  row.reason = evaluation ? evaluation->reason : std::string();
  runner.initialization_history.push_back(std::move(row));
}

void record_acceptance(Runner& runner, Counter& row) {
  ScopedTimer timer(runner.profile.recording_seconds);
  runner.counts.inc("accepted");
  row.inc("accepted");
  row.inc("accepted_front");
  const auto& front = runner.archive.front();
  double reward = front.at(0).evaluation->reward();
  for (std::size_t i = 1; i < front.size(); ++i) {
    double r = front[i].evaluation->reward();
    if (r > reward) reward = r;
  }
  if (!runner.keep_history()) return;
  runner.history.push_back(
      AcceptedRow{runner.counts.geti("evaluated"), static_cast<long long>(front.size()), reward});
}

bool is_duplicate(Runner& runner, const Solution& solution, Counter& row) {
  ScopedTimer timer(runner.profile.duplicate_check_seconds);
  const std::uint64_t digest = key_hash64(solution.key);
  if (runner.seen.count(digest)) {
    runner.counts.inc("duplicate");
    runner.counts.inc("cache_hits");
    row.inc("cache_hits");
    return true;
  }
  runner.seen.insert(digest);
  return false;
}

std::optional<Solution> prepare_inner(Runner& runner, const Solution& input, const std::string& family,
                                      Counter& row, const Solution* parent) {
  Solution solution = input;
  {
    ScopedTimer timer(runner.profile.candidate_preparation_seconds);
    if (runner.config.structural_decoder) {
      solution = decode_structural(solution, runner.problem);
    } else if (runner.config.optimize_velocities) {
      solution = align_headings(solution, runner.problem);
    }
    if (!runner.config.free_moves_enabled) {
      for (const auto& route : solution.r())
        for (const auto& visit : route)
          if (visit.kind == Kind::Free) return std::nullopt;
    }
    if (!runner.config.optimize_velocities && !runner.config.structural_decoder && parent != nullptr) {
      std::unordered_map<std::string, Vec2> fixed_by_id;
      for (const auto& route : parent->r())
        for (const auto& visit : route) fixed_by_id[visit.id] = visit.velocity;
      for (const auto& route : solution.r())
        for (const auto& visit : route) {
          auto it = fixed_by_id.find(visit.id);
          if (it != fixed_by_id.end() && visit.velocity != it->second) return std::nullopt;
        }
    }
    if (runner.config.route_only) {
      std::set<std::string> unique;
      std::size_t total = 0;
      for (const auto& route : solution.r())
        for (const auto& visit : route)
          if (visit.kind == Kind::Task) {
            ++total;
            unique.insert(visit.task_id);
          }
      if (total != unique.size()) return std::nullopt;
    }
    if (parent != nullptr) solution = port::with_impact(*parent, solution);
    runner.counts.inc("generated");
    row.inc("generated");
    if (runner.active_base) {
      const Routes& cand = solution.r();
      const Routes& base = runner.active_base->r();
      std::size_t n = std::min(cand.size(), base.size());
      for (std::size_t agent = 0; agent < n; ++agent)
        if (!port::route_equal(cand[agent], base[agent])) row.inc("agent_" + std::to_string(agent) + "_candidates");
    }
  }
  if (is_duplicate(runner, solution, row)) {
    record_initialization(runner, family, solution, "duplicate");
    return std::nullopt;
  }
  return solution;
}

Solution evaluate_inner(Runner& runner, const Solution& candidate, Counter& row, const Solution* parent) {
  long long misses_before = runner.evaluator.cache_misses;
  long long hits_before = runner.evaluator.cache_hits;
  double oracle_before = runner.evaluator.incremental_metrics.get("oracle_seconds");
  Solution scored;
  {
    ScopedTimer timer(runner.profile.evaluator_seconds);
    scored = runner.evaluator.evaluate(candidate, parent);
  }
  runner.profile.oracle_seconds += runner.evaluator.incremental_metrics.get("oracle_seconds") - oracle_before;
  {
    ScopedTimer timer(runner.profile.candidate_counters_seconds);
    runner.counts.inc("evaluated");
    row.inc("evaluated");
    long long exact = runner.evaluator.cache_misses - misses_before;
    long long cache_hits = runner.evaluator.cache_hits - hits_before;
    runner.counts.inc("exact_evaluations", exact);
    runner.counts.inc("cache_hits", cache_hits);
    row.inc("exact_evaluations", exact);
    row.inc("cache_hits", cache_hits);
  }
  return scored;
}

// Returns (candidate or nullopt, repair_row or nullptr).
std::pair<std::optional<Solution>, Counter*> repair_candidate(Runner& runner, const Solution& candidate,
                                                              const std::string& family, Counter& row) {
  RoutePreview preview;
  try {
    preview = preview_solution(runner, candidate);
  } catch (const ValueError& exc) {
    runner.counts.inc("invalid");
    row.inc("invalid");
    row.inc(std::string("invalid_reason:") + exc.what());
    record_initialization(runner, family, candidate, "invalid");
    return {std::nullopt, nullptr};
  }
  if (runner.evaluator.check_budgets(preview.completion_times, &candidate)) return {candidate, nullptr};
  runner.counts.inc("invalid");
  row.inc("invalid");
  row.inc("invalid_reason:Individual flight-time budget exceeded");
  long long preview_count = runner.counts.geti("budget_repair_probes");
  auto [repaired, repair_record] = repair_over_budget(runner, candidate, preview);
  repair_record.source_family = family;
  Counter& repair_row = runner.by_family["budget_repair_drop"];
  long long tasks_dropped = static_cast<long long>(repair_record.tasks_dropped.size());
  long long free_dropped = static_cast<long long>(repair_record.free_waypoints_dropped.size());
  if (runner.keep_history()) runner.budget_repairs.push_back(std::move(repair_record));
  repair_row.inc("generated", runner.counts.geti("budget_repair_probes") - preview_count);
  repair_row.inc("dropped_tasks", tasks_dropped);
  repair_row.inc("dropped_free_waypoints", free_dropped);
  if (!repaired || runner.exhausted()) {
    record_initialization(runner, family, candidate, "budget_repair_failed");
    return {std::nullopt, &repair_row};
  }
  if (is_duplicate(runner, *repaired, repair_row)) {
    record_initialization(runner, family, *repaired, "duplicate_after_repair");
    return {std::nullopt, &repair_row};
  }
  return {std::move(repaired), &repair_row};
}

Solution update_archives(Runner& runner, const Solution& scored, const std::string& family, Counter& row,
                         Counter* repair_row) {
  runner.counts.inc("valid");
  Counter& acceptance_row = repair_row ? *repair_row : row;
  acceptance_row.inc("valid");
  bool was_pool_base = runner.active_base_source && *runner.active_base_source == "pool";
  bool retained;
  {
    ScopedTimer timer(runner.profile.archive_update_seconds);
    retained = runner.archive.add(scored);
  }
  if (retained) {
    record_acceptance(runner, acceptance_row);
    record_initialization(runner, family, scored, "front");
    if (was_pool_base) {
      runner.counts.inc("pool_to_front");
      if (family == "communication_repair") runner.counts.inc("pool_to_front_from_repair");
    }
  } else if (runner.archive.last_addition.pool) {
    runner.counts.inc("accepted_pool");
    acceptance_row.inc("accepted_pool");
    record_initialization(runner, family, scored, "pool");
  } else {
    record_initialization(runner, family, scored, "discarded");
  }
  return scored;
}

}  // namespace

std::optional<PreparedCandidate> prepare_candidate(Runner& runner, const Solution& solution,
                                                   const std::string& family, const Solution* parent) {
  if (runner.exhausted()) return std::nullopt;
  Counter& row = runner.by_family[family];
  std::optional<Solution> candidate = prepare_inner(runner, solution, family, row, parent);
  if (!candidate) return std::nullopt;
  auto [repaired, repair_row] = repair_candidate(runner, *candidate, family, row);
  if (!repaired || runner.exhausted()) return std::nullopt;
  Solution result = std::move(*repaired);
  if (runner.config.structural_decoder) result = decode_structural(result, runner.problem);
  if (parent != nullptr) result = port::with_impact(*parent, result);
  return PreparedCandidate{std::move(result), &row, repair_row};
}

std::optional<Solution> integrate_candidate(Runner& runner, const Solution& scored, const std::string& family,
                                            Counter& row, Counter* repair_row) {
  Counter& evaluation_row = repair_row ? *repair_row : row;
  double elapsed = runner.now() - runner.started;
  if (elapsed > runner.config.max_seconds || runner.cpu_exhausted()) {
    runner.record_evaluation_event(scored, elapsed, false);
    return std::nullopt;
  }
  runner.observe_solution(scored, elapsed);
  if (!scored.evaluation->valid) {
    runner.record_evaluation_event(scored, elapsed);
    runner.counts.inc("invalid");
    evaluation_row.inc("invalid");
    std::string reason = scored.evaluation->reason.empty() ? scored.evaluation->validation_status
                                                           : scored.evaluation->reason;
    evaluation_row.inc("invalid_reason:" + reason);
    record_initialization(runner, family, scored, "invalid");
    return std::nullopt;
  }
  Solution retained = update_archives(runner, scored, family, row, repair_row);
  runner.record_evaluation_event(scored, elapsed);
  return retained;
}

std::optional<Solution> evaluate_candidate(Runner& runner, const Solution& solution, const std::string& family,
                                           const Solution* parent) {
  std::optional<PreparedCandidate> prepared = prepare_candidate(runner, solution, family, parent);
  if (!prepared) return std::nullopt;
  Counter& evaluation_row = prepared->repair_row ? *prepared->repair_row : *prepared->row;
  Solution scored = evaluate_inner(runner, prepared->candidate, evaluation_row, parent);
  return integrate_candidate(runner, scored, family, *prepared->row, prepared->repair_row);
}

}  // namespace top_icc
