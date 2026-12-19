// Exact two-objective hypervolume (mirrors core/search/hypervolume.py).
#pragma once
#include <array>
#include <utility>
#include <vector>

namespace top_icc {

double normalize_objective(double value, double reference);  // throws ValueError
double hypervolume_2d(const std::vector<std::array<double, 2>>& points);
double hypervolume_2d(const std::vector<std::pair<double, double>>& points);

}  // namespace top_icc
