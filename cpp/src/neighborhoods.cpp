#include "neighborhoods.hpp"

#include <algorithm>
#include <unordered_set>

#include "motion.hpp"
#include "routing.hpp"

namespace top_icc {

namespace {

bool physical_equal(const Visit& a, const Visit& b) {
  return a.kind == b.kind && a.position == b.position && a.velocity == b.velocity &&
         a.has_task_id == b.has_task_id && (!a.has_task_id || a.task_id == b.task_id);
}

Visit checked(Visit v) {
  v.validate();
  return v;
}

constexpr double TAU = 6.283185307179586;

}  // namespace

// ---------------------------------------------------------------- impact.py

std::optional<RouteEdit> infer_route_edit(const Solution& parent, const Solution& candidate, int agent) {
  const Route& old = parent.r()[agent];
  const Route& neu = candidate.r()[agent];
  int lo = static_cast<int>(old.size()), ln = static_cast<int>(neu.size());
  int prefix = 0;
  while (prefix < std::min(lo, ln) && physical_equal(old[prefix], neu[prefix])) ++prefix;
  if (prefix == lo && lo == ln) return std::nullopt;
  int suffix = 0;
  while (suffix < lo - prefix && suffix < ln - prefix &&
         physical_equal(old[lo - 1 - suffix], neu[ln - 1 - suffix]))
    ++suffix;
  int old_suffix = lo - suffix, new_suffix = ln - suffix;
  int last = std::max({prefix, old_suffix - 1, new_suffix - 1});
  RouteEdit e;
  e.agent = agent;
  e.first_changed_visit = prefix;
  e.last_changed_visit = last;
  e.first_changed_connector = std::max(0, prefix - 1);
  e.old_suffix_start = old_suffix;
  e.new_suffix_start = new_suffix;
  return e;
}

std::shared_ptr<const CandidateImpact> infer_candidate_impact(const Solution& parent, const Solution& candidate,
                                                              const std::vector<int>& agents) {
  auto impact = std::make_shared<CandidateImpact>();
  for (int agent : agents)
    if (auto edit = infer_route_edit(parent, candidate, agent)) impact->edits.push_back(*edit);
  if (impact->edits.empty()) return nullptr;
  return impact;
}

Solution nb_with_impact(const Solution& parent, Solution candidate, const std::vector<int>& agents) {
  candidate.impact = infer_candidate_impact(parent, candidate, agents);
  return candidate;
}

// ---------------------------------------------------------------- common.py

Solution nb_normalize(Routes routes) {
  std::unordered_set<std::string> used;
  for (auto& route : routes) {
    for (auto& visit : route) {
      if (used.count(visit.id)) {
        int suffix = 0;
        std::string identity;
        while (true) {
          identity = visit.id + "#" + std::to_string(suffix);
          if (!used.count(identity)) break;
          ++suffix;
        }
        visit.id = identity;
        visit.validate();
      }
      used.insert(visit.id);
    }
  }
  return Solution(std::move(routes));
}

std::string nb_fresh_id(const Solution& solution, const std::string& prefix) {
  std::unordered_set<std::string> used;
  for (const auto& route : solution.r())
    for (const auto& visit : route) used.insert(visit.id);
  int index = 0;
  while (used.count(prefix + ":" + std::to_string(index))) ++index;
  return prefix + ":" + std::to_string(index);
}

Solution nb_edited(const Solution& solution, int agent, Route route) {
  Routes routes = solution.r();
  routes[agent] = std::move(route);
  return nb_with_impact(solution, nb_normalize(std::move(routes)), {agent});
}

bool nb_in_workspace(const Vec2& point, const std::optional<std::array<double, 4>>& workspace) {
  if (!workspace) return true;
  const auto& w = *workspace;
  return w[0] <= point[0] && point[0] <= w[1] && w[2] <= point[1] && point[1] <= w[3];
}

bool nb_changed_connectors_feasible(const Route& route, int first_changed, int last_changed,
                                    const MotionLimits& limits) {
  int first_connector = std::max(0, first_changed - 1);
  int last_connector = std::min(last_changed, static_cast<int>(route.size()) - 2);
  for (int i = first_connector; i <= last_connector; ++i) {
    const Visit& a = route[i];
    const Visit& b = route[i + 1];
    try {
      connect(State{a.position, a.velocity}, State{b.position, b.velocity}, limits);
    } catch (const MotionError&) {
      return false;
    }
  }
  return true;
}

std::set<std::string> nb_reached_task_ids(const Solution& solution) {
  std::set<std::string> out;
  if (solution.evaluation) {
    for (const auto& s : solution.evaluation->reached_tasks) out.insert(s.begin(), s.end());
    return out;
  }
  for (const auto& route : solution.r())
    for (const auto& v : route)
      if (v.kind == Kind::Task) out.insert(v.task_id);
  return out;
}

std::vector<const Task*> nb_unreached_tasks(const Solution& solution, const Problem& problem) {
  auto reached = nb_reached_task_ids(solution);
  std::vector<const Task*> out;
  for (const auto& t : problem.tasks)
    if (!reached.count(t.id)) out.push_back(&t);
  return out;
}

// ---------------------------------------------------------------- insert.py

void generate_insert(const Solution& solution, const Problem& problem, const Config& config, PyRandom& rng,
                     const EmitStop& emit) {
  struct P { int agent, index; const Task* task; };
  auto unreached = nb_unreached_tasks(solution, problem);
  auto chosen = nb_sample_candidates<P>(
      [&](auto&& push) {
        for (const Task* task : unreached)
          for (int agent = 0; agent < static_cast<int>(solution.r().size()); ++agent) {
            int n = static_cast<int>(solution.r()[agent].size());
            for (int index = 1; index < n; ++index) push(P{agent, index, task});
          }
      },
      rng, static_cast<std::size_t>(config.neighborhood_candidates));
  for (const P& p : chosen) {
    Route route = solution.r()[p.agent];
    Visit v;
    v.id = nb_fresh_id(solution, "insert");
    v.kind = Kind::Task;
    v.position = p.task->position;
    v.velocity = route[p.index - 1].velocity;
    v.task_id = p.task->id;
    v.has_task_id = true;
    v.validate();
    route.insert(route.begin() + p.index, std::move(v));
    if (!emit(nb_edited(solution, p.agent, std::move(route)))) return;
  }
}

// ---------------------------------------------------------------- remove.py

void generate_remove(const Solution& solution, const Problem&, const Config& config, PyRandom& rng,
                     const EmitStop& emit) {
  struct P { int agent, index; };
  auto chosen = nb_sample_candidates<P>(
      [&](auto&& push) {
        for (int agent = 0; agent < static_cast<int>(solution.r().size()); ++agent) {
          const Route& route = solution.r()[agent];
          for (int index = 1; index < static_cast<int>(route.size()) - 1; ++index)
            if (route[index].kind == Kind::Task || route[index].kind == Kind::Free) push(P{agent, index});
        }
      },
      rng, static_cast<std::size_t>(config.neighborhood_candidates));
  for (const P& p : chosen) {
    Route route = solution.r()[p.agent];
    route.erase(route.begin() + p.index);
    if (!emit(nb_edited(solution, p.agent, std::move(route)))) return;
  }
}

// ---------------------------------------------------------------- two_opt.py

void generate_two_opt(const Solution& solution, const Problem&, const Config& config, PyRandom& rng,
                      const EmitStop& emit) {
  struct P { int agent, left, right; };
  auto chosen = nb_sample_candidates<P>(
      [&](auto&& push) {
        for (int agent = 0; agent < static_cast<int>(solution.r().size()); ++agent) {
          int n = static_cast<int>(solution.r()[agent].size());
          for (int left = 1; left < n - 1; ++left)
            for (int right = left + 1; right < n - 1; ++right) push(P{agent, left, right});
        }
      },
      rng, static_cast<std::size_t>(config.neighborhood_candidates));
  for (const P& p : chosen) {
    Route route = solution.r()[p.agent];
    std::reverse(route.begin() + p.left, route.begin() + p.right + 1);
    if (!emit(nb_edited(solution, p.agent, std::move(route)))) return;
  }
}

// ---------------------------------------------------------------- assignment.py

namespace {

struct AssignProposal {
  bool transfer;
  int agent, visit_index, other_agent, partner_index;
};

Solution assignment_apply(const Solution& solution, const AssignProposal& p) {
  Routes routes = solution.r();
  if (p.transfer) {
    Visit visit = routes[p.agent][p.visit_index];
    routes[p.agent].erase(routes[p.agent].begin() + p.visit_index);
    visit.id = nb_fresh_id(solution, "transfer");
    visit.velocity = routes[p.other_agent][0].velocity;
    visit.validate();
    routes[p.other_agent].insert(routes[p.other_agent].begin() + p.partner_index, std::move(visit));
  } else {
    Visit left = routes[p.agent][p.visit_index];
    Visit right = routes[p.other_agent][p.partner_index];
    right.velocity = routes[p.agent][0].velocity;
    right.validate();
    left.velocity = routes[p.other_agent][0].velocity;
    left.validate();
    routes[p.agent][p.visit_index] = std::move(right);
    routes[p.other_agent][p.partner_index] = std::move(left);
  }
  return nb_with_impact(solution, nb_normalize(std::move(routes)), {p.agent, p.other_agent});
}

}  // namespace

void generate_assignment(const Solution& solution, const Problem&, const Config& config, PyRandom& rng,
                         const EmitStop& emit) {
  const Routes& routes = solution.r();
  auto chosen = nb_sample_candidates<AssignProposal>(
      [&](auto&& push) {
        auto task_positions = [&]() {
          std::vector<std::pair<int, int>> out;
          for (int agent = 0; agent < static_cast<int>(routes.size()); ++agent)
            for (int vi = 1; vi < static_cast<int>(routes[agent].size()) - 1; ++vi)
              if (routes[agent][vi].kind == Kind::Task) out.emplace_back(agent, vi);
          return out;
        };
        auto positions = task_positions();
        for (auto [agent, vi] : positions)
          for (int other = 0; other < static_cast<int>(routes.size()); ++other) {
            if (other == agent) continue;
            for (int ins = 1; ins < static_cast<int>(routes[other].size()); ++ins)
              push(AssignProposal{true, agent, vi, other, ins});
          }
        for (auto [agent, vi] : positions)
          for (auto [other, pi] : positions)
            if (agent < other) push(AssignProposal{false, agent, vi, other, pi});
      },
      rng, static_cast<std::size_t>(config.neighborhood_candidates));
  for (const auto& p : chosen)
    if (!emit(assignment_apply(solution, p))) return;
}

// ---------------------------------------------------------------- free_segment.py

namespace {

// Throws MotionError from connect(); caller continues.
Vec2 sample_point(const Visit& previous, const Visit& following, const Problem& problem, int agent,
                  const Config& config, PyRandom& rng) {
  ConnectionPtr connection = connect(State{previous.position, previous.velocity},
                                     State{following.position, following.velocity}, problem.limits[agent]);
  double time = rng.uniform(0.0, connection->duration);
  State state{previous.position, previous.velocity};
  for (const auto& piece : connection->pieces)
    if (piece.start_time <= time && time <= piece.start_time + piece.duration) {
      state = piece.state(time - piece.start_time);
      break;
    }
  Vec2 direction = state.velocity;
  double length = py_hypot(direction[0], direction[1]);
  if (length <= config.geometry_tolerance) {
    direction = {following.position[0] - previous.position[0], following.position[1] - previous.position[1]};
    length = py_hypot(direction[0], direction[1]);
  }
  if (length <= config.geometry_tolerance) {
    double angle = rng.uniform(0.0, TAU);
    double c = py_cos(angle);
    double s = py_sin(angle);
    direction = {c, s};
    length = 1.0;
  }
  double radius = (config.free_segment_radius && *config.free_segment_radius != 0.0) ? *config.free_segment_radius
                                                                                      : config.comm_range;
  double offset = rng.uniform(-radius, radius);
  return {state.position[0] - offset * direction[1] / length, state.position[1] + offset * direction[0] / length};
}

}  // namespace

void generate_free_segment(const Solution& solution, const Problem& problem, const Config& config, PyRandom& rng,
                           const EmitStop& emit) {
  struct Choice { int agent, index; bool relocate; };
  std::vector<Choice> choices;
  for (int agent = 0; agent < static_cast<int>(solution.r().size()); ++agent) {
    const Route& route = solution.r()[agent];
    for (int index = 1; index < static_cast<int>(route.size()); ++index) choices.push_back({agent, index, false});
    for (int index = 1; index < static_cast<int>(route.size()) - 1; ++index)
      if (route[index].kind == Kind::Free) choices.push_back({agent, index, true});
  }
  if (choices.empty()) return;
  std::unordered_set<std::string> seen;
  for (int iter = 0; iter < config.neighborhood_candidates; ++iter) {
    const Choice& ch = rng.choice(choices);
    Route route = solution.r()[ch.agent];
    Visit visit;
    if (ch.relocate) {
      visit = route[ch.index];
      route.erase(route.begin() + ch.index);
    } else {
      visit.id = nb_fresh_id(solution, "segment-free");
      visit.kind = Kind::Free;
      visit.position = {0.0, 0.0};
      visit.velocity = route[ch.index - 1].velocity;
      visit.validate();
    }
    Vec2 point;
    try {
      point = sample_point(route[ch.index - 1], route[ch.index], problem, ch.agent, config, rng);
    } catch (const MotionError&) {
      continue;
    }
    if (!nb_in_workspace(point, config.waypoint_workspace)) continue;
    visit.position = point;
    visit.validate();
    route.insert(route.begin() + ch.index, std::move(visit));
    if (!nb_changed_connectors_feasible(route, ch.index, ch.index, problem.limits[ch.agent])) continue;
    Solution candidate = nb_edited(solution, ch.agent, std::move(route));
    if (seen.insert(candidate.key).second) {
      if (!emit(std::move(candidate))) return;
    }
  }
}

// ---------------------------------------------------------------- velocity_change.py

void generate_velocity_change(const Solution& solution, const Problem& problem, const Config& config,
                              PyRandom& rng, const EmitStop& emit) {
  struct P { int agent, index; Vec2 velocity; };
  auto chosen = nb_sample_candidates<P>(
      [&](auto&& push) {
        for (int agent = 0; agent < static_cast<int>(solution.r().size()); ++agent) {
          Route work = solution.r()[agent];
          const MotionLimits& limits = problem.limits[agent];
          for (int vi = 1; vi < static_cast<int>(work.size()) - 1; ++vi) {
            Visit original = work[vi];
            for (double fraction : config.speed_fractions) {
              Vec2 velocity = geometric_velocity(work, vi, limits, fraction);
              if (velocity != original.velocity) {
                work[vi] = checked(original);
                work[vi].velocity = velocity;
                work[vi].validate();
                bool ok = nb_changed_connectors_feasible(work, vi, vi, limits);
                work[vi] = original;
                if (ok) push(P{agent, vi, velocity});
              }
            }
          }
        }
      },
      rng, static_cast<std::size_t>(config.neighborhood_candidates));
  for (const P& p : chosen) {
    Route route = solution.r()[p.agent];
    route[p.index].velocity = p.velocity;
    route[p.index].validate();
    if (!emit(nb_edited(solution, p.agent, std::move(route)))) return;
  }
}

// ---------------------------------------------------------------- registry.py

bool generate_family(const std::string& name, const Solution& solution, const Problem& problem, const Config& config,
                     PyRandom& rng, const EmitStop& emit) {
  if (name == "insert") generate_insert(solution, problem, config, rng, emit);
  else if (name == "remove") generate_remove(solution, problem, config, rng, emit);
  else if (name == "two_opt") generate_two_opt(solution, problem, config, rng, emit);
  else if (name == "assignment") generate_assignment(solution, problem, config, rng, emit);
  else if (name == "free_segment") generate_free_segment(solution, problem, config, rng, emit);
  else if (name == "velocity_change") generate_velocity_change(solution, problem, config, rng, emit);
  else return false;
  return true;
}

}  // namespace top_icc
