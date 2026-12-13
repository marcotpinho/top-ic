#include "budget_repair.hpp"

#include <stdexcept>
#include <unordered_map>

#include "budget_communication.hpp"
#include "edit_helpers.hpp"
#include "motion.hpp"
#include "profiling.hpp"
#include "routing.hpp"
#include "scheduling.hpp"

namespace topcc {

namespace {

std::vector<double> slice(const std::vector<double>& v, long lo, long hi) {  // v[lo:hi], lo >= 0
  long n = static_cast<long>(v.size());
  if (hi > n) hi = n;
  if (lo > n) lo = n;
  if (hi < lo) hi = lo;
  return std::vector<double>(v.begin() + lo, v.begin() + hi);
}

double slice_sum(const std::vector<double>& v, long lo, long hi) { return py_sum(slice(v, lo, hi)); }

// tuple(tuple((time, time) for time in accumulate(durations, initial=0.0)) for durations in rows)
VisitTimes degenerate_timing(const std::vector<std::vector<double>>& rows) {
  VisitTimes out;
  out.reserve(rows.size());
  for (const auto& durations : rows) {
    std::vector<std::pair<double, double>> row;
    row.reserve(durations.size() + 1);
    double t = 0.0;
    row.emplace_back(t, t);
    for (double d : durations) {
      t = t + d;
      row.emplace_back(t, t);
    }
    out.push_back(std::move(row));
  }
  return out;
}

bool lexicographic_less(const DropChoice& a, const DropChoice& b) {
  if (a.ratio != b.ratio) return a.ratio < b.ratio;
  if (a.reward_lost != b.reward_lost) return a.reward_lost < b.reward_lost;
  if (a.neg_resource_saved != b.neg_resource_saved) return a.neg_resource_saved < b.neg_resource_saved;
  if (a.agent != b.agent) return a.agent < b.agent;
  if (a.visit_index != b.visit_index) return a.visit_index < b.visit_index;
  if (a.candidate.key == b.candidate.key) return false;
  throw std::logic_error("min(choices) reached Solution comparison (Python would raise TypeError)");
}

}  // namespace

RoutePreview preview_solution(Runner& runner, const Solution& solution) {
  ScopedTimer timer(runner.profile.budget_precheck_seconds);
  ScheduleResult sched = schedule(solution.r(), runner.problem);
  std::vector<double> completions;
  completions.reserve(sched.timing.size());
  for (const auto& route : sched.timing) completions.push_back(route.back().first);
  std::vector<double> usage = runner.problem.budget_usage(solution.r(), completions);
  return RoutePreview{std::move(completions), std::move(sched.durations), std::move(usage)};
}

RoutePreview preview_removal(Runner& runner, const RoutePreview& current, const Solution& candidate, int agent,
                             int index) {
  ScopedTimer timer(runner.profile.budget_precheck_seconds);
  const std::vector<double>& old = current.connection_times[agent];
  const Route& route = candidate.r()[agent];
  int first = std::max(0, index - 2);
  int last = std::min(index, static_cast<int>(route.size()) - 2);
  std::vector<double> changed;
  for (int edge = first; edge <= last; ++edge)
    changed.push_back(connect(State{route[edge].position, route[edge].velocity},
                              State{route[edge + 1].position, route[edge + 1].velocity},
                              runner.problem.limits[agent])
                          ->duration);
  std::vector<double> durations = slice(old, 0, first);
  durations.insert(durations.end(), changed.begin(), changed.end());
  std::vector<double> tail = slice(old, index + 2, static_cast<long>(old.size()));
  durations.insert(durations.end(), tail.begin(), tail.end());
  double completion = py_sum(durations);
  std::vector<double> completions = current.completion_times;
  completions[agent] = completion;
  std::vector<double> resources = runner.problem.budget_usage(candidate.r(), completions);
  RoutePreview out;
  out.completion_times = std::move(completions);
  out.connection_times = current.connection_times;
  out.connection_times[agent] = std::move(durations);
  out.resource_values = std::move(resources);
  return out;
}

std::vector<DropChoice> drop_choices(Runner& runner, const Solution& solution, const RoutePreview& current,
                                     const std::string& kind) {
  std::vector<DropChoice> choices;
  const Kind want = kind == "FREE" ? Kind::Free : Kind::Task;
  std::unordered_map<std::string, long long> task_counts;
  for (const auto& route : solution.r())
    for (const auto& visit : route)
      if (visit.kind == Kind::Task) ++task_counts[visit.task_id];
  std::unordered_map<std::string, double> rewards;
  for (const auto& task : runner.problem.tasks) rewards[task.id] = task.reward;
  std::optional<std::vector<TrajectoryPtr>> trajectories;
  const Routes& routes = solution.r();
  for (int agent = 0; agent < static_cast<int>(routes.size()); ++agent) {
    const Route& route = routes[agent];
    double budget = runner.problem.budget_limits()[agent];
    if (current.resource_values[agent] <= budget + runner.config.budget_tolerance) continue;
    for (int visit_index = 1; visit_index + 1 < static_cast<int>(route.size()); ++visit_index) {
      if (runner.exhausted()) return choices;
      // Python rebinds `visit` inside the velocity-alignment loop below and reads it again for reward_lost.
      const Visit* visit = &route[visit_index];
      Visit shadow;
      if (visit->kind != want) continue;
      Route candidate_route;
      candidate_route.reserve(route.size() - 1);
      candidate_route.insert(candidate_route.end(), route.begin(), route.begin() + visit_index);
      candidate_route.insert(candidate_route.end(), route.begin() + visit_index + 1, route.end());
      Solution candidate = port::edited(solution, agent, std::move(candidate_route));
      if (runner.config.structural_decoder) {
        candidate = decode_structural(candidate, runner.problem).with_impact(nullptr);
      } else if (runner.config.optimize_velocities) {
        Route aligned = candidate.r()[agent];
        for (int neighbor : {visit_index - 1, visit_index}) {
          if (0 < neighbor && neighbor < static_cast<int>(aligned.size()) - 1) {
            shadow = aligned[neighbor];
            visit = &shadow;
            Vec2 velocity = geometric_velocity(aligned, neighbor, runner.problem.limits[agent],
                                               speed_fraction(shadow.velocity, runner.problem.limits[agent]));
            if (velocity != shadow.velocity) {
              Visit replaced = shadow;
              replaced.velocity = velocity;
              replaced.validate();
              aligned[neighbor] = std::move(replaced);
            }
          }
        }
        Routes new_routes = candidate.r();
        new_routes[agent] = std::move(aligned);
        candidate = Solution(std::move(new_routes));
      }
      std::optional<RoutePreview> preview;
      try {
        preview = preview_removal(runner, current, candidate, agent, visit_index);
      } catch (const ValueError&) {
        preview.reset();
      } catch (...) {
        runner.counts.inc("budget_repair_probes");
        throw;
      }
      runner.counts.inc("budget_repair_probes");
      if (!preview) continue;
      double resource_saved = current.resource_values[agent] - preview->resource_values[agent];
      if (resource_saved <= runner.config.budget_tolerance) continue;
      if (kind == "FREE") {
        runner.counts.inc("budget_free_contact_checks");
        bool preserves;
        try {
          ScopedTimer timer(runner.profile.budget_contact_check_seconds);
          if (!trajectories) {
            VisitTimes timing = degenerate_timing(current.connection_times);
            trajectories = runner.evaluator.build_trajectories(solution, timing).first;
          }
          VisitTimes candidate_timing = degenerate_timing(preview->connection_times);
          std::vector<TrajectoryPtr> candidate_trajectories =
              runner.evaluator.build_trajectories(candidate, candidate_timing).first;
          long first = std::max(0, visit_index - 2);
          long last = std::min(visit_index + 1, static_cast<int>(route.size()) - 2);
          long new_last = std::min(visit_index, static_cast<int>(candidate.r()[agent].size()) - 2);
          preserves = preserves_local_contacts(
              runner, *trajectories, candidate_trajectories, agent,
              slice_sum(current.connection_times[agent], 0, first),
              slice_sum(current.connection_times[agent], 0, last + 1),
              slice_sum(preview->connection_times[agent], 0, first),
              slice_sum(preview->connection_times[agent], 0, new_last + 1));
        } catch (const ValueError&) {
          preserves = false;
        }
        if (!preserves) {
          runner.counts.inc("budget_free_contact_rejections");
          continue;
        }
      }
      double reward_lost = 0.0;
      if (visit->kind == Kind::Task) {
        auto it = task_counts.find(visit->task_id);
        if (it != task_counts.end() && it->second == 1) {
          auto r = rewards.find(visit->task_id);
          if (r == rewards.end()) throw std::out_of_range("KeyError: " + visit->task_id);
          reward_lost = r->second;
        }
      }
      double ratio = reward_lost / resource_saved;
      choices.push_back(DropChoice{ratio, reward_lost, -resource_saved, agent, visit_index, std::move(candidate),
                                   std::move(*preview)});
    }
  }
  return choices;
}

std::pair<std::optional<Solution>, Json> repair_over_budget(Runner& runner, const Solution& solution,
                                                            const RoutePreview& preview) {
  Solution current_solution = solution;
  RoutePreview current = preview;
  std::vector<std::string> dropped, free_dropped;
  double total_reward_lost = 0.0;
  bool within_budgets;
  {
    ScopedTimer timer(runner.profile.budget_repair_seconds);
    auto over_budget = [&](const RoutePreview& p) {
      for (std::size_t i = 0; i < p.resource_values.size() && i < runner.problem.budget_limits().size(); ++i)
        if (p.resource_values[i] > runner.problem.budget_limits()[i] + runner.config.budget_tolerance) return true;
      return false;
    };
    for (const char* kind : {"FREE", "TASK"}) {
      while (over_budget(current)) {
        if (runner.exhausted()) break;
        std::vector<DropChoice> choices = drop_choices(runner, current_solution, current, kind);
        if (choices.empty()) break;
        std::size_t best = 0;
        for (std::size_t i = 1; i < choices.size(); ++i)
          if (lexicographic_less(choices[i], choices[best])) best = i;
        DropChoice& chosen = choices[best];
        const Visit& visit = current_solution.r()[chosen.agent][chosen.visit_index];
        if (visit.kind == Kind::Task) dropped.push_back(visit.task_id);
        else free_dropped.push_back(visit.id);
        total_reward_lost += chosen.reward_lost;
        Solution next_solution = std::move(chosen.candidate);
        RoutePreview next = std::move(chosen.preview);
        current_solution = std::move(next_solution);
        current = std::move(next);
      }
    }
    within_budgets = !over_budget(current);
  }
  Json record = Json::object();
  auto list = [](const std::vector<double>& v) {
    Json a = Json::array();
    for (double x : v) a.push_back(x);
    return a;
  };
  auto strings = [](const std::vector<std::string>& v) {
    Json a = Json::array();
    for (const auto& x : v) a.push_back(x);
    return a;
  };
  record.set("free_removal_policy", "local_contact_preservation");
  record.set("initial_completion_times", list(preview.completion_times));
  record.set("final_completion_times", list(current.completion_times));
  record.set("tasks_dropped", strings(dropped));
  record.set("free_waypoints_dropped", strings(free_dropped));
  record.set("team_reward_lost", total_reward_lost);
  record.set("within_budgets", within_budgets);
  if (within_budgets) return {std::move(current_solution), std::move(record)};
  return {std::nullopt, std::move(record)};
}

}  // namespace topcc
