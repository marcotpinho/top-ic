#include "routing.hpp"

#include <algorithm>
#include <cmath>
#include <set>
#include <stdexcept>

namespace top_icc {

namespace {
constexpr double PI = 3.141592653589793;

double axis_maximum(const MotionLimits& limits, const Vec2& direction) {
  bool any = false;
  double m = 0.0;
  for (int d = 0; d < 2; ++d) {
    if (std::fabs(direction[d]) > 1e-12) {
      double v = limits.velocity[d] / std::fabs(direction[d]);
      if (!any || v < m) m = v;
      any = true;
    }
  }
  if (!any) throw ValueError("min() iterable argument is empty");
  return m;
}
}  // namespace

Vec2 moving_velocity(const MotionLimits& limits, const Vec2& start, const Vec2& end) {
  double angle = static_cast<double>(py_round_int(std::atan2(end[1] - start[1], end[0] - start[0]) / (PI / 4))) * (PI / 4);
  Vec2 direction{py_cos(angle), py_sin(angle)};
  double maximum = axis_maximum(limits, direction);
  Vec2 out;
  for (int d = 0; d < 2; ++d) out[d] = std::fabs(direction[d]) < 1e-12 ? 0.0 : 0.1 * maximum * direction[d];
  return out;
}

std::vector<Vec2> velocity_menu(const MotionLimits& limits, const Config& config) {
  std::set<Vec2> states;
  for (int h = 0; h < config.headings; ++h) {
    Vec2 direction{py_cos(2 * PI * h / config.headings), py_sin(2 * PI * h / config.headings)};
    double maximum = axis_maximum(limits, direction);
    for (double fraction : config.speed_fractions) {
      double xs[2] = {fraction * maximum * direction[0], fraction * maximum * direction[1]};
      Vec2 s;
      for (int d = 0; d < 2; ++d) s[d] = std::fabs(xs[d]) < 1e-12 ? 0.0 : py_round(xs[d], 12);
      states.insert(s);
    }
  }
  return std::vector<Vec2>(states.begin(), states.end());
}

std::optional<Vec2> unit_vector(const Vec2& v) {
  double length = py_hypot(v[0], v[1]);
  if (length <= 1e-12) return std::nullopt;
  return Vec2{v[0] / length, v[1] / length};
}

namespace {
Vec2 difference(const Vec2& a, const Vec2& b) { return {a[0] - b[0], a[1] - b[1]}; }
}  // namespace

double speed_fraction(const Vec2& velocity, const MotionLimits& limits) {
  double m = std::fabs(velocity[0]) / limits.velocity[0];
  double m1 = std::fabs(velocity[1]) / limits.velocity[1];
  if (m1 > m) m = m1;
  return std::min(1.0, std::max(0.1, m));
}

Vec2 geometric_velocity(const Route& route, int index, const MotionLimits& limits, double fraction) {
  int n = static_cast<int>(route.size());
  int prev = index - 1 < 0 ? index - 1 + n : index - 1;
  if (index < 0 || index >= n || prev < 0 || prev >= n || index + 1 >= n)
    throw std::out_of_range("tuple index out of range");
  const Vec2& previous = route[prev].position;
  const Vec2& current = route[index].position;
  const Vec2& following = route[index + 1].position;
  auto incoming = unit_vector(difference(current, previous));
  auto outgoing = unit_vector(difference(following, current));
  auto tangent = unit_vector(difference(following, previous));
  if (!tangent) {
    if (outgoing) tangent = outgoing;
    else if (incoming) tangent = incoming;
    else if (auto u = unit_vector(route[index].velocity)) tangent = u;
    else tangent = Vec2{1.0, 0.0};
  }
  if (incoming && outgoing) {
    double prods[2] = {(*incoming)[0] * (*outgoing)[0], (*incoming)[1] * (*outgoing)[1]};
    double cosine = std::max(-1.0, std::min(1.0, py_sum(prods, 2)));
    fraction = std::min(fraction, std::max(0.1, std::sqrt(std::max(0.0, (1.0 + cosine) / 2.0))));
  }
  const Vec2& t = *tangent;
  double maximum = axis_maximum(limits, t);  // bound / abs(component) over |component| > 1e-12
  Vec2 out;
  for (int d = 0; d < 2; ++d) out[d] = std::fabs(t[d]) < 1e-12 ? 0.0 : py_round(fraction * maximum * t[d], 12);
  return out;
}

Solution align_headings(const Solution& solution, const Problem& problem) {
  Routes routes;
  bool changed = false;
  for (std::size_t agent = 0; agent < solution.r().size(); ++agent) {
    Route route = solution.r()[agent];
    for (int index = 1; index + 1 < static_cast<int>(route.size()); ++index) {
      Vec2 velocity = geometric_velocity(route, index, problem.limits.at(agent),
                                         speed_fraction(route[index].velocity, problem.limits.at(agent)));
      if (velocity != route[index].velocity) {
        route[index].velocity = velocity;
        route[index].validate();
        changed = true;
      }
    }
    routes.push_back(std::move(route));
  }
  if (!changed) return solution;
  Solution out(std::move(routes));
  out.impact = solution.impact;
  return out;
}

Solution direct_solution(const Problem& problem) {
  Routes routes;
  for (int m = 0; m < problem.num_agents(); ++m) {
    Visit s;
    s.id = std::to_string(m) + ":start";
    s.kind = Kind::Start;
    s.position = problem.start;
    s.velocity = problem.initial_velocities.at(m);
    s.validate();
    Visit e;
    e.id = std::to_string(m) + ":end";
    e.kind = Kind::End;
    e.position = problem.end;
    e.velocity = problem.initial_velocities.at(m);
    e.validate();
    routes.push_back(Route{s, e});
  }
  return Solution(std::move(routes));
}

Solution decode_structural(const Solution& solution, const Problem& problem) {
  Routes routes;
  for (std::size_t agent = 0; agent < solution.r().size(); ++agent) {
    Route route;
    for (const Visit& v : solution.r()[agent])
      if (v.kind != Kind::Free) route.push_back(v);
    int n = static_cast<int>(route.size());
    for (int index = 0; index < n; ++index) {
      Vec2 velocity = (index == 0 || index == n - 1)
                          ? problem.initial_velocities.at(agent)
                          : geometric_velocity(route, index, problem.limits.at(agent), 0.5);
      route[index].velocity = velocity;
      route[index].validate();
    }
    routes.push_back(std::move(route));
  }
  return Solution(std::move(routes));
}

}  // namespace top_icc
