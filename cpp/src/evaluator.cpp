#include "evaluator.hpp"

#include <algorithm>
#include <cstring>
#include <functional>
#include <limits>
#include <map>

#include "communication.hpp"
#include "connector_reconstruction.hpp"
#include "contact_index.hpp"
#include "contacts.hpp"
#include "motion.hpp"
#include "profiling.hpp"
#include "scheduling.hpp"

namespace top_icc {

namespace {

// ---- exact (==) comparison of evaluation entities, used by verify_incremental ----
bool eq(const MotionPiece& a, const MotionPiece& b) {
  return a.position == b.position && a.velocity == b.velocity && a.acceleration == b.acceleration &&
         a.duration == b.duration && a.start_time == b.start_time;
}
bool eq(const AgentTrajectory& a, const AgentTrajectory& b) {
  if (a.pieces.size() != b.pieces.size()) return false;
  for (std::size_t i = 0; i < a.pieces.size(); ++i)
    if (!eq(a.pieces[i], b.pieces[i])) return false;
  return a.completion_time == b.completion_time && a.start == b.start && a.end == b.end;
}
bool eq(const RouteTimeline& a, const RouteTimeline& b) {
  return a.connector_durations == b.connector_durations && a.connector_piece_ranges == b.connector_piece_ranges &&
         a.visit_times == b.visit_times && a.completion_time == b.completion_time;
}
bool eq(const PairContactIndex& a, const PairContactIndex& b) {
  if (a.intervals.size() != b.intervals.size()) return false;
  for (std::size_t i = 0; i < a.intervals.size(); ++i) {
    const auto &x = a.intervals[i], &y = b.intervals[i];
    if (x.id != y.id || x.agents != y.agents || x.start != y.start || x.end != y.end) return false;
  }
  return a.by_pair == b.by_pair && a.by_agent == b.by_agent;
}
bool eq(const CommunicationResult& a, const CommunicationResult& b) {
  if (a.peak_staleness != b.peak_staleness) return false;
  if (a.contacts.size() != b.contacts.size()) return false;
  for (std::size_t i = 0; i < a.contacts.size(); ++i) {
    const auto &x = a.contacts[i], &y = b.contacts[i];
    if (x.agents != y.agents || x.raw != y.raw || x.effective != y.effective) return false;
  }
  if (a.history != b.history || a.final_clock != b.final_clock) return false;
  if (a.bottleneck.has_value() != b.bottleneck.has_value()) return false;
  if (a.bottleneck) {
    const auto &x = *a.bottleneck, &y = *b.bottleneck;
    if (x.source != y.source || x.receiver != y.receiver || x.time != y.time || x.phase != y.phase) return false;
  }
  if (a.numerical_status != b.numerical_status || a.pair_peaks != b.pair_peaks ||
      a.integrated_excess != b.integrated_excess)
    return false;
  if ((a.index == nullptr) != (b.index == nullptr) || (a.index && !eq(*a.index, *b.index))) return false;
  if (a.checkpoints.size() != b.checkpoints.size()) return false;
  for (std::size_t i = 0; i < a.checkpoints.size(); ++i) {
    const auto &x = a.checkpoints[i], &y = b.checkpoints[i];
    if (x.time != y.time || x.clock != y.clock || x.active_edges != y.active_edges) return false;
  }
  if (a.relay_policy != b.relay_policy || a.indirect_clock_updates.size() != b.indirect_clock_updates.size())
    return false;
  for (std::size_t i = 0; i < a.indirect_clock_updates.size(); ++i) {
    const auto &x = a.indirect_clock_updates[i], &y = b.indirect_clock_updates[i];
    if (x.time != y.time || x.phase != y.phase || x.kind != y.kind || x.source != y.source ||
        x.receiver != y.receiver || x.hops != y.hops)
      return false;
  }
  return true;
}
template <class T>
bool eq_ptr(const std::shared_ptr<const T>& a, const std::shared_ptr<const T>& b) {
  if (!a || !b) return !a && !b;
  return eq(*a, *b);
}
template <class T>
bool eq_ptrs(const std::vector<std::shared_ptr<const T>>& a, const std::vector<std::shared_ptr<const T>>& b) {
  if (a.size() != b.size()) return false;
  for (std::size_t i = 0; i < a.size(); ++i)
    if (!eq_ptr(a[i], b[i])) return false;
  return true;
}

std::vector<std::string> differing_fields(const Evaluation& r, const Evaluation& o) {
  std::vector<std::string> d;
  auto chk = [&](const char* name, bool same) { if (!same) d.emplace_back(name); };
  chk("valid", r.valid == o.valid);
  chk("objectives", r.objectives == o.objectives);
  chk("completion_times", r.completion_times == o.completion_times);
  chk("reached_tasks", r.reached_tasks == o.reached_tasks);
  chk("trajectories", eq_ptrs(r.trajectories, o.trajectories));
  chk("reason", r.reason == o.reason);
  chk("peak_staleness", r.peak_staleness == o.peak_staleness);
  bool fv = r.first_visitors.size() == o.first_visitors.size();
  for (std::size_t i = 0; fv && i < r.first_visitors.size(); ++i) {
    const auto &x = r.first_visitors[i], &y = o.first_visitors[i];
    fv = x.task == y.task && x.agent == y.agent && x.time == y.time;
  }
  chk("first_visitors", fv);
  chk("motion_budget_valid", r.motion_budget_valid == o.motion_budget_valid);
  chk("comm_violation", r.comm_violation == o.comm_violation);
  chk("communication", eq_ptr(r.communication, o.communication));
  chk("visit_times", r.visit_times == o.visit_times);
  chk("validation_status", r.validation_status == o.validation_status);
  chk("timelines", eq_ptrs(r.timelines, o.timelines));
  bool vs = r.visit_slacks.size() == o.visit_slacks.size();
  for (std::size_t i = 0; vs && i < r.visit_slacks.size(); ++i) {
    const auto &x = r.visit_slacks[i], &y = o.visit_slacks[i];
    vs = x.agent == y.agent && x.budget_slack == y.budget_slack && x.by_visit == y.by_visit;
  }
  chk("visit_slacks", vs);
  chk("contact_index", eq_ptr(r.contact_index, o.contact_index));
  bool cw = r.contact_witnesses.size() == o.contact_witnesses.size();
  for (std::size_t i = 0; cw && i < r.contact_witnesses.size(); ++i) {
    const auto &x = r.contact_witnesses[i], &y = o.contact_witnesses[i];
    cw = x.contact_id == y.contact_id && x.time == y.time && x.distance_margin == y.distance_margin;
  }
  chk("contact_witnesses", cw);
  bool cs = r.contact_slacks.size() == o.contact_slacks.size();
  for (std::size_t i = 0; cs && i < r.contact_slacks.size(); ++i) {
    const auto &x = r.contact_slacks[i], &y = o.contact_slacks[i];
    cs = x.contact_id == y.contact_id && x.allowed_early_shift == y.allowed_early_shift &&
         x.allowed_late_shift == y.allowed_late_shift;
  }
  chk("contact_slacks", cs);
  return d;
}

bool same_route(const Route& a, const Route& b) {
  if (a.size() != b.size()) return false;
  for (std::size_t i = 0; i < a.size(); ++i) {
    const Visit &x = a[i], &y = b[i];
    if (x.kind != y.kind || x.position != y.position || x.velocity != y.velocity ||
        x.has_task_id != y.has_task_id || (x.has_task_id && x.task_id != y.task_id))
      return false;
  }
  return true;
}

void put_double(std::string& out, double v) {
  if (v == 0.0) v = 0.0;
  char b[8];
  std::memcpy(b, &v, 8);
  out.append(b, 8);
}

std::string route_cache_key(int agent, const Route& route) {
  std::string out;
  out.append(reinterpret_cast<const char*>(&agent), sizeof agent);
  for (const auto& v : route) {
    out.push_back(static_cast<char>(v.kind));
    put_double(out, v.position[0]);
    put_double(out, v.position[1]);
    put_double(out, v.velocity[0]);
    put_double(out, v.velocity[1]);
    if (v.has_task_id) {
      out.push_back('T');
      unsigned len = static_cast<unsigned>(v.task_id.size());
      out.append(reinterpret_cast<const char*>(&len), sizeof len);
      out += v.task_id;
    } else {
      out.push_back('N');
    }
  }
  return out;
}

}  // namespace

Evaluator::Evaluator(const Problem& problem, const Config& config)
    : cache_capacity(static_cast<std::size_t>(config.evaluation_cache_size)), problem_(problem), config_(config) {
  incremental_metrics.set_float("connector_reconstruction_seconds", 0.0);
}

Solution Evaluator::evaluate(const Solution& solution, const Solution* parent) {
  const std::string& key = solution.key;
  if (const EvaluationPtr* hit = cache.get(key)) {
    ++cache_hits;
    return solution.with_evaluation(*hit);
  }
  ++cache_misses;
  bool reusable = config_.incremental_evaluation && parent != nullptr && parent->evaluation != nullptr &&
                  parent->evaluation->valid && parent->routes->size() == solution.routes->size();
  EvaluationPtr result;
  if (reusable) {
    incremental_metrics.inc("incremental_evaluations");
    {
      ScopedTimer timer(incremental_metrics, "incremental_seconds");
      result = safe_evaluate(solution, parent);
    }
    if (config_.verify_incremental) {
      EvaluationPtr oracle;
      {
        ScopedTimer timer(incremental_metrics, "oracle_seconds");
        oracle = safe_evaluate(solution, nullptr);
      }
      incremental_metrics.inc("oracle_evaluations");
      std::vector<std::string> differences = differing_fields(*result, *oracle);
      if (!differences.empty()) {
        incremental_metrics.inc("oracle_divergences");
        incremental_metrics.inc("fallbacks");
        if (incremental_divergences.size() < 20) {
          Json d = Json::object();
          d.set("key", Json(std::to_string(std::hash<std::string>{}(key))));
          Json f = Json::array();
          for (const auto& n : differences) f.push_back(Json(n));
          d.set("fields", std::move(f));
          incremental_divergences.push_back(std::move(d));
        }
        result = oracle;
      }
    }
  } else {
    if (config_.incremental_evaluation) incremental_metrics.inc("fallbacks");
    result = safe_evaluate(solution, nullptr);
  }
  if (cache.size() >= cache_capacity && cache.size() > 0) {
    cache.pop_oldest();
    incremental_metrics.inc("evaluation_cache_evictions");
  }
  cache.put(key, result);
  return solution.with_evaluation(std::move(result));
}

EvaluationPtr Evaluator::safe_evaluate(const Solution& solution, const Solution* parent) {
  try {
    return std::make_shared<const Evaluation>(evaluate_impl(solution, parent));
  } catch (const ValueError& exc) {  // MotionError and ContactUncertain derive from ValueError
    auto e = std::make_shared<Evaluation>();
    e->valid = false;
    constexpr double inf = std::numeric_limits<double>::infinity();
    e->objectives = {inf, inf};
    e->reason = exc.what();
    e->validation_status = dynamic_cast<const ContactUncertain*>(&exc) ? "unresolved" : "invalid";
    return e;
  }
}

Evaluation Evaluator::evaluate_impl(const Solution& solution, const Solution* parent) {
  const Routes& routes = *solution.routes;
  std::set<int> reusable_agents;
  std::vector<TimingImpact> timing_impacts;
  std::vector<TrajectoryPtr> trajectories;
  VisitTimes visit_times;
  std::vector<std::shared_ptr<const RouteTimeline>> timelines;
  if (parent == nullptr) {
    Timing timing = schedule_solution(solution);
    Built b = build_all(solution, timing);
    trajectories = std::move(b.trajectories);
    visit_times = std::move(b.visit_times);
    timelines = std::move(b.timelines);
  } else {
    const Evaluation& pe = *parent->evaluation;
    for (std::size_t a = 0; a < routes.size(); ++a) {
      int agent = static_cast<int>(a);
      const Route& route = routes[a];
      if (same_route(route, (*parent->routes)[a])) {
        trajectories.push_back(pe.trajectories.at(a));
        visit_times.push_back(pe.visit_times.at(a));
        if (!pe.timelines.empty()) {
          timelines.push_back(pe.timelines.at(a));
        } else {
          timelines.push_back(build_route_trajectory(agent, route, nullptr).timeline);
        }
        reusable_agents.insert(agent);
        incremental_metrics.inc("routes_reused");
      } else {
        const RouteEdit* edit = solution.impact ? solution.impact->for_agent(agent) : nullptr;
        if (edit != nullptr && !pe.timelines.empty()) {
          SuffixReconstruction r = reconstruct_connection_suffix(agent, route, *parent, *edit, problem_);
          incremental_metrics.inc("connectors_reused", r.connector);
          incremental_metrics.inc("connectors_rebuilt", r.rebuilt);
          timing_impacts.push_back(std::move(r.impact));
          incremental_metrics.inc("routes_partially_rebuilt");
          trajectories.push_back(std::move(r.trajectory));
          visit_times.push_back(std::move(r.visit_times));
          timelines.push_back(std::move(r.timeline));
        } else {
          RouteEntry e = build_route_trajectory(agent, route, nullptr);
          incremental_metrics.inc("routes_rebuilt");
          trajectories.push_back(std::move(e.trajectory));
          visit_times.push_back(std::move(e.times));
          timelines.push_back(std::move(e.timeline));
        }
      }
    }
  }

  // credit_rewards (eq. 7)
  std::vector<std::set<std::string>> reached;
  std::map<std::string, std::pair<double, int>> owners;
  for (std::size_t a = 0; a < routes.size(); ++a) {
    std::set<std::string> tasks;
    for (std::size_t i = 0; i < routes[a].size(); ++i) {
      const Visit& visit = routes[a][i];
      if (visit.kind != Kind::Task) continue;
      tasks.insert(visit.task_id);
      std::pair<double, int> record{visit_times[a][i].first, static_cast<int>(a)};
      auto it = owners.find(visit.task_id);
      if (it == owners.end()) owners.emplace(visit.task_id, record);
      else if (record < it->second) it->second = record;
    }
    reached.push_back(std::move(tasks));
  }
  std::set<std::string> unique_tasks;
  for (const auto& s : reached) unique_tasks.insert(s.begin(), s.end());
  std::vector<double> rewards;
  for (const auto& task : problem_.tasks)
    if (unique_tasks.count(task.id)) rewards.push_back(task.reward);
  double reward = py_sum(rewards);
  // Python: empty sum() is int 0, so -reward is +0; a float sum of zeros keeps -0.0.
  double neg_reward = rewards.empty() ? 0.0 : -reward;

  std::vector<double> completions;
  for (const auto& t : trajectories) completions.push_back(t->completion_time);
  bool feasible = check_budgets(completions, &solution);
  auto [communication, violation] = evaluate_links(trajectories, feasible, parent, reusable_agents, timing_impacts);

  std::vector<double> usage = problem_.budget_usage(routes, completions);
  std::vector<VisitSlack> visit_slacks;
  for (std::size_t a = 0; a < completions.size(); ++a) {
    double slack = problem_.budget_limits()[a] - usage[a];
    VisitSlack vs;
    vs.agent = static_cast<int>(a);
    vs.budget_slack = slack;
    vs.by_visit.assign(routes[a].size(), slack);
    visit_slacks.push_back(std::move(vs));
  }
  std::shared_ptr<const PairContactIndex> contact_index = communication ? communication->index : nullptr;
  std::vector<ContactWitness> contact_witnesses;
  std::vector<ContactSlack> contact_slacks;
  std::shared_ptr<const RepairContext> repair_context;
  if (contact_index != nullptr) {
    double radius = config_.comm_range;
    std::tie(contact_witnesses, contact_slacks) =
        build_contact_certificates(*contact_index, trajectories, problem_.limits, radius);
    std::optional<double> cutoff;
    if (!timing_impacts.empty()) {
      double m = timing_impacts[0].first_changed_time;
      for (const auto& t : timing_impacts) m = std::min(m, t.first_changed_time);
      cutoff = m;
    }
    std::vector<int> affected = solution.impact ? solution.impact->agents() : std::vector<int>{};
    std::vector<int> at_risk;
    if (!affected.empty() && cutoff) at_risk = contacts_at_risk(*contact_index, affected, *cutoff);
    auto rc = std::make_shared<RepairContext>();
    rc->impact = solution.impact;
    rc->first_affected_time = cutoff;
    rc->at_risk_contact_ids = at_risk;
    for (int id : at_risk) {
      const ContactInterval& iv = contact_index->intervals.at(id);
      rc->witnesses.push_back(RepairWitness{id, iv.agents, iv.start, iv.end});
    }
    for (const auto& s : visit_slacks) rc->remaining_budget_slack.push_back(s.budget_slack);
    repair_context = std::move(rc);
  }

  // assemble_objectives
  Evaluation ev;
  ev.valid = feasible;
  ev.objectives = {neg_reward, py_sum(completions) / static_cast<double>(completions.size())};
  ev.completion_times = completions;
  ev.reached_tasks = std::move(reached);
  ev.trajectories = std::move(trajectories);
  ev.reason = feasible ? "" : "Individual " + problem_.budget_unit + " budget exceeded";
  if (communication) ev.peak_staleness = communication->peak_staleness;
  for (const auto& [task, rec] : owners) ev.first_visitors.push_back(FirstVisitor{task, rec.second, rec.first});
  ev.motion_budget_valid = feasible;
  ev.comm_violation = violation;
  ev.communication = std::move(communication);
  ev.visit_times = std::move(visit_times);
  ev.timelines = std::move(timelines);
  ev.timing_impacts = std::move(timing_impacts);
  ev.visit_slacks = std::move(visit_slacks);
  ev.contact_index = std::move(contact_index);
  ev.contact_witnesses = std::move(contact_witnesses);
  ev.contact_slacks = std::move(contact_slacks);
  ev.repair_context = std::move(repair_context);
  if (config_.objective_mode == "reward_length") {
    std::vector<double> lengths = problem_.route_lengths(routes);
    if (lengths.empty()) throw ValueError("max() iterable argument is empty");
    ev.objectives = {neg_reward, *std::max_element(lengths.begin(), lengths.end())};
  } else if (config_.objective_mode == "reward_only") {
    ev.objectives = {neg_reward, 0.0};
  }
  return ev;
}

Timing Evaluator::schedule_solution(const Solution& solution) {
  return schedule(*solution.routes, problem_).timing;
}

std::pair<std::vector<TrajectoryPtr>, VisitTimes> Evaluator::build_trajectories(const Solution& solution,
                                                                               const Timing& timing) {
  Built b = build_all(solution, timing);
  return {std::move(b.trajectories), std::move(b.visit_times)};
}

Evaluator::Built Evaluator::build_all(const Solution& solution, const Timing& timing) {
  Built b;
  const Routes& routes = *solution.routes;
  for (std::size_t a = 0; a < routes.size(); ++a) {
    RouteEntry e = build_route_trajectory(static_cast<int>(a), routes[a], &timing);
    b.trajectories.push_back(std::move(e.trajectory));
    b.visit_times.push_back(std::move(e.times));
    b.timelines.push_back(std::move(e.timeline));
  }
  return b;
}

Evaluator::RouteEntry Evaluator::build_route_trajectory(int agent, const Route& route, const Timing* timing) {
  std::string key = route_cache_key(agent, route);
  if (const RouteEntry* cached = route_cache_.get(key)) {
    incremental_metrics.inc("route_cache_hits");
    return *cached;
  }
  incremental_metrics.inc("route_cache_misses");
  std::vector<MotionPiece> pieces;
  std::vector<double> durations;
  std::vector<std::pair<int, int>> ranges;
  double elapsed = 0.0;
  std::vector<std::pair<double, double>> times;
  for (std::size_t i = 0; i + 1 < route.size(); ++i) {
    const Visit &start = route[i], &end = route[i + 1];
    times.push_back(timing ? (*timing).at(agent).at(i) : std::pair<double, double>{elapsed, elapsed});
    ConnectionPtr connection = connect(State{start.position, start.velocity}, State{end.position, end.velocity},
                                       problem_.limits.at(agent));
    int first_piece = static_cast<int>(pieces.size());
    for (MotionPiece piece : connection->pieces) {
      piece.start_time = piece.start_time + elapsed;
      pieces.push_back(piece);
    }
    ranges.emplace_back(first_piece, static_cast<int>(pieces.size()));
    durations.push_back(connection->duration);
    elapsed += connection->duration;
  }
  times.emplace_back(elapsed, elapsed);
  auto trajectory = std::make_shared<AgentTrajectory>();
  trajectory->pieces = std::move(pieces);
  trajectory->completion_time = elapsed;
  trajectory->start = State{route.front().position, route.front().velocity};
  trajectory->end = State{route.back().position, route.back().velocity};
  auto timeline = std::make_shared<RouteTimeline>();
  timeline->connector_durations = std::move(durations);
  timeline->connector_piece_ranges = std::move(ranges);
  timeline->visit_times = times;
  timeline->completion_time = elapsed;
  RouteEntry result{std::move(trajectory), std::move(times), std::move(timeline)};
  if (route_cache_.size() >= static_cast<std::size_t>(config_.route_cache_size) && route_cache_.size() > 0) {
    route_cache_.pop_oldest();
    incremental_metrics.inc("route_cache_evictions");
  }
  route_cache_.put(key, result);
  return result;
}

bool Evaluator::check_budgets(const std::vector<double>& completions, const Solution* solution) const {
  double tolerance = config_.budget_tolerance;
  if (solution == nullptr) {
    const auto& budgets = problem_.budget_limits();
    std::size_t n = std::min(completions.size(), budgets.size());
    for (std::size_t i = 0; i < n; ++i)
      if (!(completions[i] <= budgets[i] + tolerance)) return false;
    return true;
  }
  return problem_.budgets_satisfied(*solution->routes, completions, tolerance);
}

std::pair<std::shared_ptr<const CommunicationResult>, double> Evaluator::evaluate_links(
    const std::vector<TrajectoryPtr>& trajectories, bool feasible, const Solution* parent,
    const std::set<int>& reusable_agents, const std::vector<TimingImpact>& timing_impacts) {
  if (!feasible) return {nullptr, 0.0};
  const CommunicationResult* parent_comm = parent ? parent->evaluation->communication.get() : nullptr;
  std::optional<double> parent_horizon;
  if (parent) {
    const auto& ct = parent->evaluation->completion_times;
    if (ct.empty()) throw ValueError("max() iterable argument is empty");
    parent_horizon = *std::max_element(ct.begin(), ct.end());
  }
  auto communication = std::make_shared<const CommunicationResult>(evaluate_communication(
      trajectories, config_.contact_rssi_threshold(), config_.recurrence_bound, config_.relay_policy, parent_comm,
      &reusable_agents, parent_horizon, parent ? &incremental_metrics : nullptr, timing_impacts));
  std::vector<double> terms;
  const auto& peaks = communication->pair_peaks;
  for (std::size_t receiver = 0; receiver < peaks.size(); ++receiver)
    for (std::size_t source = 0; source < peaks[receiver].size(); ++source) {
      if (receiver == source) continue;
      double x = peaks[receiver][source] - config_.recurrence_bound;
      terms.push_back(x > 0.0 ? x : 0.0);
    }
  return {std::move(communication), py_sum(terms)};
}

}  // namespace top_icc
