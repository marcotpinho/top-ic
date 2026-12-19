// Harness geometry helpers: piecewise-linear constant-speed paths and exact continuous connectivity
// (_path_geometry, _position, _connected, _constant_connectivity of the Python harness).
#pragma once
#include <array>
#include <vector>

#include "environment.hpp"

namespace top_icc::cc {

using Point = std::array<double, 2>;

struct Geometry {
  std::vector<Point> points;
  std::vector<double> times;  // cumulative arrival times, times[0] = 0
  double length = 0.0;
};

Geometry path_geometry(const std::vector<int>& path, const Environment& env, double speed);
Point position_at(const Geometry& g, double time);
bool constant_connectivity(const std::vector<Geometry>& geometries, double radius);

}  // namespace top_icc::cc
