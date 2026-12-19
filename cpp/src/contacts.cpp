#include "contacts.hpp"

#include <algorithm>

namespace top_icc {
namespace {

namespace rssi_detail {
constexpr double TX_POWER = -30.0;
constexpr double PATH_LOSS_EXPONENT = 2.0;
constexpr double MIN_DISTANCE = 0.1;

double rssi(double distance) {
  if (!std::isfinite(distance) || distance < 0)
    throw ValueError("RSSI distance must be finite and nonnegative");
  return TX_POWER - 10 * PATH_LOSS_EXPONENT * std::log10(std::max(distance, MIN_DISTANCE));
}

double distance_at_rssi(double threshold) {
  if (!std::isfinite(threshold)) throw ValueError("RSSI threshold must be finite");
  double distance = py_pow(10.0, (TX_POWER - threshold) / (10 * PATH_LOSS_EXPONENT));
  return std::max(MIN_DISTANCE, distance);
}

bool meets_threshold(double distance, double threshold) { return rssi(distance) >= threshold; }
}  // namespace rssi_detail

constexpr double SPLIT = 134217729.0;

double fma_emul(double a, double b, double c) {
  double p = a * b;
  double t = SPLIT * a;
  double ah = t - (t - a);
  double al = a - ah;
  t = SPLIT * b;
  double bh = t - (t - b);
  double bl = b - bh;
  double pl = ((ah * bh - p) + ah * bl + al * bh) + al * bl;
  double s = c + p;
  double bb = s - c;
  double e = (c - (s - bb)) + (p - bb);
  double v = e + pl;
  bb = v - e;
  double err = (e - (v - bb)) + (pl - bb);
  if (err != 0.0) {
    int ex;
    double m = std::frexp(v, &ex);
    if (std::fmod(m * 9007199254740992.0, 2.0) == 0.0)
      v = std::nextafter(v, err > 0 ? INFINITY : -INFINITY);
  }
  return s + v;
}

inline double mid(double a0, double a1, double a2) {
  return contacts_fma(a2, a0, contacts_fma(a1, a1, a0 * a2));
}

inline double horner_value(const std::vector<double>& c, double x) {
  std::size_t n = c.size();
  double value = c[n - 1];
  for (std::size_t k = n - 1; k-- > 0;) value = c[k] + value * x;
  return value;
}

bool contains(const std::vector<double>& v, double x) {
  for (double y : v)
    if (y == x) return true;
  return false;
}

// sorted(set(values)): equal values collapse to the first inserted.
std::vector<double> sorted_set(std::vector<double> v) {
  std::stable_sort(v.begin(), v.end());
  v.erase(std::unique(v.begin(), v.end()), v.end());
  return v;
}

std::vector<Interval> pair_contacts_impl(const AgentTrajectory& first,
                                         const AgentTrajectory& second, double horizon,
                                         double rssi_threshold, double start_time) {
  double radius = rssi_detail::distance_at_rssi(rssi_threshold);
  std::vector<MotionPiece> a = trajectory_pieces(first, horizon);
  std::vector<MotionPiece> b = trajectory_pieces(second, horizon);
  if (horizon == 0) {
    double terms[2];
    for (int d = 0; d < 2; ++d) terms[d] = py_pow(first.start.position[d] - second.start.position[d], 2.0);
    if (rssi_detail::meets_threshold(std::sqrt(py_sum(terms, 2)), rssi_threshold))
      return {{0.0, 0.0}};
    return {};
  }
  std::size_t i = 0, j = 0;
  std::vector<Interval> intervals;
  while (i < a.size() && j < b.size()) {
    double left = a[i].start_time;
    if (b[j].start_time > left) left = b[j].start_time;
    if (start_time > left) left = start_time;
    double ea = a[i].start_time + a[i].duration;
    double eb = b[j].start_time + b[j].duration;
    double right = ea;
    if (eb < right) right = eb;
    if (horizon < right) right = horizon;
    if (right >= left) {
      State sa = a[i].state(std::max(0.0, left - a[i].start_time));
      State sb = b[j].state(std::max(0.0, left - b[j].start_time));
      Vec2 dp{sa.position[0] - sb.position[0], sa.position[1] - sb.position[1]};
      Vec2 dv{sa.velocity[0] - sb.velocity[0], sa.velocity[1] - sb.velocity[1]};
      Vec2 da{a[i].acceleration[0] - b[j].acceleration[0],
              a[i].acceleration[1] - b[j].acceleration[1]};
      for (const auto& iv : range_intervals(dp, dv, da, right - left, radius))
        intervals.emplace_back(left + iv.first, left + iv.second);
    }
    if (ea <= eb) i++;
    if (eb <= ea) j++;
  }
  return merge_intervals(std::move(intervals));
}

}  // namespace

double contacts_fma(double a, double b, double c) {
  double aa = std::fabs(a), ab = std::fabs(b);
  if (aa > 1e-100 && aa < 1e100 && ab > 1e-100 && ab < 1e100 && std::fabs(c) < 1e300)
    return std::fma(a, b, c);
  return fma_emul(a, b, c);
}

std::vector<double> polynomial_roots(const std::vector<double>& coefficients_in,
                                     bool check_uncertain) {
  std::vector<double> coefficients = coefficients_in;
  while (coefficients.size() > 1 && coefficients.back() == 0) coefficients.pop_back();
  if (coefficients.size() == 1) return {};
  if (coefficients.size() == 2) {
    double root = -coefficients[0] / coefficients[1];
    if (0 <= root && root <= 1) return {root};
    return {};
  }
  std::vector<double> deriv;
  deriv.reserve(coefficients.size() - 1);
  for (std::size_t i = 1; i < coefficients.size(); ++i)
    deriv.push_back(static_cast<double>(i) * coefficients[i]);
  std::vector<double> critical = polynomial_roots(deriv, false);
  std::vector<double> seeds{0.0, 1.0};
  seeds.insert(seeds.end(), critical.begin(), critical.end());
  std::vector<double> nodes = sorted_set(std::move(seeds));
  std::vector<double> roots;
  std::vector<double> values;
  values.reserve(nodes.size());
  for (double t : nodes) values.push_back(horner_value(coefficients, t));
  for (std::size_t k = 0; k < nodes.size(); ++k) {
    double t = nodes[k], value = values[k];
    if (value == 0) {
      roots.push_back(t);
    } else if (contains(critical, t) && std::fabs(value) < RESIDUAL_TOL) {
      if (check_uncertain) throw ContactUncertain("Near-multiple polynomial root is unresolved");
      roots.push_back(t);
    }
  }
  const std::size_t n = coefficients.size();
  auto evaluate = [&](double x) {
    double value = coefficients[n - 1];
    for (std::size_t k = n - 1; k-- > 0;) value = coefficients[k] + value * x;
    return value;
  };
  for (std::size_t k = 0; k + 1 < nodes.size(); ++k) {
    if (values[k] * values[k + 1] < 0)
      roots.push_back(brentq(evaluate, nodes[k], nodes[k + 1], ROOT_TOL, 1e-14));
  }
  return sorted_set(std::move(roots));
}

std::vector<Interval> range_intervals(const Vec2& position, const Vec2& velocity,
                                      const Vec2& acceleration, double duration, double radius) {
  if (!std::isfinite(duration) || duration < 0 || radius <= 0)
    throw ValueError("Invalid contact duration/range");
  if (duration == 0) {
    double terms[2] = {position[0] * position[0], position[1] * position[1]};
    if (py_sum(terms, 2) <= radius * radius) return {{0.0, 0.0}};
    return {};
  }
  double q[2][3];
  for (int d = 0; d < 2; ++d) {
    q[d][0] = position[d];
    q[d][1] = velocity[d] * duration;
    q[d][2] = 0.5 * acceleration[d] * py_pow(duration, 2.0);
  }
  double c0 = 0.0, c1 = 0.0, c2 = 0.0, c3 = 0.0, c4 = 0.0;
  for (int d = 0; d < 2; ++d) {
    double a0 = q[d][0], a1 = q[d][1], a2 = q[d][2];
    c0 += a0 * a0;
    c1 += a0 * a1 + a1 * a0;
    c2 += mid(a0, a1, a2);
    c3 += a1 * a2 + a2 * a1;
    c4 += a2 * a2;
  }
  double radius2 = py_pow(radius, 2.0);
  std::vector<double> c{c0 - radius2, c1, c2, c3, c4};
  for (double x : c)
    if (!std::isfinite(x)) throw ContactUncertain("Nonfinite contact polynomial");
  double mx = std::fabs(c[0]);
  for (std::size_t k = 1; k < c.size(); ++k)
    if (std::fabs(c[k]) > mx) mx = std::fabs(c[k]);
  double scale = 1.0 > mx ? 1.0 : mx;
  for (double& x : c) x = x / scale;
  bool allzero = true;
  for (double x : c)
    if (x != 0) allzero = false;
  if (allzero) return {{0.0, duration}};
  std::vector<double> roots = polynomial_roots(c);
  for (double root : roots) {
    if (std::fabs(horner_value(c, root)) > RESIDUAL_TOL)
      throw ContactUncertain("Root residual outside numerical policy");
    double r = root;
    double x0 = q[0][0] + r * (q[0][1] + r * q[0][2]);
    double x1 = q[1][0] + r * (q[1][1] + r * q[1][2]);
    if (std::fabs(x0 * x0 + x1 * x1 - radius2) > scale * RESIDUAL_TOL)
      throw ContactUncertain("Reconstructed range residual outside numerical policy");
  }
  std::vector<double> seeds{0.0, 1.0};
  seeds.insert(seeds.end(), roots.begin(), roots.end());
  std::vector<double> nodes = sorted_set(std::move(seeds));
  std::vector<Interval> intervals;
  for (std::size_t k = 0; k + 1 < nodes.size(); ++k) {
    double left = nodes[k], right = nodes[k + 1];
    if (horner_value(c, (left + right) / 2) < 0)
      intervals.emplace_back(left * duration, right * duration);
  }
  for (double root : roots) {
    bool found = false;
    for (const auto& iv : intervals)
      if (iv.first - ROOT_TOL <= root * duration && root * duration <= iv.second + ROOT_TOL) {
        found = true;
        break;
      }
    if (!found) intervals.emplace_back(root * duration, root * duration);
  }
  for (double endpoint : {0.0, 1.0}) {
    if (horner_value(c, endpoint) <= 0) {
      bool found = false;
      for (const auto& iv : intervals)
        if (iv.first <= endpoint * duration && endpoint * duration <= iv.second) {
          found = true;
          break;
        }
      if (!found) intervals.emplace_back(endpoint * duration, endpoint * duration);
    }
  }
  return merge_intervals(std::move(intervals));
}

std::vector<Interval> merge_intervals(std::vector<Interval> intervals) {
  std::stable_sort(intervals.begin(), intervals.end());
  std::vector<Interval> merged;
  for (const auto& [start, end] : intervals) {
    if (start > end) throw ValueError("Reversed interval");
    if (!merged.empty() && start <= merged.back().second) {
      double prev = merged.back().second;
      merged.back().second = prev > end ? prev : end;
    } else {
      merged.emplace_back(start, end);
    }
  }
  return merged;
}

std::vector<MotionPiece> trajectory_pieces(const AgentTrajectory& trajectory, double horizon) {
  std::vector<MotionPiece> pieces = trajectory.pieces;
  if (horizon > trajectory.completion_time) {
    MotionPiece p;
    p.position = trajectory.end.position;
    p.velocity = {0.0, 0.0};
    p.acceleration = {0.0, 0.0};
    p.duration = horizon - trajectory.completion_time;
    p.start_time = trajectory.completion_time;
    pieces.push_back(p);
  }
  return pieces;
}

std::vector<Interval> pair_contacts(const AgentTrajectory& first, const AgentTrajectory& second,
                                    double horizon, double rssi_threshold) {
  return pair_contacts_impl(first, second, horizon, rssi_threshold, 0.0);
}

std::vector<Interval> pair_contacts_suffix(const AgentTrajectory& first,
                                           const AgentTrajectory& second, double horizon,
                                           double rssi_threshold, double start_time) {
  if (!(0 <= start_time && start_time <= horizon))
    throw ValueError("Invalid contact suffix start");
  return pair_contacts_impl(first, second, horizon, rssi_threshold, start_time);
}

}  // namespace top_icc
