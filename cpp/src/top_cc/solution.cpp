#include "solution.hpp"

#include <algorithm>
#include <cmath>
#include <numeric>
#include <stdexcept>

namespace top_icc::cc {

std::vector<int> Solution::sorted_nodes(int agent) const {
  std::vector<int> idx;
  const double* row = &paths[static_cast<std::size_t>(agent) * tasks];
  for (int t = 0; t < tasks; ++t)
    if (row[t] > 0) idx.push_back(t);
  std::stable_sort(idx.begin(), idx.end(), [&](int a, int b) { return row[a] < row[b]; });
  return idx;
}

std::vector<std::vector<int>> Solution::get_solution_paths() const {
  std::vector<std::vector<int>> out;
  out.reserve(agents);
  for (int a = 0; a < agents; ++a) {
    std::vector<int> nodes = sorted_nodes(a);
    std::vector<int> path;
    path.reserve(nodes.size() + 2);
    path.push_back(ctx->begin);
    path.insert(path.end(), nodes.begin(), nodes.end());
    path.push_back(ctx->end);
    out.push_back(std::move(path));
  }
  return out;
}

bool native_dominates(const Solution& a, const Solution& b) {
  bool all_equal = true;
  std::size_t n = std::min(a.score.size(), b.score.size());
  for (std::size_t i = 0; i < n; ++i)
    if (a.score[i] != b.score[i]) {
      all_equal = false;
      break;
    }
  if (all_equal) return true;
  bool better = false;
  for (std::size_t i = 0; i < n; ++i) {
    if (a.score[i] > b.score[i]) better = true;
    else if (a.score[i] < b.score[i]) return false;
  }
  return better;
}

namespace {

double path_length(const std::vector<int>& traj, const Environment& env, const ProblemContext& ctx) {
  if (traj.empty()) return env.d(ctx.begin, ctx.end);
  double internal = 0.0;
  for (std::size_t i = 0; i + 1 < traj.size(); ++i) internal += env.d(traj[i], traj[i + 1]);
  return internal + env.d(ctx.begin, traj.front()) + env.d(traj.back(), ctx.end);
}

double node_impact(const std::vector<int>& traj, std::size_t pos, const Environment& env, const ProblemContext& ctx) {
  int b = ctx.begin, e = ctx.end, node = traj[pos];
  if (pos == 0) {
    if (traj.size() == 1) return (env.d(b, node) + env.d(node, e)) - env.d(b, e);
    int next = traj[1];
    return (env.d(b, node) + env.d(node, next)) - env.d(b, next);
  }
  if (pos == traj.size() - 1) {
    int prev = traj[pos - 1];
    return (env.d(prev, node) + env.d(node, e)) - env.d(prev, e);
  }
  int prev = traj[pos - 1], next = traj[pos + 1];
  return (env.d(prev, node) + env.d(node, next)) - env.d(prev, next) + 1e-6;
}

void bound_path(Solution& s, int agent, const Environment& env, Rng& rng) {
  const ProblemContext& ctx = *s.ctx;
  std::vector<int> traj = s.sorted_nodes(agent);
  if (traj.empty()) return;
  double budget = ctx.budget[agent];
  double total = path_length(traj, env, ctx);
  while (total > budget) {
    std::vector<double> ratio(traj.size());
    double sum = 0.0;
    for (std::size_t i = 0; i < traj.size(); ++i) {
      double impact = node_impact(traj, i, env, ctx);
      if (impact < 0) throw std::runtime_error("Impacts must be >= 0.");
      ratio[i] = impact / env.rvalues[traj[i]];
      sum += ratio[i];
    }
    for (double& r : ratio) r /= sum;
    std::size_t pick = rng.weighted(ratio);
    int removed = traj[pick];
    s.at(agent, removed) = -s.at(agent, removed);
    traj.erase(traj.begin() + static_cast<std::ptrdiff_t>(pick));
    if (traj.empty()) break;
    total = path_length(traj, env, ctx);
  }
}

}  // namespace

Solution make_initial_solution(const ProblemContext& ctx, const Environment& env, Rng& rng) {
  int agents = ctx.num_agents, tasks = env.tasks;
  Solution s(&ctx, tasks, std::vector<double>(static_cast<std::size_t>(agents) * tasks));
  for (double& v : s.paths) v = rng.uniform(-1.0, 0.0);
  for (int t = 0; t < tasks; ++t) {
    int agent = static_cast<int>(rng.below(agents));
    s.at(agent, t) = -s.at(agent, t);
  }
  for (int a = 0; a < agents; ++a) bound_path(s, a, env, rng);
  return s;
}

}  // namespace top_icc::cc
