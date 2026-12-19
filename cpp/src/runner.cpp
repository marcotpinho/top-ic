#include "runner.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <ctime>
#include <stdexcept>

#include "archive_updates.hpp"
#include "entity_json.hpp"
#include "hypervolume.hpp"
#include "routing.hpp"
#include "search_loop.hpp"
#include "seed_construction.hpp"
#include "statistics.hpp"

namespace top_icc {

namespace {

constexpr long long TIME_CHECKPOINTS[] = {1, 10, 30, 60, 120, 300, 600, 1800, 3600};
constexpr std::size_t N_TIME_CHECKPOINTS = sizeof(TIME_CHECKPOINTS) / sizeof(TIME_CHECKPOINTS[0]);

std::uint64_t seed_magnitude(long long seed) {
  return seed < 0 ? static_cast<std::uint64_t>(-(seed + 1)) + 1ULL : static_cast<std::uint64_t>(seed);
}

double reward_of(const Solution& s) { return s.evaluation->reward(); }

double mean_completion(const Solution& s) {
  const auto& c = s.evaluation->completion_times;
  return py_sum(c) / static_cast<double>(c.size());
}

double max_route_length(const Problem& problem, const Solution& s) {
  std::vector<double> lengths = problem.route_lengths(s.r());
  double best = 0.0;
  bool first = true;
  for (double v : lengths) {
    if (first || v > best) best = v;
    first = false;
  }
  return best;
}

// Python tuple `<` over floats.
bool tuple_less(const double* a, const double* b, int n) {
  for (int i = 0; i < n; ++i) {
    if (a[i] == b[i]) continue;
    return a[i] < b[i];
  }
  return false;
}

}  // namespace

Runner::Runner(Problem problem_, Config config_)
    : problem(std::move(problem_)),
      config(std::move(config_)),
      rng(seed_magnitude(config.seed)),
      evaluator(problem, config),
      neighborhood(problem, config, rng),
      profile(SearchProfile::for_neighborhoods(neighborhood.names)),
      archive(config, rng, &profile) {}

void Runner::set_record_mode(RecordMode mode) {
  record_mode = mode;
  const bool keep = mode != RecordMode::Minimal;
  archive.keep_selection_history = keep;
  neighborhood.keep_executions = keep;
  recorder.configure(config);
}

double Runner::now() const {
  return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

namespace {
double process_cpu_seconds() {
  timespec ts;
  clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &ts);
  return static_cast<double>(ts.tv_sec) + static_cast<double>(ts.tv_nsec) * 1e-9;
}
}  // namespace

bool Runner::cpu_exhausted(double fraction) const {
  return config.max_cpu_seconds.has_value() &&
         process_cpu_seconds() - cpu_started >= *config.max_cpu_seconds * fraction;
}

bool Runner::exhausted() const {
  return counts.geti("exact_evaluations") >= config.max_evaluations || now() - started >= config.max_seconds ||
         cpu_exhausted();
}

bool Runner::initialization_exhausted() const {
  double fraction = config.initialization_budget_fraction;
  return exhausted() || (static_cast<double>(counts.geti("exact_evaluations")) >=
                             static_cast<double>(config.max_evaluations) * fraction ||
                         now() - started >= config.max_seconds * fraction || cpu_exhausted(fraction));
}

std::optional<Solution> Runner::evaluate(const Solution& solution, const std::string& family, const Solution* parent) {
  std::optional<Solution> scored;
  {
    ScopedTimer timer(profile.evaluation_seconds);
    scored = evaluate_candidate(*this, solution, family, parent);
  }
  record_time_checkpoints();
  return scored;
}

std::vector<std::optional<Solution>> Runner::evaluate_batch(const std::vector<Solution>& candidates,
                                                            const std::string& family, const Solution& parent) {
  std::vector<std::optional<Solution>> scored;
  {
    ScopedTimer timer(profile.evaluation_seconds);
    for (const Solution& candidate : candidates) {
      if (exhausted()) break;
      scored.push_back(evaluate_candidate(*this, candidate, family, &parent));
    }
  }
  record_time_checkpoints();
  return scored;
}

void Runner::observe_solution(const Solution& solution, double elapsed) {
  const Evaluation* evaluation = solution.evaluation.get();
  if (elapsed <= config.max_seconds && evaluation != nullptr && evaluation->valid &&
      evaluation->comm_violation <= config.numerical_tolerance) {
    double reward = evaluation->reward();
    double mean_time = mean_completion(solution);
    double max_length = max_route_length(problem, solution);
    FeasibleRecord record;
    record.elapsed_seconds = elapsed;
    record.exact_evaluations = counts.geti("exact_evaluations");
    record.evaluated_candidates = counts.geti("evaluated");
    record.reward = reward;
    record.reward_kind = reward_is_int_zero(*evaluation) ? NumKind::IntZero : NumKind::Double;
    record.mean_completion_time = mean_time;
    record.maximum_route_length = max_length;
    const bool keep = keep_history();
    if (keep && first_feasible.is_null()) first_feasible = record.to_json();
    double current[3] = {-reward, mean_time, max_length};
    bool better = true;
    if (best_feasible) {
      double best[3] = {-reward_of(*best_feasible), mean_completion(*best_feasible),
                        max_route_length(problem, *best_feasible)};
      better = tuple_less(current, best, 3);
    }
    if (better) {
      best_feasible = solution;
      if (keep) {
        std::uint32_t snapshot_id = snapshot_incumbent(solution, record);
        if (!first_feasible.is_null() && first_feasible.at("elapsed_seconds").as_double() == elapsed)
          first_feasible.set("route_snapshot_id", Json(snapshot_label(snapshot_id)));
        record.snapshot_index = snapshot_id;
        best_feasible_history.push_back(record);
      }
    }
  }
}

std::uint32_t Runner::snapshot_incumbent(const Solution& solution, const FeasibleRecord& record) {
  auto it = incumbent_snapshot_ids.find(solution.key);
  if (it != incumbent_snapshot_ids.end()) return it->second;
  const std::uint32_t snapshot_id = static_cast<std::uint32_t>(incumbent_route_snapshots.size() + 1);
  incumbent_snapshot_ids[solution.key] = snapshot_id;
  Json row = Json::object();
  row.set("snapshot_id", Json(snapshot_label(snapshot_id)));
  row.set("elapsed_seconds", Json(record.elapsed_seconds));
  row.set("exact_evaluations", Json(record.exact_evaluations));
  row.set("reward", num_json(record.reward, record.reward_kind));
  row.set("mean_completion_time", Json(record.mean_completion_time));
  row.set("maximum_route_length", Json(record.maximum_route_length));
  row.set("routes", to_json(solution.r()));
  incumbent_route_snapshots.push_back(std::move(row));
  return snapshot_id;
}

void Runner::record_evaluation_event(const Solution& solution, double elapsed, bool within_runtime_limit) {
  if (!keep_history()) {
    record_time_checkpoints();
    return;
  }
  const Evaluation& evaluation = *solution.evaluation;
  EvaluationEvent row;
  row.elapsed_seconds = elapsed;
  row.within_runtime_limit = within_runtime_limit;
  row.exact_evaluations = counts.geti("exact_evaluations");
  row.evaluated_candidates = counts.geti("evaluated");
  if (evaluation.valid) {
    row.candidate_reward = evaluation.reward();
    row.candidate_reward_kind = reward_is_int_zero(evaluation) ? NumKind::IntZero : NumKind::Double;
  }
  row.candidate_feasible = evaluation.valid && evaluation.comm_violation <= config.numerical_tolerance;
  row.archive_front_size = static_cast<std::int32_t>(archive.front().size());
  bool first = true;
  double best_value = 0.0;
  for (const Solution& item : archive.front()) {
    double r = item.evaluation->reward();
    if (first || r > best_value) {
      best_value = r;
      row.archive_best_reward = r;
      row.archive_best_reward_kind = reward_is_int_zero(*item.evaluation) ? NumKind::IntZero : NumKind::Double;
    }
    first = false;
  }
  evaluation_history.push_back(row);
  record_time_checkpoints();
}

void Runner::record_time_checkpoints(bool final, const std::string& status) {
  if (started <= 0) return;
  if (!keep_history() && !final) return;
  double elapsed = now() - started;
  while (keep_history() && next_time_checkpoint < N_TIME_CHECKPOINTS) {
    double target = static_cast<double>(TIME_CHECKPOINTS[next_time_checkpoint]);
    if (target > config.max_seconds || target > elapsed) break;
    time_checkpoints.push_back(time_checkpoint(target, true, elapsed, "time"));
    ++next_time_checkpoint;
  }
  if (final) {
    std::string kind;
    double target;
    if (elapsed >= config.max_seconds) {
      kind = "runtime_limit";
      target = config.max_seconds;
    } else if (cpu_exhausted()) {
      kind = "cpu_limit";
      target = elapsed;
    } else if (counts.geti("exact_evaluations") >= config.max_evaluations) {
      kind = "evaluation_limit";
      target = elapsed;
    } else if (iterations >= config.max_iterations) {
      kind = "iteration_limit";
      target = elapsed;
    } else {
      kind = "natural_completion";
      target = elapsed;
    }
    recorder.set_final(kind, elapsed);
    if (keep_history()) time_checkpoints.push_back(time_checkpoint(target, false, elapsed, kind, status));
  }
}

Json Runner::time_checkpoint(double target, bool target_is_int, double observed, const std::string& kind,
                             const std::string& status) {
  const EvaluationEvent* last_event = nullptr;
  for (const EvaluationEvent& row : evaluation_history)
    if (row.elapsed_seconds <= target) last_event = &row;
  const FeasibleRecord* best = nullptr;
  for (const FeasibleRecord& row : best_feasible_history)
    if (row.elapsed_seconds <= target) best = &row;
  const Json* first = (!first_feasible.is_null() && first_feasible.at("elapsed_seconds").as_double() <= target)
                          ? &first_feasible
                          : nullptr;
  Json o = Json::object();
  o.set("kind", Json(kind));
  o.set("status", status.empty() ? Json() : Json(status));
  o.set("target_elapsed_seconds",
        target_is_int ? Json(static_cast<long long>(target)) : Json(target));
  o.set("observed_elapsed_seconds", Json(observed));
  o.set("exact_evaluations", Json(last_event ? last_event->exact_evaluations : 0LL));
  o.set("evaluated_candidates", Json(last_event ? last_event->evaluated_candidates : 0LL));
  o.set("archive_front_size", Json(last_event ? static_cast<long long>(last_event->archive_front_size) : 0LL));
  o.set("archive_best_reward",
        last_event ? num_json(last_event->archive_best_reward, last_event->archive_best_reward_kind) : Json());
  o.set("best_feasible_reward", best ? num_json(best->reward, best->reward_kind) : Json());
  o.set("best_feasible_elapsed_seconds", best ? Json(best->elapsed_seconds) : Json());
  o.set("best_feasible_route_snapshot_id", best ? Json(snapshot_label(best->snapshot_index)) : Json());
  o.set("first_feasible_elapsed_seconds", first ? first->at("elapsed_seconds") : Json());
  {
    const Json* id = first ? first->find("route_snapshot_id") : nullptr;
    o.set("first_feasible_route_snapshot_id", id ? *id : Json());
  }
  return o;
}

RunResult Runner::run() { return finish(*this, run_search()); }

std::string Runner::run_search() {
  if (config.max_cpu_seconds) cpu_started = process_cpu_seconds();
  started = now();
  if (keep_history()) time_checkpoints.push_back(time_checkpoint(0.0, false, 0.0, "initial"));
  std::optional<Solution> direct = evaluate(direct_solution(problem), "initialization");
  if (!direct) return "no_known_feasible_seed";
  density_seeds(*direct, problem, [&](Solution dense) {
    if (initialization_exhausted()) return false;
    evaluate(dense, "density_seed");
    return true;
  });
  partition_seeds(*direct, problem, rng, [&](Solution seed) {
    if (initialization_exhausted()) return false;
    evaluate(seed, "partition_seed");
    return true;
  });
  if (!config.route_only) {
    cooperative_seeds(*direct, problem, [&](Solution cooperative) {
      if (initialization_exhausted()) return false;
      evaluate(cooperative, "cooperative_seed");
      return true;
    });
  }
  construct_reward_seed(*this, *direct);
  record_archive_objectives(0);
  record_metrics(0);
  run_iterations(*this);
  return archive.front().empty() ? "no_physically_feasible_solution" : "ok";
}

void Runner::record_archive_objectives(long long iteration) {
  ScopedTimer timer(profile.recording_seconds);
  hypervolume_scales();
  ObjectiveRow row;
  for (const Solution& solution : archive.front()) {
    if (solution.evaluation) {
      const Evaluation& ev = *solution.evaluation;
      if (ev.objectives.size() != 2) throw std::logic_error("objective vector must have two entries");
      row.objectives.push_back(ObjectivePoint{ev.objectives[0], ev.objectives[1], reward_is_int_zero(ev)});
    }
  }
  double maximum = 0.0;
  bool first = true;
  for (const Solution& s : archive.front()) {
    double r = s.evaluation->reward();
    if (first || r > maximum) {
      maximum = r;
      row.maximum_reward = r;
      row.maximum_reward_kind = reward_is_int_zero(*s.evaluation) ? NumKind::IntZero : NumKind::Double;
    }
    first = false;
  }
  row.iteration = iteration;
  row.elapsed_seconds = now() - started;
  row.exact_evaluations = counts.geti("exact_evaluations");
  row.hypervolume = archive_hypervolume();
  if (record_mode != RecordMode::Full)
    recorder.row(row.elapsed_seconds, row.maximum_reward, row.maximum_reward_kind,
                 static_cast<long long>(row.objectives.size()), row.hypervolume);
  if (keep_history()) objective_history.push_back(std::move(row));
}

void Runner::record_metrics(long long iteration) {
  if (!keep_history()) return;
  ScopedTimer timer(profile.recording_seconds);
  std::vector<double> pool_cvs;
  for (const Solution& item : archive.pool()) pool_cvs.push_back(item.evaluation->comm_violation);
  long long requests = counts.geti("cache_hits") + counts.geti("exact_evaluations");
  const auto& selections = archive.selection_history;
  long long pool_selections = 0;
  for (const SelectionRecord& row : selections) pool_selections += row.source == SelectionSource::Pool;
  PoolDiagnostics diagnostics = archive.pareto_pool.diagnostics();
  const SelectionRecord* last = selections.empty() ? nullptr : &selections.back();
  MetricsRow row;
  row.iteration = iteration;
  row.elapsed_seconds = now() - started;
  row.exact_evaluations = counts.geti("exact_evaluations");
  row.front_size = static_cast<long long>(archive.front().size());
  row.pool_size = static_cast<long long>(archive.pool().size());
  if (!pool_cvs.empty()) {
    double mn = pool_cvs[0];
    for (double v : pool_cvs)
      if (v < mn) mn = v;
    row.pool_min_cv = mn;
    row.pool_median_cv = py_median(pool_cvs);
  }
  double mean_age = 0.0;
  if (!diagnostics.ages.empty()) {
    long long total = 0;
    for (long long a : diagnostics.ages) total += a;
    mean_age = static_cast<double>(total) / static_cast<double>(diagnostics.ages.size());
  }
  row.pool_mean_age = mean_age;
  row.pool_age_discards = diagnostics.age_discards;
  row.pool_capacity_discards = diagnostics.capacity_discards;
  row.pool_dominance_discards = diagnostics.dominance_discards;
  row.pool_base_fraction =
      !selections.empty() ? static_cast<double>(pool_selections) / static_cast<double>(selections.size()) : 0.0;
  if (last) {
    row.rho_front = last->rho_front;
    row.rho_pool = last->rho_pool;
    row.nd_front_size = last->nd_front_size;
    row.nd_pool_size = last->nd_pool_size;
  }
  row.cache_hit_rate =
      requests ? static_cast<double>(counts.geti("cache_hits")) / static_cast<double>(requests) : 0.0;
  row.hypervolume = archive_hypervolume();
  double maximum = 0.0;
  bool first = true;
  for (const Solution& s : archive.front()) {
    double r = s.evaluation->reward();
    if (first || r > maximum) {
      maximum = r;
      row.maximum_reward = r;
      row.maximum_reward_kind = reward_is_int_zero(*s.evaluation) ? NumKind::IntZero : NumKind::Double;
    }
    first = false;
  }
  metrics_history.push_back(std::move(row));
}

double Runner::archive_hypervolume() const {
  if (config.objective_mode == "reward_only") {
    double reward_scale = hypervolume_scales().first;
    double best = 0.0;
    bool first = true;
    for (const Solution& s : archive.front()) {
      double v = s.evaluation->reward() / reward_scale;
      if (first || v > best) best = v;
      first = false;
    }
    return best;
  }
  auto scales = hypervolume_scales();
  std::vector<std::array<double, 2>> points;
  for (const Solution& s : archive.front()) {
    if (!s.evaluation) continue;
    auto p = normalize_objectives(s.evaluation->objectives, scales);
    points.push_back({p.first, p.second});
  }
  return hypervolume_2d(points);
}

std::pair<double, double> Runner::hypervolume_scales() const {
  std::vector<double> rewards;
  for (const Task& task : problem.tasks) rewards.push_back(task.reward);
  double reward_scale = py_sum(rewards);
  if (reward_scale == 0.0) reward_scale = 1.0;
  const std::vector<double>& limits = problem.budget_limits();
  double mean_budget = py_sum(limits) / static_cast<double>(limits.size());
  double objective_scale;
  if (config.objective_mode == "reward_length") {
    objective_scale = problem.budget_unit == "distance" ? *std::max_element(limits.begin(), limits.end())
                                                         : mean_budget * HYPERVOLUME_REFERENCE_SPEED;
  } else {
    objective_scale = problem.budget_unit == "seconds" ? mean_budget : mean_budget / HYPERVOLUME_REFERENCE_SPEED;
  }
  if (objective_scale <= 0.0) throw ValueError("Hypervolume objective reference must be positive");
  return {reward_scale, objective_scale};
}

std::pair<double, double> Runner::normalize_objectives(const std::vector<double>& objectives,
                                                       std::pair<double, double> scales) const {
  double reward_scale = scales.first, time_scale = scales.second;
  double second = (config.objective_mode == "reward_length" && problem.budget_unit == "distance")
                      ? objectives[1] / time_scale
                      : normalize_objective(objectives[1], time_scale);
  return {(objectives[0] + reward_scale) / reward_scale, second};
}

}  // namespace top_icc
