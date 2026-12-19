// Private mirrors of core/neighborhoods/common.py (normalize, edited, fresh_id, in_workspace) and impact.py
// (with_impact), kept inline in namespace top_icc::port so they cannot clash with the neighborhoods module.
#pragma once
#include <algorithm>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <vector>

#include "config.hpp"
#include "solution.hpp"
#include "types.hpp"

namespace top_icc::port {

inline bool physical_equal(const Visit& a, const Visit& b) {
  return a.kind == b.kind && a.position == b.position && a.velocity == b.velocity &&
         a.has_task_id == b.has_task_id && (!a.has_task_id || a.task_id == b.task_id);
}

// Dataclass == over all Visit fields (id included).
inline bool visit_equal(const Visit& a, const Visit& b) { return a.id == b.id && physical_equal(a, b); }

inline bool route_equal(const Route& a, const Route& b) {
  if (a.size() != b.size()) return false;
  for (std::size_t i = 0; i < a.size(); ++i)
    if (!visit_equal(a[i], b[i])) return false;
  return true;
}

inline std::optional<RouteEdit> infer_route_edit(const Routes& parent, const Routes& candidate, int agent) {
  const Route& old = parent[agent];
  const Route& cur = candidate[agent];
  int prefix = 0;
  int lo = static_cast<int>(std::min(old.size(), cur.size()));
  while (prefix < lo && physical_equal(old[prefix], cur[prefix])) ++prefix;
  int n_old = static_cast<int>(old.size()), n_new = static_cast<int>(cur.size());
  if (prefix == n_old && n_old == n_new) return std::nullopt;
  int suffix = 0;
  while (suffix < n_old - prefix && suffix < n_new - prefix &&
         physical_equal(old[n_old - 1 - suffix], cur[n_new - 1 - suffix]))
    ++suffix;
  int old_suffix = n_old - suffix, new_suffix = n_new - suffix;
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

// with_impact(parent, candidate, agents): keeps candidate.evaluation, replaces impact.
inline Solution with_impact(const Solution& parent, const Solution& candidate,
                            const std::vector<int>* agents = nullptr) {
  auto impact = std::make_shared<CandidateImpact>();
  int n = static_cast<int>(parent.r().size());
  auto consider = [&](int agent) {
    if (auto e = infer_route_edit(parent.r(), candidate.r(), agent)) impact->edits.push_back(*e);
  };
  if (agents) for (int a : *agents) consider(a);
  else for (int a = 0; a < n; ++a) consider(a);
  if (impact->edits.empty()) return candidate.with_impact(nullptr);
  return candidate.with_impact(std::move(impact));
}

inline Solution normalize(const Routes& routes) {
  std::set<std::string> used;
  Routes rebuilt;
  rebuilt.reserve(routes.size());
  for (const auto& route : routes) {
    Route row;
    row.reserve(route.size());
    for (const auto& visit : route) {
      std::string identity = visit.id;
      Visit v = visit;
      if (used.count(identity)) {
        int suffix = 0;
        while (used.count(identity + "#" + std::to_string(suffix))) ++suffix;
        identity = identity + "#" + std::to_string(suffix);
        v.id = identity;
        v.validate();
      }
      used.insert(identity);
      row.push_back(std::move(v));
    }
    rebuilt.push_back(std::move(row));
  }
  return Solution(std::move(rebuilt));
}

inline Solution edited(const Solution& solution, int agent, Route route) {
  Routes routes = solution.r();
  routes[agent] = std::move(route);
  std::vector<int> agents{agent};
  return with_impact(solution, normalize(routes), &agents);
}

inline std::string fresh_id(const Solution& solution, const std::string& prefix) {
  std::set<std::string> used;
  for (const auto& route : solution.r())
    for (const auto& visit : route) used.insert(visit.id);
  int index = 0;
  while (used.count(prefix + ":" + std::to_string(index))) ++index;
  return prefix + ":" + std::to_string(index);
}

inline bool in_workspace(const Vec2& point, const std::optional<std::array<double, 4>>& workspace) {
  if (!workspace) return true;
  const auto& w = *workspace;
  return w[0] <= point[0] && point[0] <= w[1] && w[2] <= point[1] && point[1] <= w[3];
}

}  // namespace top_icc::port
