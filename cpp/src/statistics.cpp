#include "statistics.hpp"

#include <algorithm>
#include <ctime>

namespace top_icc {

namespace {

Json jarr(const std::vector<Json>& rows) {
  Json a = Json::array();
  for (const Json& r : rows) a.push_back(r);
  return a;
}

Json counter_dict(const Counter& c) { return c.to_json(); }

double process_cpu_seconds() {
  timespec ts;
  clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &ts);
  return static_cast<double>(ts.tv_sec) + static_cast<double>(ts.tv_nsec) * 1e-9;
}

double counter_get(const Counter& c, const char* key) { return c.get(key); }

}  // namespace

bool reward_is_int_zero(const Evaluation& ev) {
  if (ev.objectives.empty() || ev.objectives[0] != 0.0) return false;
  for (const auto& tasks : ev.reached_tasks)
    if (!tasks.empty()) return false;
  return true;
}

Json reward_json(const Evaluation& ev) { return reward_is_int_zero(ev) ? Json(0LL) : Json(ev.reward()); }

Json objectives_json(const Evaluation& ev) {
  Json a = Json::array();
  for (std::size_t i = 0; i < ev.objectives.size(); ++i)
    a.push_back(i == 0 && reward_is_int_zero(ev) ? Json(0LL) : Json(ev.objectives[i]));
  return a;
}

double py_median(std::vector<double> data) {
  if (data.empty()) throw ValueError("no median for empty data");
  std::stable_sort(data.begin(), data.end());
  std::size_t n = data.size();
  std::size_t i = n / 2;
  if (n % 2 == 1) return data[i];
  return (data[i - 1] + data[i]) / 2;
}

double mean_task_jaccard(const Runner& runner) { return mean_task_jaccard(runner.archive.front()); }

double mean_task_jaccard(const std::vector<Solution>& front) {
  std::vector<double> values;
  for (const Solution& solution : front) {
    const auto& reached = solution.evaluation->reached_tasks;
    std::vector<double> pair_values;
    for (std::size_t first = 0; first < reached.size(); ++first) {
      for (std::size_t second = first + 1; second < reached.size(); ++second) {
        std::size_t inter = 0;
        for (const auto& t : reached[first]) inter += reached[second].count(t);
        std::size_t uni = reached[first].size() + reached[second].size() - inter;
        pair_values.push_back(uni ? static_cast<double>(inter) / static_cast<double>(uni) : 0.0);
      }
    }
    if (!pair_values.empty())
      values.push_back(py_sum(pair_values) / static_cast<double>(pair_values.size()));
  }
  return !values.empty() ? py_sum(values) / static_cast<double>(values.size()) : 0.0;
}

RunResult finish(Runner& runner, const std::string& status) {
  runner.record_time_checkpoints(true, status);
  Json statistics = runner.counts.to_json();
  if (runner.config.max_cpu_seconds)
    statistics.set("search_cpu_seconds", Json(process_cpu_seconds() - runner.cpu_started));

  long long front_entries = 0;
  for (const std::string& name : runner.by_family.keys())
    front_entries += runner.by_family.at(name).has("accepted_front") ? runner.by_family.at(name).geti("accepted_front") : 0;

  const auto& front = runner.archive.front();
  double maximum_reward = 0.0;
  Json maximum_reward_json = Json(0.0);
  bool first = true;
  for (const Solution& s : front) {
    double r = s.evaluation->reward();
    if (first || r > maximum_reward) {
      maximum_reward = r;
      maximum_reward_json = reward_json(*s.evaluation);
    }
    first = false;
  }
  std::optional<double> minimum_time;
  for (const Solution& s : front) {
    if (s.evaluation->reward() == maximum_reward) {
      double t = s.evaluation->objectives[1];
      if (!minimum_time || t < *minimum_time) minimum_time = t;
    }
  }

  Json incremental = runner.evaluator.incremental_metrics.to_json();
  const Counter& im = runner.evaluator.incremental_metrics;
  double rebuilt = im.has("connectors_rebuilt") ? im.get("connectors_rebuilt") : 0.0;
  incremental.set("estimated_connector_seconds_saved",
                  Json(rebuilt != 0.0
                           ? im.get("connectors_reused") * counter_get(im, "connector_reconstruction_seconds") / rebuilt
                           : 0.0));

  auto incremental_block = [&]() {
    Json inc = Json::object();
    inc.set("oracle_evaluations", Json(0LL));
    inc.set("oracle_divergences", Json(0LL));
    for (const std::string& k : incremental.keys()) inc.set(k, incremental.at(k));
    inc.set("divergences", jarr(runner.evaluator.incremental_divergences));
    return inc;
  };

  if (runner.record_mode == RecordMode::Minimal) {
    statistics.set("iterations", Json(runner.iterations));
    statistics.set("profiling", runner.profile.to_json());
    statistics.set("incremental_evaluation", incremental_block());
    RunResult minimal{runner.problem, runner.config, std::vector<Solution>(front.begin(), front.end()),
                      std::move(statistics), 0.0, status, {}, {}, runner.best_feasible, {}};
    minimal.elapsed_seconds = runner.now() - runner.started;
    minimal.minimal_core = runner.recorder.core(runner, status);
    return minimal;
  }

  auto scales = runner.hypervolume_scales();
  Json hv_scales = Json::object();
  hv_scales.set("total_task_reward", Json(scales.first));
  hv_scales.set("second_objective_reference", Json(scales.second));
  hv_scales.set("second_objective", Json(runner.config.objective_mode == "reward_length"
                                             ? "maximum_route_length"
                                             : "mean_completion_time_seconds"));
  if (runner.config.objective_mode != "reward_length") hv_scales.set("time_reference_seconds", Json(scales.second));

  Json operator_counts = Json::object();
  for (const std::string& name : runner.by_family.keys())
    operator_counts.set(name, counter_dict(runner.by_family.at(name)));

  Json effective_epsilon = Json::array();
  effective_epsilon.push_back(Json(runner.archive.epsilon.epsilon[0]));
  effective_epsilon.push_back(Json(runner.archive.epsilon.epsilon[1]));

  Json hv_ref = Json::array();
  hv_ref.push_back(Json(1.0));
  if (runner.config.objective_mode != "reward_only") hv_ref.push_back(Json(1.0));

  Json stats_src = Json::object();
  for (const auto& kv : runner.archive.selection_source_stats) stats_src.set(kv.first, kv.second.to_json());

  auto& selection = runner.archive.selection_history;
  long long pool_sel = 0, elite_sel = 0;
  for (const SelectionRecord& row : selection) {
    pool_sel += row.source == SelectionSource::Pool;
    elite_sel += row.source == SelectionSource::Elite;
  }
  const std::size_t selection_count = selection.size();
  if (runner.now() - runner.started >= runner.config.max_seconds) {
    const double limit = runner.config.max_seconds;
    auto past = [limit](const auto& row) { return !(row.elapsed_seconds <= limit); };
    auto& oh = runner.objective_history;
    auto& mh = runner.metrics_history;
    oh.erase(std::remove_if(oh.begin(), oh.end(), past), oh.end());
    mh.erase(std::remove_if(mh.begin(), mh.end(), past), mh.end());
  }
  long long exact = runner.counts.geti("exact_evaluations");

  statistics.set("iterations", Json(runner.iterations));
  statistics.set("operator_counts", std::move(operator_counts));
  statistics.set("effective_epsilon", std::move(effective_epsilon));
  statistics.set("epsilon_coarsenings", Json(runner.archive.epsilon.coarsenings));
  statistics.set("archive_hypervolume", Json(runner.archive_hypervolume()));
  statistics.set("hypervolume_reference_point", std::move(hv_ref));
  statistics.set("hypervolume_scales", std::move(hv_scales));
  statistics.set("neighborhood_hv_tau", Json(runner.config.neighborhood_hv_tau));
  statistics.set("neighborhood_max_passes", Json(static_cast<long long>(runner.config.neighborhood_max_passes)));
  statistics.set("accepted_history", rows_json(std::move(runner.history)));
  statistics.set("objective_history", rows_json(std::move(runner.objective_history)));
  statistics.set("metrics_history", rows_json(std::move(runner.metrics_history)));
  statistics.set("selection_history", rows_json(std::move(selection)));
  statistics.set("selection_source_stats", std::move(stats_src));
  statistics.set("communication_repair_history", rows_json(std::move(runner.repair_history)));
  statistics.set("initialization_history", rows_json(std::move(runner.initialization_history)));
  statistics.set("first_feasible", runner.first_feasible);
  statistics.set("best_feasible_history", rows_json(std::move(runner.best_feasible_history)));
  statistics.set("incumbent_route_snapshots", jarr(runner.incumbent_route_snapshots));
  statistics.set("evaluation_history", rows_json(std::move(runner.evaluation_history)));
  statistics.set("time_checkpoints", jarr(runner.time_checkpoints));
  {
    Json limits = Json::object();
    limits.set("max_seconds", Json(runner.config.max_seconds));
    limits.set("max_evaluations", Json(runner.config.max_evaluations));
    limits.set("elapsed_seconds", Json(runner.now() - runner.started));
    limits.set("exact_evaluations", Json(exact));
    statistics.set("stopping_limits", std::move(limits));
  }
  statistics.set("neighborhood_execution_count", Json(static_cast<long long>(runner.neighborhood.executions.size())));
  statistics.set("neighborhood_executions", rows_json(std::move(runner.neighborhood.executions)));
  statistics.set("budget_repairs", rows_json(std::move(runner.budget_repairs)));
  statistics.set("pool_size", Json(static_cast<long long>(runner.archive.pool().size())));
  statistics.set("pool", runner.archive.pareto_pool.diagnostics().to_json());
  statistics.set("pool_base_fraction",
                 Json(selection_count != 0 ? static_cast<double>(pool_sel) / static_cast<double>(selection_count) : 0.0));
  statistics.set("elite_base_fraction",
                 Json(selection_count != 0 ? static_cast<double>(elite_sel) / static_cast<double>(selection_count) : 0.0));
  statistics.set("evaluations_per_new_front_member",
                 front_entries ? Json(static_cast<double>(exact) / static_cast<double>(front_entries)) : Json());
  statistics.set("maximum_reward", maximum_reward_json);
  statistics.set("minimum_mean_time_at_maximum_reward", minimum_time ? Json(*minimum_time) : Json());
  statistics.set("mean_front_task_jaccard", Json(mean_task_jaccard(runner)));
  statistics.set("rng_seed", Json(runner.config.seed));
  statistics.set("profiling", runner.profile.to_json());
  statistics.set("incremental_evaluation", incremental_block());
  RunResult result{runner.problem, runner.config, std::vector<Solution>(front.begin(), front.end()),
                   std::move(statistics), 0.0, status, {}, {}, runner.best_feasible, {}};
  result.elapsed_seconds = runner.now() - runner.started;
  if (runner.record_mode == RecordMode::Check) result.minimal_core = runner.recorder.core(runner, status);
  return result;
}

}  // namespace top_icc
