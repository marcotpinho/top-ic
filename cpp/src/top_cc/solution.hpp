// Solution encoding (topcc/solution.py): agents x tasks matrix, positive = visited (magnitude = order).
#pragma once
#include <limits>
#include <vector>

#include "environment.hpp"
#include "rng.hpp"

namespace top_icc::cc {

struct Solution {
  const ProblemContext* ctx = nullptr;
  int agents = 0, tasks = 0;
  std::vector<double> paths;  // row-major agents x tasks
  std::vector<double> score;  // native: (reward, rssi, -max_length)
  double crowding_distance = -1.0;
  bool visited = false;
  // Used by constraint-aware (matched) dominance; Python getattr default is +inf for fresh copies.
  double constraint_violation = std::numeric_limits<double>::infinity();

  Solution() = default;
  Solution(const ProblemContext* c, int num_tasks, std::vector<double> p, std::vector<double> s = {-1, -1, -1})
      : ctx(c), agents(c->num_agents), tasks(num_tasks), paths(std::move(p)), score(std::move(s)) {}

  double& at(int agent, int task) { return paths[static_cast<std::size_t>(agent) * tasks + task]; }
  double at(int agent, int task) const { return paths[static_cast<std::size_t>(agent) * tasks + task]; }

  // Task indices with positive value, ordered by value (visit order).
  std::vector<int> sorted_nodes(int agent) const;
  // Per-agent node sequences including begin and end point indices.
  std::vector<std::vector<int>> get_solution_paths() const;

  // Python Solution.copy(): same matrix and score, fresh visited / crowding / violation.
  Solution copy() const {
    Solution s;
    s.ctx = ctx;
    s.agents = agents;
    s.tasks = tasks;
    s.paths = paths;
    s.score = score;
    return s;
  }
};

// Solution.dominates of the native solver (equal scores dominate in both directions).
bool native_dominates(const Solution& a, const Solution& b);
using DominatesFn = bool (*)(const Solution&, const Solution&);

// Random initial solution: uniform unique assignment, then budget bounding (Solution.__init__ with paths=None).
Solution make_initial_solution(const ProblemContext& ctx, const Environment& env, Rng& rng);

}  // namespace top_icc::cc
