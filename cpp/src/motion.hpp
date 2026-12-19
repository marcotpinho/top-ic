// Time-optimal box-bounded double-integrator connections (core/motion/trajectory.py).
#pragma once
#include <memory>
#include <utility>
#include <vector>

#include "types.hpp"

namespace top_icc {

extern const char* const MOTION_VERSION;  // trajectory.VERSION
constexpr double MOTION_TOLERANCE = 1e-8;  // trajectory.TOL

using ConnectionPtr = std::shared_ptr<const Connection>;

// Memoized (bounded, results independent of the cache). Throws MotionError / ValueError like Python.
ConnectionPtr connect(const State& start, const State& end, const MotionLimits& limits);
// Uncached computation (Python connect.__wrapped__).
Connection connect_uncached(const State& start, const State& end, const MotionLimits& limits);
void clear_connect_cache();

bool validate_connection(const Connection& connection, const State& start, const State& end,
                         const MotionLimits& limits, double tolerance = 2e-7);

// Helpers exposed for validation and reuse.
struct AxisPhase {
  double duration;
  double acceleration;
};
struct AxisPattern {  // tuple of (duration, acceleration), at most 3 phases
  AxisPhase phase[3];
  int count = 0;
};

std::pair<double, double> motion_bounds(double T, double v0, double v1, double V, double A);
std::vector<double> motion_roots(double a, double b, double c);
std::vector<double> motion_candidates(double x, double v0, double v1, double V, double A);
std::pair<std::vector<double>, std::vector<double>> axis_profile(double T, double x, double v0,
                                                                  double v1, double V, double A);
std::pair<double, double> integrate_axis(double v0, const AxisPattern& phases);
// Returns false when Python returns None.
bool valid_axis_pattern(const AxisPhase* phases, int n, double T, double x, double v0, double v1,
                        double V, double A, AxisPattern& out);
std::vector<AxisPattern> classical_patterns(double T, double x, double v0, double v1, double V, double A);
std::vector<AxisPattern> synchronization_patterns(double T, double x, double v0, double v1, double V,
                                                  double A);
bool axis_pattern(double T, double x, double v0, double v1, double V, double A, AxisPattern& out);
double pattern_acceleration(const AxisPattern& pattern, double t);

}  // namespace top_icc
