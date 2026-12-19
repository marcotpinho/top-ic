#include "evaluator.hpp"

#include <algorithm>
#include <cmath>

namespace top_icc::cc {

namespace {

// numpy.interp for one query point (xp nondecreasing, at least one element).
double interp(double x, const std::vector<double>& xp, const std::vector<double>& fp) {
  const std::size_t n = xp.size();
  if (x < xp[0]) return fp[0];
  if (x > xp[n - 1]) return fp[n - 1];
  std::size_t j = static_cast<std::size_t>(std::upper_bound(xp.begin(), xp.end(), x) - xp.begin()) - 1;
  if (j == n - 1) return fp[j];
  if (xp[j] == x) return fp[j];
  double slope = (fp[j + 1] - fp[j]) / (xp[j + 1] - xp[j]);
  double r = slope * (x - xp[j]) + fp[j];
  if (std::isnan(r)) {
    r = slope * (x - xp[j + 1]) + fp[j + 1];
    if (std::isnan(r) && fp[j] == fp[j + 1]) r = fp[j];
  }
  return r;
}

}  // namespace

void NativeEvaluator::score(Solution& s) {
  const ProblemContext& ctx = *s.ctx;
  std::vector<std::vector<int>> paths = s.get_solution_paths();
  const std::size_t agents = paths.size();

  std::vector<char> seen(static_cast<std::size_t>(env_.points()), 0);
  double max_len = 0.0;
  std::vector<std::vector<double>> times(agents);
  std::vector<double> all_times;
  for (std::size_t a = 0; a < agents; ++a) {
    const std::vector<int>& p = paths[a];
    double length = 0.0, cumulative = 0.0;
    times[a].reserve(p.size() - 1);
    for (std::size_t j = 0; j < p.size(); ++j) seen[static_cast<std::size_t>(p[j])] = 1;
    for (std::size_t j = 0; j + 1 < p.size(); ++j) {
      double dd = env_.d(p[j], p[j + 1]);
      length += dd;
      cumulative += dd;
      double ts = cumulative / ctx.speeds[a];
      times[a].push_back(ts);
      all_times.push_back(ts);
    }
    if (length > max_len) max_len = length;
  }
  double reward = 0.0;
  for (std::size_t i = 0; i < seen.size(); ++i)
    if (seen[i]) reward += env_.rvalues[i];

  std::vector<double> grid;
  if (all_times.empty()) {
    grid.push_back(0.0);
  } else {
    grid = all_times;
    std::sort(grid.begin(), grid.end());
    grid.erase(std::unique(grid.begin(), grid.end()), grid.end());
  }

  double max_distance = 0.0;
  if (agents > 1) {
    const std::size_t k = grid.size();
    std::vector<double> px(agents * k, 0.0), py(agents * k, 0.0);
    std::vector<double> xs, ys;
    for (std::size_t a = 0; a < agents; ++a) {
      const std::vector<int>& p = paths[a];
      if (p.size() <= 1) continue;
      xs.clear();
      ys.clear();
      for (std::size_t j = 1; j < p.size(); ++j) {
        xs.push_back(env_.x[static_cast<std::size_t>(p[j])]);
        ys.push_back(env_.y[static_cast<std::size_t>(p[j])]);
      }
      for (std::size_t t = 0; t < k; ++t) {
        px[a * k + t] = interp(grid[t], times[a], xs);
        py[a * k + t] = interp(grid[t], times[a], ys);
      }
    }
    for (std::size_t i = 0; i < agents; ++i)
      for (std::size_t j = i + 1; j < agents; ++j)
        for (std::size_t t = 0; t < k; ++t) {
          double dx = px[i * k + t] - px[j * k + t], dy = py[i * k + t] - py[j * k + t];
          double d = std::sqrt(dx * dx + dy * dy);
          max_distance = std::max(max_distance, d);
        }
  }
  double dist = max_distance < 0.1 ? 0.1 : max_distance;
  double rssi = tx_power_ - 10 * exponent_ * std::log10(dist);
  s.score = {reward, rssi, -max_len};
}

void NativeEvaluator::evaluate(std::vector<Solution>& solutions) {
  if (solutions.empty()) return;
  begin_batch(solutions.size());
  std::size_t count = 0;
  for (Solution& s : solutions) {
    if ((count++ & 127) == 0 && stop()) stop()->check_deadline();
    score(s);
  }
  double best = solutions[0].score[0];
  for (const Solution& s : solutions) best = std::max(best, s.score[0]);
  HistoryRow row;
  row.time = steady_seconds();
  row.has_reward = true;
  row.reward = best;
  push_history(row);
}

}  // namespace top_icc::cc
