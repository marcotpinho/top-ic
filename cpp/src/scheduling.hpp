// Route timing from consecutive kinematic connections (core/evaluation/scheduling.py).
#pragma once
#include <utility>
#include <vector>

#include "problem.hpp"
#include "types.hpp"

namespace top_icc {

struct ScheduleResult {
  std::vector<std::vector<std::pair<double, double>>> timing;  // per agent, per visit (arrival, departure)
  std::vector<std::vector<double>> durations;                  // per agent, per connector
};

ScheduleResult schedule(const Routes& routes, const Problem& problem);

}  // namespace top_icc
