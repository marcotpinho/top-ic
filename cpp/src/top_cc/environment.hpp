// Problem data of a TOP-CC run (mirrors topcc/environment.py and the harness _problem).
// Point indices: tasks 0..T-1, end = T, start = T+1 (Python -2 and -1).
#pragma once
#include <string>
#include <vector>

#include "json.hpp"

namespace top_icc::cc {

struct Environment {
  int tasks = 0;
  std::vector<double> x, y, rvalues;  // size tasks + 2
  std::vector<double> dist;           // (tasks + 2)^2, euclidean
  int points() const { return tasks + 2; }
  int end_index() const { return tasks; }
  int begin_index() const { return tasks + 1; }
  double d(int i, int j) const { return dist[static_cast<std::size_t>(i) * (tasks + 2) + j]; }
  // Python-style signed index used in JSON output (-1 start, -2 end).
  int python_index(int i) const { return i == begin_index() ? -1 : (i == end_index() ? -2 : i); }
};

struct ProblemContext {
  int begin = 0, end = 0, num_agents = 0;
  std::vector<double> budget, speeds;
};

struct Instance {
  Json raw;
  Environment env;
  ProblemContext ctx;
  std::vector<double> budgets;
  std::vector<double> speeds;
};

Instance load_instance(const std::string& path, double speed);

}  // namespace top_icc::cc
