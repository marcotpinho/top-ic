#include "harness.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <iostream>
#include <limits>
#include <set>
#include <stdexcept>
#include <sys/time.h>
#include <tuple>

#include "evaluator.hpp"
#include "geometry.hpp"
#include "operators.hpp"
#include "result_writer.hpp"
#include "runner.hpp"
#include "stop.hpp"

namespace top_icc::cc {

namespace {

constexpr long long kInternalMaxIterations = 1000000000LL;

Json json_doubles(const std::vector<double>& v) {
  Json a = Json::array();
  for (double d : v) a.push_back(Json(d));
  return a;
}

Json json_ints(const std::vector<int>& v) {
  Json a = Json::array();
  for (int i : v) a.push_back(Json(i));
  return a;
}

std::string iso_utc_now() {
  timeval tv{};
  gettimeofday(&tv, nullptr);
  std::tm tm{};
  time_t secs = tv.tv_sec;
  gmtime_r(&secs, &tm);
  char buf[64];
  std::strftime(buf, sizeof buf, "%Y-%m-%dT%H:%M:%S", &tm);
  char frac[16];
  std::snprintf(frac, sizeof frac, ".%06d+00:00", static_cast<int>(tv.tv_usec));
  return std::string(buf) + frac;
}

// _convoy_seed: greedy cheapest-insertion route copied by every agent.
Solution convoy_seed(const Instance& inst) {
  const Environment& env = inst.env;
  const ProblemContext& ctx = inst.ctx;
  const int tasks = env.tasks;
  std::vector<int> route;
  double route_length = env.d(ctx.begin, ctx.end);
  double budget = *std::min_element(ctx.budget.begin(), ctx.budget.end());
  std::vector<int> remaining;
  for (int t = 0; t < tasks; ++t) remaining.push_back(t);
  while (!remaining.empty()) {
    using Choice = std::tuple<double, double, double, int, int, double>;
    bool any = false;
    Choice best{};
    for (int task : remaining) {
      for (std::size_t index = 0; index <= route.size(); ++index) {
        int previous = index == 0 ? ctx.begin : route[index - 1];
        int following = index == route.size() ? ctx.end : route[index];
        double increase = env.d(previous, task) + env.d(task, following) - env.d(previous, following);
        if (route_length + increase <= budget + 1e-9) {
          Choice c{env.rvalues[task] / std::max(increase, 1e-9), env.rvalues[task], -increase, task,
                   static_cast<int>(index), increase};
          if (!any || best < c) best = c;
          any = true;
        }
      }
    }
    if (!any) break;
    int task = std::get<3>(best), index = std::get<4>(best);
    route.insert(route.begin() + index, task);
    route_length += std::get<5>(best);
    remaining.erase(std::find(remaining.begin(), remaining.end(), task));
  }
  std::vector<double> paths(static_cast<std::size_t>(ctx.num_agents) * tasks, -1.0);
  for (int a = 0; a < ctx.num_agents; ++a)
    for (std::size_t order = 0; order < route.size(); ++order)
      paths[static_cast<std::size_t>(a) * tasks + route[order]] = static_cast<double>(order + 1);
  return Solution(&ctx, tasks, std::move(paths));
}

struct SnapshotRow {
  double time;
  std::vector<std::vector<double>> objectives;
  bool has_reward;
  double reward;
};

}  // namespace

Json Metrics::to_json() const {
  Json row = Json::object();
  row.set("score", json_doubles(score));
  Json p = Json::array();
  for (const auto& path : paths) p.push_back(json_ints(path));
  row.set("paths", std::move(p));
  row.set("visited_task_indices", json_ints(visited_task_indices));
  row.set("reward", Json(reward));
  row.set("path_lengths", json_doubles(path_lengths));
  row.set("completion_times", json_doubles(completion_times));
  row.set("mean_completion_time", Json(mean_completion_time));
  row.set("budget_valid", Json(budget_valid));
  row.set("constant_connected", Json(constant_connected));
  if (has_kinematic) row.set("kinematic_solution", kinematic_solution);
  return row;
}

Metrics compute_metrics(const Solution& solution, const Instance& inst, double radius) {
  const Environment& env = inst.env;
  std::vector<std::vector<int>> paths = solution.get_solution_paths();
  std::vector<Geometry> geometries;
  Metrics m;
  m.score = solution.score;
  std::set<int> visited;
  double completion_sum = 0.0;
  bool budget_valid = true;
  for (std::size_t a = 0; a < paths.size(); ++a) {
    geometries.push_back(path_geometry(paths[a], env, inst.speeds[a]));
    double length = geometries.back().length;
    m.path_lengths.push_back(length);
    double completion = length / inst.speeds[a];
    m.completion_times.push_back(completion);
    completion_sum += completion;
    if (!(length <= inst.budgets[a] + 1e-9)) budget_valid = false;
    std::vector<int> printed;
    for (int node : paths[a]) {
      if (node >= 0 && node < env.tasks) visited.insert(node);
      printed.push_back(env.python_index(node));
    }
    m.paths.push_back(std::move(printed));
  }
  m.visited_task_indices.assign(visited.begin(), visited.end());
  double reward = 0.0;
  for (int t : m.visited_task_indices) reward += env.rvalues[static_cast<std::size_t>(t)];
  m.reward = reward;
  m.mean_completion_time = completion_sum / static_cast<double>(paths.size());
  m.budget_valid = budget_valid;
  m.constant_connected = constant_connectivity(geometries, radius);
  return m;
}

std::unique_ptr<Archive> Variant::make_archive(const Config& config) const {
  return std::make_unique<Archive>(config);
}

std::unique_ptr<EvaluatorBase> Variant::make_evaluator(const Instance& instance, const Options&) const {
  return std::make_unique<NativeEvaluator>(instance.env);
}

bool Variant::snapshot_feasible(const Solution& solution, const Instance& instance, const Options& options) const {
  Metrics m = compute_metrics(solution, instance, options.comm_range);
  return m.budget_valid && m.constant_connected;
}

int run_top_cc(const Options& opt, Variant& variant) {
  if (opt.comm_range <= 0) throw std::invalid_argument("Communication range must be positive");
  const std::filesystem::path out_dir = std::filesystem::absolute(opt.output_dir);
  std::filesystem::create_directories(out_dir);
  const std::string instance_path = std::filesystem::weakly_canonical(opt.instance).string();

  Rng rng(opt.seed);
  Instance inst = load_instance(instance_path, opt.speed);
  Config config;
  config.archive_size = opt.archive_size;
  config.algorithm = opt.algorithm;

  std::unique_ptr<Archive> archive = variant.make_archive(config);
  Neighborhood neighborhood(config.algorithm);
  std::unique_ptr<EvaluatorBase> evaluator = variant.make_evaluator(inst, opt);
  StopControl stop;
  evaluator->set_stop(&stop);

  std::vector<SnapshotRow> archive_history;
  double last_snapshot = 0.0;
  archive->after_update = [&](const Archive& a) {
    double now = steady_seconds();
    if (now - last_snapshot < 0.5) return;
    SnapshotRow row{now, {}, false, 0.0};
    for (const Solution& s : a.front) {
      if (!variant.snapshot_feasible(s, inst, opt)) continue;
      row.objectives.push_back(s.score);
      if (!row.has_reward || s.score[0] > row.reward) row.reward = s.score[0];
      row.has_reward = true;
    }
    archive_history.push_back(std::move(row));
    last_snapshot = now;
  };

  const long long max_iterations = opt.max_iterations >= 0 ? opt.max_iterations : kInternalMaxIterations;
  Runner runner(max_iterations, *archive, neighborhood, inst, *evaluator, rng, stop);

  if (opt.connected_convoy_seed) {
    std::vector<Solution> seed;
    seed.push_back(convoy_seed(inst));
    evaluator->evaluate(seed);
    archive->update_archive(seed);
  }

  const double started = steady_seconds();
  StopReason reason = StopReason::None;
  stop.arm(std::max(0.001, opt.max_seconds - opt.deadline_lead), opt.max_cpu_seconds, opt.max_evaluations);
  try {
    variant.before_search(inst, *evaluator, *archive);
    runner.run();
    if (runner.iteration_limit_reached() && opt.max_iterations >= 0) reason = StopReason::IterationLimit;
  } catch (const SearchStop& s) {
    reason = s.reason;
  }
  stop.disarm();
  const double elapsed = steady_seconds() - started;
  const std::string status = stop_status(reason);

  std::vector<Solution> saved;
  for (const Solution& s : archive->front) saved.push_back(s);
  for (const Solution& s : archive->dominated) saved.push_back(s);
  evaluator->evaluate(saved);

  std::vector<Metrics> rows;
  for (const Solution& s : saved) {
    Metrics m = compute_metrics(s, inst, opt.comm_range);
    variant.adjust_metrics(s, m, *evaluator);
    rows.push_back(std::move(m));
  }
  std::vector<const Metrics*> eligible;
  for (const Metrics& m : rows)
    if (m.budget_valid && m.constant_connected) eligible.push_back(&m);
  const Metrics* best = nullptr;
  for (const Metrics* m : eligible) {
    if (!best) {
      best = m;
      continue;
    }
    double km = variant.reward_only() ? 0.0 : m->mean_completion_time;
    double kb = variant.reward_only() ? 0.0 : best->mean_completion_time;
    if (std::make_pair(-m->reward, km) < std::make_pair(-best->reward, kb)) best = m;
  }
  Json best_json = best ? best->to_json() : Json();

  auto with_elapsed = [&](Json row, double time) {
    row.set("elapsed_seconds", Json(std::max(0.0, time - started)));
    return row;
  };
  Json anytime = Json::array();
  for (const HistoryRow& h : evaluator->history()) {
    Json row = Json::object();
    row.set("time", Json(h.time));
    row.set("reward", h.has_reward ? Json(h.reward) : Json());
    if (h.has_cv) row.set("cv", h.cv_finite ? Json(h.cv) : Json());
    anytime.push_back(with_elapsed(std::move(row), h.time));
  }
  Json snapshots = Json::array();
  for (const SnapshotRow& s : archive_history) {
    Json row = Json::object();
    row.set("time", Json(s.time));
    Json objs = Json::array();
    for (const auto& o : s.objectives) objs.push_back(json_doubles(o));
    row.set("objectives", std::move(objs));
    row.set("reward", s.has_reward ? Json(s.reward) : Json());
    snapshots.push_back(with_elapsed(std::move(row), s.time));
  }
  Json kinematic = Json::array();
  Json solutions = Json::array();
  long long budget_valid = 0;
  for (const Metrics& m : rows) {
    if (m.has_kinematic) kinematic.push_back(m.kinematic_solution);
    if (m.budget_valid) ++budget_valid;
    solutions.push_back(m.to_json());
  }

  Json stats = Json::object();
  stats.set("evaluations", Json(evaluator->evaluations()));
  stats.set("iterations", Json(static_cast<long long>(runner.log.size())));
  stats.set("complete_search_cycles", Json(runner.iterations_completed));
  stats.set("archive_updates_logged", Json(static_cast<long long>(runner.log.size())));
  stats.set("duplicate_routes_removed", Json(archive->duplicates_removed));
  stats.set("archive_size", Json(static_cast<long long>(rows.size())));
  stats.set("budget_valid", Json(budget_valid));
  stats.set("connected_budget_valid", Json(static_cast<long long>(eligible.size())));

  const char* revision = std::getenv("TOP_CC_REVISION");
  Json result = Json::object();
  result.set("kinematic_solutions", std::move(kinematic));
  result.set("anytime_history", std::move(anytime));
  result.set("archive_history", std::move(snapshots));
  result.set("schema_version", Json(1));
  result.set("algorithm", Json(variant.algorithm_name()));
  result.set("objective_mode", Json(variant.objective_mode()));
  result.set("matched_protocol", variant.matched_protocol());
  result.set("repository_revision", Json(std::string(revision && *revision ? revision : "unknown")));
  result.set("instance", Json(instance_path));
  result.set("status", Json(status));
  result.set("started_at", Json(iso_utc_now()));
  result.set("elapsed_seconds", Json(elapsed));
  result.set("seed", Json(static_cast<long long>(opt.seed)));
  result.set("max_seconds", Json(opt.max_seconds));
  result.set("speed", Json(opt.speed));
  result.set("distance_budgets", json_doubles(inst.budgets));
  result.set("communication_range", Json(opt.comm_range));
  result.set("connected_convoy_seed", Json(opt.connected_convoy_seed));
  result.set("deadline_lead", Json(opt.deadline_lead));
  result.set("statistics", stats);
  result.set("best_connected", best_json);
  result.set("solutions", std::move(solutions));
  result.set("implementation", Json("cpp"));
  result.set("cpu_seconds", Json(process_cpu_seconds()));

  const std::string text = result.dump(2);
  if (opt.compact_artifacts) write_gzip_atomic((out_dir / "result.json.gz").string(), text);
  else write_text_atomic((out_dir / "result.json").string(), text);

  Json log = Json::array();
  for (const NeighborhoodRow& r : runner.neighborhood_log) {
    Json row = Json::object();
    row.set("phase", Json(r.search ? "search" : "initialization"));
    if (r.search) row.set("iteration", Json(r.iteration));
    row.set("neighborhood_id", Json(r.neighborhood_id));
    row.set("candidates", Json(static_cast<long long>(r.candidates)));
    row.set("elapsed_seconds", Json(r.elapsed_seconds));
    log.push_back(std::move(row));
  }
  write_text_atomic((out_dir / "result_neighborhoods.json").string(), log.dump(2));

  Json summary = Json::object();
  summary.set("status", Json(status));
  summary.set("elapsed_seconds", Json(elapsed));
  summary.set("best_connected", best_json);
  summary.set("statistics", stats);
  std::cout << summary.dump(2) << std::endl;
  return 0;
}

}  // namespace top_icc::cc
