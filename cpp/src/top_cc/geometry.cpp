#include "geometry.hpp"

#include <algorithm>
#include <cmath>

namespace top_icc::cc {

Geometry path_geometry(const std::vector<int>& path, const Environment& env, double speed) {
  Geometry g;
  for (int node : path) g.points.push_back({env.x[static_cast<std::size_t>(node)], env.y[static_cast<std::size_t>(node)]});
  g.times.push_back(0.0);
  double cumulative = 0.0;
  for (std::size_t i = 0; i + 1 < g.points.size(); ++i) {
    double dx = g.points[i + 1][0] - g.points[i][0], dy = g.points[i + 1][1] - g.points[i][1];
    double len = std::sqrt(dx * dx + dy * dy);
    g.length += len;
    cumulative += len / speed;
    g.times.push_back(cumulative);
  }
  return g;
}

Point position_at(const Geometry& g, double time) {
  if (time >= g.times.back()) return g.points.back();
  long ub = std::upper_bound(g.times.begin(), g.times.end(), time) - g.times.begin();
  long index = std::max(0L, std::min(static_cast<long>(g.times.size()) - 2, ub - 1));
  double duration = g.times[static_cast<std::size_t>(index) + 1] - g.times[static_cast<std::size_t>(index)];
  const Point& a = g.points[static_cast<std::size_t>(index)];
  const Point& b = g.points[static_cast<std::size_t>(index) + 1];
  if (duration <= 1e-15) return b;
  double fraction = (time - g.times[static_cast<std::size_t>(index)]) / duration;
  return {a[0] + fraction * (b[0] - a[0]), a[1] + fraction * (b[1] - a[1])};
}

namespace {

bool connected(const std::vector<Point>& pos, double radius) {
  const std::size_t n = pos.size();
  std::vector<char> reached(n, 0);
  std::vector<std::size_t> pending{0};
  reached[0] = 1;
  std::size_t count = 1;
  while (!pending.empty()) {
    std::size_t s = pending.back();
    pending.pop_back();
    for (std::size_t t = 0; t < n; ++t) {
      if (reached[t]) continue;
      double dx = pos[s][0] - pos[t][0], dy = pos[s][1] - pos[t][1];
      if (std::sqrt(dx * dx + dy * dy) <= radius + 1e-9) {
        reached[t] = 1;
        ++count;
        pending.push_back(t);
      }
    }
  }
  return count == n;
}

// Real roots (or near-real, |imag| <= 1e-9) of a t^2 + b t + c as numpy.roots would trim them.
void collect_roots(double a, double b, double c, bool quadratic, std::vector<double>& out) {
  if (!quadratic) {  // np.roots([a, b]) with |a| < 1e-14
    if (a != 0.0 && b != 0.0) out.push_back(-b / a);
    else if (a != 0.0) out.push_back(0.0);
    return;
  }
  if (c == 0.0) {  // trailing zero root plus the linear factor
    out.push_back(0.0);
    if (b != 0.0) out.push_back(-b / a);
    else out.push_back(0.0);
    return;
  }
  double disc = b * b - 4 * a * c;
  if (disc >= 0) {
    double sq = std::sqrt(disc);
    double q = -0.5 * (b + (b >= 0 ? sq : -sq));
    double r1 = q / a;
    double r2 = c / q;
    out.push_back(r1);
    out.push_back(r2);
  } else if (std::sqrt(-disc) / (2 * std::fabs(a)) <= 1e-9) {
    out.push_back(-b / (2 * a));
  }
}

}  // namespace

bool constant_connectivity(const std::vector<Geometry>& geometries, double radius) {
  const std::size_t n = geometries.size();
  double horizon = 0.0;
  for (const Geometry& g : geometries) horizon = std::max(horizon, g.times.back());
  std::vector<double> base{0.0, horizon};
  for (const Geometry& g : geometries)
    for (double t : g.times)
      if (t <= horizon) base.push_back(t);
  std::sort(base.begin(), base.end());
  base.erase(std::unique(base.begin(), base.end()), base.end());

  std::vector<double> events = base;
  std::vector<double> roots;
  std::vector<Point> starts(n), ends(n);
  for (std::size_t k = 0; k + 1 < base.size(); ++k) {
    double left = base[k], right = base[k + 1], duration = right - left;
    if (duration <= 1e-12) continue;
    for (std::size_t i = 0; i < n; ++i) {
      starts[i] = position_at(geometries[i], left);
      ends[i] = position_at(geometries[i], right);
    }
    for (std::size_t f = 0; f < n; ++f)
      for (std::size_t s = f + 1; s < n; ++s) {
        double rx = starts[f][0] - starts[s][0], ry = starts[f][1] - starts[s][1];
        double vx = (ends[f][0] - starts[f][0]) / duration - (ends[s][0] - starts[s][0]) / duration;
        double vy = (ends[f][1] - starts[f][1]) / duration - (ends[s][1] - starts[s][1]) / duration;
        double a = vx * vx + vy * vy;
        double b = 2 * (rx * vx + ry * vy);
        double c = (rx * rx + ry * ry) - radius * radius;
        roots.clear();
        collect_roots(a, b, c, !(std::fabs(a) < 1e-14), roots);
        for (double root : roots)
          if (root > 1e-10 && root < duration - 1e-10) events.push_back(left + root);
      }
  }
  std::sort(events.begin(), events.end());
  events.erase(std::unique(events.begin(), events.end()), events.end());
  std::vector<double> checks = events;
  for (std::size_t i = 0; i + 1 < events.size(); ++i) checks.push_back((events[i] + events[i + 1]) / 2);
  std::vector<Point> current(n);
  for (double t : checks) {
    for (std::size_t i = 0; i < n; ++i) current[i] = position_at(geometries[i], t);
    if (!connected(current, radius)) return false;
  }
  return true;
}

}  // namespace top_icc::cc
