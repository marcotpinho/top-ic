// Problem instance (mirrors entities/problem/Problem.py + core/problem/environment.py).
#pragma once
#include <string>
#include <vector>

#include <memory>

#include "distances.hpp"
#include "json.hpp"
#include "types.hpp"

namespace top_icc {

struct Problem {
  std::vector<Task> tasks;
  Vec2 start{0, 0};
  Vec2 end{0, 0};
  std::vector<double> time_budgets;  // seconds or distance, see budget_unit
  std::vector<MotionLimits> limits;
  std::vector<Vec2> initial_velocities;
  std::string name = "instance";
  int schema_version = 1;
  std::string budget_unit = "seconds";

  int num_agents() const { return static_cast<int>(time_budgets.size()); }
  const std::vector<double>& budget_limits() const { return time_budgets; }
  const Task* find_task(const std::string& id) const;  // nullptr if absent
  // Shared lazily built cache (Problem.distances in the variant); built on first use, shared by copies made afterwards.
  FixedPointDistances& distances() const;
  mutable std::shared_ptr<FixedPointDistances> distances_;

  // Implemented in problem.cpp
  void finalize();  // __post_init__: validation, zero initial velocity -> moving_velocity
  std::vector<double> route_lengths(const Routes& routes) const;
  std::vector<double> budget_usage(const Routes& routes, const std::vector<double>& completion_times) const;
  bool budgets_satisfied(const Routes& routes, const std::vector<double>& completion_times,
                         double tolerance = 0.0) const;
  static Problem from_json(const Json& data);  // problem_from_dict
  Json to_json() const;                        // problem_to_dict
  static Problem load(const std::string& path);
};

}  // namespace top_icc
