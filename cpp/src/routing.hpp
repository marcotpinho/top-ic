// Route helpers: core/problem/config.py (moving_velocity, velocity_menu), core/routing/*.
#pragma once
#include <optional>
#include <vector>

#include "config.hpp"
#include "problem.hpp"
#include "solution.hpp"
#include "types.hpp"

namespace top_icc {

Vec2 moving_velocity(const MotionLimits& limits, const Vec2& start, const Vec2& end);
// Sorted unique tuples, like tuple(sorted(set)).
std::vector<Vec2> velocity_menu(const MotionLimits& limits, const Config& config);

std::optional<Vec2> unit_vector(const Vec2& v);  // headings._unit
double speed_fraction(const Vec2& velocity, const MotionLimits& limits);  // headings._speed_fraction
Vec2 geometric_velocity(const Route& route, int index, const MotionLimits& limits, double fraction);
Solution align_headings(const Solution& solution, const Problem& problem);

Solution direct_solution(const Problem& problem);
Solution decode_structural(const Solution& solution, const Problem& problem);

}  // namespace top_icc
