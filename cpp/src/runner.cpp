#include "runner.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <ctime>

#include "archive_updates.hpp"
#include "entity_json.hpp"
#include "hypervolume.hpp"
#include "routing.hpp"
#include "search_loop.hpp"
#include "seed_construction.hpp"
#include "statistics.hpp"

namespace topcc {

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
    Json record = Json::object();
    record.set("elapsed_seconds", Json(elapsed));
    record.set("exact_evaluations", Json(counts.geti("exact_evaluations")));
    record.set("evaluated_candidates", Json(counts.geti("evaluated")));
    record.set("reward", reward_json(*evaluation));
    record.set("mean_completion_time", Json(mean_time));
    record.set("maximum_route_length", Json(max_length));
    if (first_feasible.is_null()) first_feasible = record;
    double current[3] = {-reward, mean_time, max_length};
    bool better = true;
    if (best_feasible) {
      double best[3] = {-reward_of(*best_feasible), mean_completion(*best_feasible),
                        max_route_length(problem, *best_feasible)};
      better = tuple_less(current, best, 3);
    }
    if (better) {
      best_feasible = solution;
      std::string snapshot_id = snapshot_incumbent(solution, record);
      if (!first_feasible.is_null() && first_feasible.at("elapsed_seconds").as_double() == elapsed)
        first_feasible.set("route_snapshot_id", Json(snapshot_id));
      Json row = record;
      row.set("route_snapshot_id", Json(snapshot_id));
      best_feasible_history.push_back(std::move(row));
    }
  }
}

std::string Runner::snapshot_incumbent(const Solution& solution, const Json& record) {
  auto it = incumbent_snapshot_ids.find(solution.key);
  if (it != incumbent_snapshot_ids.end()) return it->second;
  char buf[32];
  std::snprintf(buf, sizeof buf, "incumbent-%06zu", incumbent_route_snapshots.size() + 1);
  std::string snapshot_id = buf;
  incumbent_snapshot_ids[solution.key] = snapshot_id;
  Json row = Json::object();
  row.set("snapshot_id", Json(snapshot_id));
  row.set("elapsed_seconds", record.at("elapsed_seconds"));
  row.set("exact_evaluations", record.at("exact_evaluations"));
  row.set("reward", record.at("reward"));
  row.set("mean_completion_time", record.at("mean_completion_time"));
  row.set("maximum_route_length", record.at("maximum_route_length"));
  row.set("routes", to_json(solution.r()));
  incumbent_route_snapshots.push_back(std::move(row));
  return snapshot_id;
}

void Runner::record_evaluation_event(const Solution& solution, double elapsed, bool within_runtime_limit) {
  const Evaluation& evaluation = *solution.evaluation;
  Json row = Json::object();
  row.set("elapsed_seconds", Json(elapsed));
  row.set("within_runtime_limit", Json(within_runtime_limit));
  row.set("exact_evaluations", Json(counts.geti("exact_evaluations")));
  row.set("evaluated_candidates", Json(counts.geti("evaluated")));
  row.set("candidate_reward", evaluation.valid ? reward_json(evaluation) : Json());
  row.set("candidate_feasible", Json(evaluation.valid && evaluation.comm_violation <= config.numerical_tolerance));
  row.set("archive_front_size", Json(static_cast<long long>(archive.front().size())));
  Json best;
  bool first = true;
  double best_value = 0.0;
  for (const Solution& item : archive.front()) {
    double r = item.evaluation->reward();
    if (first || r > best_value) {
      best_value = r;
      best = reward_json(*item.evaluation);
    }
    first = false;
  }
  row.set("archive_best_reward", best);
  evaluation_history.push_back(std::move(row));
  record_time_checkpoints();
}

void Runner::record_time_checkpoints(bool final, const std::string& status) {
  if (started <= 0) return;
  double elapsed = now() - started;
  while (next_time_checkpoint < N_TIME_CHECKPOINTS) {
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
    time_checkpoints.push_back(time_checkpoint(target, false, elapsed, kind, status));
  }
}

Json Runner::time_checkpoint(double target, bool target_is_int, double observed, const std::string& kind,
                             const std::string& status) {
  const Json* last_event = nullptr;
  for (const Json& row : evaluation_history)
    if (row.at("elapsed_seconds").as_double() <= target) last_event = &row;
  const Json* best = nullptr;
  for (const Json& row : best_feasible_history)
    if (row.at("elapsed_seconds").as_double() <= target) best = &row;
  const Json* first = (!first_feasible.is_null() && first_feasible.at("elapsed_seconds").as_double() <= target)
                          ? &first_feasible
                          : nullptr;
  Json o = Json::object();
  o.set("kind", Json(kind));
  o.set("status", status.empty() ? Json() : Json(status));
  o.set("target_elapsed_seconds",
        target_is_int ? Json(static_cast<long long>(target)) : Json(target));
  o.set("observed_elapsed_seconds", Json(observed));
  o.set("exact_evaluations", last_event ? last_event->at("exact_evaluations") : Json(0LL));
  o.set("evaluated_candidates", last_event ? last_event->at("evaluated_candidates") : Json(0LL));
  o.set("archive_front_size", last_event ? last_event->at("archive_front_size") : Json(0LL));
  o.set("archive_best_reward", last_event ? last_event->at("archive_best_reward") : Json());
  o.set("best_feasible_reward", best ? best->at("reward") : Json());
  o.set("best_feasible_elapsed_seconds", best ? best->at("elapsed_seconds") : Json());
  o.set("best_feasible_route_snapshot_id", best ? best->at("route_snapshot_id") : Json());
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
  time_checkpoints.push_back(time_checkpoint(0.0, false, 0.0, "initial"));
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
  Json vectors = Json::array();
  for (const Solution& solution : archive.front()) {
    if (solution.evaluation) {
      vectors.push_back(objectives_json(*solution.evaluation));
    }
  }
  double maximum = 0.0;
  Json maximum_json = Json(0.0);
  bool first = true;
  for (const Solution& s : archive.front()) {
    double r = s.evaluation->reward();
    if (first || r > maximum) {
      maximum = r;
      maximum_json = reward_json(*s.evaluation);
    }
    first = false;
  }
  Json row = Json::object();
  row.set("iteration", Json(iteration));
  row.set("elapsed_seconds", Json(now() - started));
  row.set("exact_evaluations", Json(counts.geti("exact_evaluations")));
  row.set("maximum_reward", maximum_json);
  row.set("objectives", std::move(vectors));
  row.set("hypervolume", Json(archive_hypervolume()));
  objective_history.push_back(std::move(row));
}

void Runner::record_metrics(long long iteration) {
  ScopedTimer timer(profile.recording_seconds);
  std::vector<double> pool_cvs;
  for (const Solution& item : archive.pool()) pool_cvs.push_back(item.evaluation->comm_violation);
  long long requests = counts.geti("cache_hits") + counts.geti("exact_evaluations");
  const auto& selections = archive.selection_history;
  long long pool_selections = 0;
  for (const Json& row : selections) pool_selections += row.at("source").as_string() == "pool";
  PoolDiagnostics diagnostics = archive.pareto_pool.diagnostics();
  const Json* last = selections.empty() ? nullptr : &selections.back();
  auto last_get = [&](const char* key) -> Json {
    const Json* v = last ? last->find(key) : nullptr;
    return v ? *v : Json();
  };
  Json row = Json::object();
  row.set("iteration", Json(iteration));
  row.set("elapsed_seconds", Json(now() - started));
  row.set("exact_evaluations", Json(counts.geti("exact_evaluations")));
  row.set("front_size", Json(static_cast<long long>(archive.front().size())));
  row.set("pool_size", Json(static_cast<long long>(archive.pool().size())));
  if (pool_cvs.empty()) {
    row.set("pool_min_cv", Json());
    row.set("pool_median_cv", Json());
  } else {
    double mn = pool_cvs[0];
    for (double v : pool_cvs)
      if (v < mn) mn = v;
    row.set("pool_min_cv", Json(mn));
    row.set("pool_median_cv", Json(py_median(pool_cvs)));
  }
  double mean_age = 0.0;
  if (!diagnostics.ages.empty()) {
    long long total = 0;
    for (long long a : diagnostics.ages) total += a;
    mean_age = static_cast<double>(total) / static_cast<double>(diagnostics.ages.size());
  }
  row.set("pool_mean_age", Json(mean_age));
  row.set("pool_age_discards", Json(diagnostics.age_discards));
  row.set("pool_capacity_discards", Json(diagnostics.capacity_discards));
  row.set("pool_dominance_discards", Json(diagnostics.dominance_discards));
  row.set("pool_base_fraction",
          Json(!selections.empty() ? static_cast<double>(pool_selections) / static_cast<double>(selections.size())
                                   : 0.0));
  row.set("rho_front", last_get("rho_front"));
  row.set("rho_pool", last_get("rho_pool"));
  row.set("nd_front_size", last_get("nd_front_size"));
  row.set("nd_pool_size", last_get("nd_pool_size"));
  row.set("cache_hit_rate",
          Json(requests ? static_cast<double>(counts.geti("cache_hits")) / static_cast<double>(requests) : 0.0));
  row.set("hypervolume", Json(archive_hypervolume()));
  double maximum = 0.0;
  Json maximum_json = Json(0.0);
  bool first = true;
  for (const Solution& s : archive.front()) {
    double r = s.evaluation->reward();
    if (first || r > maximum) {
      maximum = r;
      maximum_json = reward_json(*s.evaluation);
    }
    first = false;
  }
  row.set("maximum_reward", maximum_json);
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

}  // namespace topcc
