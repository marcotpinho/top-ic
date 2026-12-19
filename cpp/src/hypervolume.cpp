#include "hypervolume.hpp"

#include <algorithm>
#include <cmath>

#include "types.hpp"

namespace top_icc {

namespace {
inline double py_min2(double a, double b) { return b < a ? b : a; }
inline double py_max2(double a, double b) { return b > a ? b : a; }
}  // namespace

double normalize_objective(double value, double reference) {
  if (!std::isfinite(value) || value < 0.0)
    throw ValueError("Hypervolume objective must be finite and nonnegative");
  if (!std::isfinite(reference) || reference <= 0.0)
    throw ValueError("Hypervolume objective reference must be finite and positive");
  return value / (reference + value);
}

double hypervolume_2d(const std::vector<std::array<double, 2>>& points) {
  std::vector<std::array<double, 2>> bounded;
  for (const auto& p : points) {
    double x = p[0], y = p[1];
    if (x <= 1.0 && y <= 1.0)
      bounded.push_back({py_max2(0.0, py_min2(x, 1.0)), py_max2(0.0, py_min2(y, 1.0))});
  }
  std::sort(bounded.begin(), bounded.end(), [](const auto& a, const auto& b) {
    return a[0] != b[0] ? a[0] < b[0] : a[1] < b[1];
  });
  bounded.erase(std::unique(bounded.begin(), bounded.end(),
                            [](const auto& a, const auto& b) { return a[0] == b[0] && a[1] == b[1]; }),
                bounded.end());
  double area = 0.0;
  double best_y = 1.0;
  double previous_x = 0.0;
  for (const auto& p : bounded) {
    double x = p[0], y = p[1];
    area += py_max2(0.0, x - previous_x) * (1.0 - best_y);
    best_y = py_min2(best_y, y);
    previous_x = x;
  }
  area += py_max2(0.0, 1.0 - previous_x) * (1.0 - best_y);
  return area;
}

double hypervolume_2d(const std::vector<std::pair<double, double>>& points) {
  std::vector<std::array<double, 2>> v;
  v.reserve(points.size());
  for (const auto& p : points) v.push_back({p.first, p.second});
  return hypervolume_2d(v);
}

}  // namespace top_icc
