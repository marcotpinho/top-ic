#include "motion.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <unordered_map>

namespace top_icc {

const char* const MOTION_VERSION = "kop-patterns-1-geometric-heading";

namespace {

constexpr double TOL = 1e-8;

// float ** y with CPython's OverflowError on finite operands.
inline double pw(double x, double y) {
  double r = py_pow(x, y);
  if (std::isinf(r) && std::isfinite(x) && std::isfinite(y))
    throw std::overflow_error("(34, 'Numerical result out of range')");
  return r;
}
inline double sq(double x) { return pw(x, 2.0); }

void sort_unique(std::vector<double>& v) {
  std::sort(v.begin(), v.end());
  v.erase(std::unique(v.begin(), v.end()), v.end());
}

}  // namespace

std::pair<double, double> motion_bounds(double T, double v0, double v1, double V, double A) {
  double dv = v1 - v0;
  double upper = T <= (2 * V - v0 - v1) / A
                     ? (v0 + v1) * T / 2 + A * T * T / 4 - dv * dv / (4 * A)
                     : V * T - (sq(V - v0) + sq(V - v1)) / (2 * A);
  double lower = T <= (2 * V + v0 + v1) / A
                     ? (v0 + v1) * T / 2 - A * T * T / 4 + dv * dv / (4 * A)
                     : -V * T + (sq(V + v0) + sq(V + v1)) / (2 * A);
  return {lower, upper};
}

std::vector<double> motion_roots(double a, double b, double c) {
  if (std::fabs(a) < 1e-14) {
    if (std::fabs(b) < 1e-14) return {};
    return {-c / b};
  }
  double discriminant = b * b - 4 * a * c;
  if (discriminant < -1e-10) return {};
  double r = std::sqrt(std::max(0.0, discriminant));
  return {(-b - r) / (2 * a), (-b + r) / (2 * a)};
}

std::vector<double> motion_candidates(double x, double v0, double v1, double V, double A) {
  double dv = v1 - v0;
  std::vector<double> out;
  out.reserve(9);
  out.push_back(std::fabs(dv) / A);
  out.push_back((2 * V - v0 - v1) / A);
  out.push_back((2 * V + v0 + v1) / A);
  out.push_back((x + (sq(V - v0) + sq(V - v1)) / (2 * A)) / V);
  out.push_back(((sq(V + v0) + sq(V + v1)) / (2 * A) - x) / V);
  for (double r : motion_roots(A / 4, (v0 + v1) / 2, -dv * dv / (4 * A) - x)) out.push_back(r);
  for (double r : motion_roots(-A / 4, (v0 + v1) / 2, dv * dv / (4 * A) - x)) out.push_back(r);
  return out;
}

std::pair<std::vector<double>, std::vector<double>> axis_profile(double T, double x, double v0,
                                                                  double v1, double V, double A) {
  auto [lower, upper] = motion_bounds(T, v0, v1, V, A);
  double ratio = std::fabs(upper - lower) < 1e-12 ? 0.5 : (x - lower) / (upper - lower);
  if (!(-TOL <= ratio && ratio <= 1 + TOL)) throw MotionError("Unresolved envelope interpolation");
  ratio = std::min(1.0, std::max(0.0, ratio));
  std::vector<double> times{0.0, T};
  for (double sign : {1.0, -1.0}) {
    double lines[3][2] = {{sign * V, 0.0}, {v0, sign * A}, {v1 + sign * A * T, -sign * A}};
    for (int i = 0; i < 3; ++i)
      for (int j = 0; j < i; ++j)
        if (lines[i][1] != lines[j][1]) {
          double t = (lines[j][0] - lines[i][0]) / (lines[i][1] - lines[j][1]);
          if (1e-12 < t && t < T - 1e-12) times.push_back(t);
        }
  }
  sort_unique(times);
  std::vector<double> speeds;
  speeds.reserve(times.size());
  for (double t : times) {
    double lo = std::max(std::max(-V, v0 - A * t), v1 - A * (T - t));
    double hi = std::min(std::min(V, v0 + A * t), v1 + A * (T - t));
    speeds.push_back((1 - ratio) * lo + ratio * hi);
  }
  return {times, speeds};
}

std::pair<double, double> integrate_axis(double v0, const AxisPattern& phases) {
  double position = 0.0;
  double velocity = v0;
  for (int k = 0; k < phases.count; ++k) {
    double duration = phases.phase[k].duration, acceleration = phases.phase[k].acceleration;
    position += velocity * duration + 0.5 * acceleration * duration * duration;
    velocity += acceleration * duration;
  }
  return {position, velocity};
}

bool valid_axis_pattern(const AxisPhase* phases, int n, double T, double x, double v0, double v1,
                        double V, double A, AxisPattern& out) {
  for (int k = 0; k < n; ++k)
    if (phases[k].duration < -1e-9) return false;
  AxisPattern normalized;
  for (int k = 0; k < n; ++k)
    if (phases[k].duration > 1e-12)
      normalized.phase[normalized.count++] = {std::max(0.0, phases[k].duration), phases[k].acceleration};
  double durs[3];
  for (int k = 0; k < normalized.count; ++k) durs[k] = normalized.phase[k].duration;
  if (std::fabs(py_sum(durs, normalized.count) - T) > 2e-7) return false;
  double velocity = v0;
  for (int k = 0; k < normalized.count; ++k) {
    double duration = normalized.phase[k].duration, acceleration = normalized.phase[k].acceleration;
    if (std::fabs(acceleration) > A + 1e-9) return false;
    double tail = velocity + acceleration * duration;
    if (std::max(std::fabs(velocity), std::fabs(tail)) > V + 2e-7) return false;
    velocity = tail;
  }
  auto [displacement, vend] = integrate_axis(v0, normalized);
  if (std::fabs(displacement - x) > 2e-7 || std::fabs(vend - v1) > 2e-7) return false;
  out = normalized;
  return true;
}

namespace {

// Visits classical patterns in Python's generator order; stops when f returns true.
template <class F>
bool each_classical(double T, double x, double v0, double v1, double V, double A, F&& f) {
  double delta = v1 - v0;
  for (double acceleration : {A, -A}) {
    double discriminant = acceleration * acceleration * T * T + 2 * (v1 + v0) * acceleration * T -
                          4 * acceleration * x - delta * delta;
    if (discriminant < -1e-9) continue;
    double root = std::sqrt(std::max(0.0, discriminant));
    for (double branch : {-1.0, 1.0}) {
      double t1 = (acceleration * T + delta + branch * root) / (2 * acceleration);
      double t2 = -branch * root / acceleration;
      double t3 = (acceleration * T - delta + branch * root) / (2 * acceleration);
      AxisPhase ph[3] = {{t1, acceleration}, {t2, 0.0}, {t3, -acceleration}};
      AxisPattern p;
      if (valid_axis_pattern(ph, 3, T, x, v0, v1, V, A, p) && f(p)) return true;
    }
  }
  return false;
}

template <class F>
bool each_synchronization(double T, double x, double v0, double v1, double V, double A, F&& f) {
  double delta = v1 - v0;
  for (double acceleration : {A, -A}) {
    double accelerated_time = delta / acceleration;
    double t2 = T - accelerated_time;
    if (accelerated_time < -1e-9 || t2 < -1e-9) continue;
    double t1;
    if (std::fabs(t2) <= 1e-12) {
      if (std::fabs(x - (v0 * T + 0.5 * acceleration * T * T)) > 2e-7) continue;
      t1 = 0.0;
    } else {
      t1 = (x - v0 * T - 0.5 * acceleration * accelerated_time * accelerated_time) / (acceleration * t2);
    }
    double t3 = accelerated_time - t1;
    AxisPhase ph[3] = {{t1, acceleration}, {t2, 0.0}, {t3, acceleration}};
    AxisPattern p;
    if (valid_axis_pattern(ph, 3, T, x, v0, v1, V, A, p) && f(p)) return true;
  }
  return false;
}

}  // namespace

std::vector<AxisPattern> classical_patterns(double T, double x, double v0, double v1, double V, double A) {
  std::vector<AxisPattern> out;
  each_classical(T, x, v0, v1, V, A, [&](const AxisPattern& p) { out.push_back(p); return false; });
  return out;
}

std::vector<AxisPattern> synchronization_patterns(double T, double x, double v0, double v1, double V,
                                                  double A) {
  std::vector<AxisPattern> out;
  each_synchronization(T, x, v0, v1, V, A, [&](const AxisPattern& p) { out.push_back(p); return false; });
  return out;
}

bool axis_pattern(double T, double x, double v0, double v1, double V, double A, AxisPattern& out) {
  auto take = [&](const AxisPattern& p) { out = p; return true; };
  return each_classical(T, x, v0, v1, V, A, take) || each_synchronization(T, x, v0, v1, V, A, take);
}

double pattern_acceleration(const AxisPattern& pattern, double t) {
  double elapsed = 0.0;
  for (int k = 0; k < pattern.count; ++k) {
    double duration = pattern.phase[k].duration;
    if (t <= elapsed + duration + 1e-12) return pattern.phase[k].acceleration;
    elapsed += duration;
  }
  if (pattern.count == 0) throw std::out_of_range("list index out of range");
  return pattern.phase[pattern.count - 1].acceleration;
}

bool validate_connection(const Connection& connection, const State& start, const State& end,
                         const MotionLimits& limits, double tolerance) {
  if ((start.velocity[0] == 0.0 && start.velocity[1] == 0.0) ||
      (end.velocity[0] == 0.0 && end.velocity[1] == 0.0))
    throw MotionError("Boundary velocity must be nonzero");
  // Python max() over a generator: keeps the first element unless a later one is greater.
  auto pymax4 = [](const double (&d)[4]) {
    double m = d[0];
    for (int k = 1; k < 4; ++k)
      if (d[k] > m) m = d[k];
    return m;
  };
  State state = start;
  double elapsed = 0.0;
  for (const MotionPiece& piece : connection.pieces) {
    if (piece.duration <= 0 || !std::isfinite(piece.duration)) throw MotionError("Invalid motion duration");
    double d[4] = {std::fabs(state.position[0] - piece.position[0]),
                   std::fabs(state.position[1] - piece.position[1]),
                   std::fabs(state.velocity[0] - piece.velocity[0]),
                   std::fabs(state.velocity[1] - piece.velocity[1])};
    if (pymax4(d) > tolerance) throw MotionError("Discontinuous motion");
    if (std::fabs(piece.start_time - elapsed) > tolerance) throw MotionError("Discontinuous time");
    State tail = piece.state(piece.duration);
    vector2(tail.position[0], tail.position[1]);
    vector2(tail.velocity[0], tail.velocity[1]);
    for (int k = 0; k < 2; ++k) {
      if (std::max(std::fabs(piece.velocity[k]), std::fabs(tail.velocity[k])) > limits.velocity[k] + tolerance ||
          std::fabs(piece.acceleration[k]) > limits.acceleration[k] + tolerance)
        throw MotionError("Continuous motion bound violated");
    }
    state = tail;
    elapsed += piece.duration;
  }
  double e[4] = {std::fabs(state.position[0] - end.position[0]), std::fabs(state.position[1] - end.position[1]),
                 std::fabs(state.velocity[0] - end.velocity[0]), std::fabs(state.velocity[1] - end.velocity[1])};
  if (std::fabs(elapsed - connection.duration) > tolerance || pymax4(e) > tolerance)
    throw MotionError("Endpoint/duration residual exceeds tolerance");
  return true;
}

Connection connect_uncached(const State& start, const State& end, const MotionLimits& limits) {
  for (const Vec2* vel : {&start.velocity, &end.velocity}) {
    if ((*vel)[0] == 0.0 && (*vel)[1] == 0.0) throw MotionError("Boundary velocity must be nonzero");
    for (int d = 0; d < 2; ++d)
      if (std::fabs((*vel)[d]) > limits.velocity[d] + 1e-10) throw MotionError("Boundary velocity outside limits");
  }
  if (start == end) return Connection{{}, 0.0};

  struct Axis { double x, v0, v1, V, A; };
  Axis axes[2];
  for (int d = 0; d < 2; ++d)
    axes[d] = {end.position[d] - start.position[d], start.velocity[d], end.velocity[d],
               limits.velocity[d], limits.acceleration[d]};

  std::vector<double> candidates{0.0};
  for (const Axis& ax : axes)
    for (double t : motion_candidates(ax.x, ax.v0, ax.v1, ax.V, ax.A))
      if (std::isfinite(t) && t >= 0) candidates.push_back(t == 0 ? 0.0 : t);
  sort_unique(candidates);

  bool found = false;
  double duration = 0.0;
  AxisPattern patterns[2];
  for (double t : candidates) {
    AxisPattern p0, p1;
    if (!axis_pattern(t, axes[0].x, axes[0].v0, axes[0].v1, axes[0].V, axes[0].A, p0)) continue;
    if (!axis_pattern(t, axes[1].x, axes[1].v0, axes[1].v1, axes[1].V, axes[1].A, p1)) continue;
    found = true;
    duration = t;
    patterns[0] = p0;
    patterns[1] = p1;
    break;
  }
  if (!found || duration < 1e-12) throw MotionError("No numerically resolved common duration");

  std::vector<double> times{0.0, duration};
  for (const AxisPattern& pattern : patterns) {
    double elapsed = 0.0;
    for (int k = 0; k < pattern.count; ++k) {
      elapsed += pattern.phase[k].duration;
      if (1e-12 < elapsed && elapsed < duration - 1e-12) times.push_back(elapsed);
    }
  }
  sort_unique(times);

  State state = start;
  Connection result;
  result.pieces.reserve(times.size());
  for (std::size_t k = 0; k + 1 < times.size(); ++k) {
    double t0 = times[k], t1 = times[k + 1];
    double h = t1 - t0;
    if (h < 1e-12) continue;
    double midpoint = (t0 + t1) / 2;
    Vec2 a{pattern_acceleration(patterns[0], midpoint), pattern_acceleration(patterns[1], midpoint)};
    MotionPiece piece{state.position, state.velocity, a, h, t0};
    result.pieces.push_back(piece);
    state = piece.state(h);
    vector2(state.position[0], state.position[1]);
    vector2(state.velocity[0], state.velocity[1]);
  }
  result.duration = duration;
  validate_connection(result, start, end, limits);
  return result;
}

namespace {

using Key = std::array<std::uint64_t, 14>;
struct KeyHash {
  std::size_t operator()(const Key& k) const {
    std::uint64_t h = 0x9E3779B97F4A7C15ull;
    for (std::uint64_t v : k) {
      h ^= v + 0x9E3779B97F4A7C15ull + (h << 6) + (h >> 2);
      h *= 0xff51afd7ed558ccdull;
      h ^= h >> 32;
    }
    return static_cast<std::size_t>(h);
  }
};
using Map = std::unordered_map<Key, ConnectionPtr, KeyHash>;
constexpr std::size_t CACHE_GENERATION = 25000;
thread_local Map g_cur, g_old;

Key make_key(const State& s, const State& e, const MotionLimits& l) {
  double v[14] = {s.position[0], s.position[1], s.velocity[0], s.velocity[1], e.position[0],
                  e.position[1], e.velocity[0], e.velocity[1], l.velocity[0], l.velocity[1],
                  l.acceleration[0], l.acceleration[1], 0.0, 0.0};
  Key k;
  for (int i = 0; i < 12; ++i) std::memcpy(&k[i], &v[i], 8);
  k[12] = k[13] = 0;
  return k;
}

}  // namespace

void clear_connect_cache() {
  g_cur.clear();
  g_old.clear();
}

ConnectionPtr connect(const State& start, const State& end, const MotionLimits& limits) {
  Key key = make_key(start, end, limits);
  if (auto it = g_cur.find(key); it != g_cur.end()) return it->second;
  if (auto it = g_old.find(key); it != g_old.end()) {
    ConnectionPtr p = it->second;
    g_cur.emplace(key, p);
    return p;
  }
  ConnectionPtr p = std::make_shared<const Connection>(connect_uncached(start, end, limits));
  if (g_cur.size() >= CACHE_GENERATION) {
    g_old = std::move(g_cur);
    g_cur.clear();
  }
  g_cur.emplace(key, p);
  return p;
}

}  // namespace top_icc
