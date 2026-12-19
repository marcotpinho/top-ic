#include "solver.hpp"

#include <algorithm>
#include <set>

#include "neighborhood.hpp"
#include "runner.hpp"

namespace top_icc {

namespace {

std::string py_repr_str(const std::string& s) {
  bool has_single = s.find('\'') != std::string::npos, has_double = s.find('"') != std::string::npos;
  char quote = (has_single && !has_double) ? '"' : '\'';
  std::string out(1, quote);
  for (unsigned char c : s) {
    if (c == static_cast<unsigned char>(quote) || c == '\\') {
      out += '\\';
      out += static_cast<char>(c);
    } else if (c == '\n') out += "\\n";
    else if (c == '\r') out += "\\r";
    else if (c == '\t') out += "\\t";
    else if (c < 0x20 || c == 0x7f) {
      char b[8];
      std::snprintf(b, sizeof b, "\\x%02x", c);
      out += b;
    } else out += static_cast<char>(c);
  }
  out += quote;
  return out;
}

}  // namespace

RunResult run_optimization(const Problem& problem, Config config, RecordMode record_mode) {
  if (!config.waypoint_workspace.has_value()) {
    std::vector<Vec2> points{problem.start, problem.end};
    for (const Task& t : problem.tasks) points.push_back(t.position);
    if (config.waypoint_steps.empty()) throw ValueError("max() iterable argument is empty");
    double max_step = *std::max_element(config.waypoint_steps.begin(), config.waypoint_steps.end());
    double margin = std::max(config.comm_range, max_step);
    double xmin = points[0][0], xmax = points[0][0], ymin = points[0][1], ymax = points[0][1];
    for (const Vec2& p : points) {
      xmin = std::min(xmin, p[0]);
      xmax = std::max(xmax, p[0]);
      ymin = std::min(ymin, p[1]);
      ymax = std::max(ymax, p[1]);
    }
    config.waypoint_workspace = std::array<double, 4>{xmin - margin, xmax + margin, ymin - margin, ymax + margin};
    config.finalize();
  }
  std::set<std::string> unknown;
  const auto& icc = Neighborhood::ICC();
  for (const std::string& name : config.disabled)
    if (std::find(icc.begin(), icc.end(), name) == icc.end()) unknown.insert(name);
  if (!unknown.empty()) {
    std::string list = "[";
    bool first = true;
    for (const std::string& name : unknown) {
      if (!first) list += ", ";
      list += py_repr_str(name);
      first = false;
    }
    list += "]";
    throw ValueError("Unknown disabled neighborhoods: " + list);
  }
  Runner runner(problem, std::move(config));
  runner.set_record_mode(record_mode);
  return runner.run();
}

Problem smoke_problem(int agents) {
  Problem p;
  p.tasks = {Task{"a", {2.0, 2.0}, 5.0}, Task{"b", {4.0, -1.0}, 8.0}, Task{"c", {6.0, 2.0}, 3.0}};
  p.start = {0.0, 0.0};
  p.end = {8.0, 0.0};
  p.time_budgets.assign(static_cast<std::size_t>(agents), 14.0);
  p.limits.assign(static_cast<std::size_t>(agents), MotionLimits{});
  p.initial_velocities.assign(static_cast<std::size_t>(agents), Vec2{0.0, 0.0});
  p.name = "smoke";
  p.finalize();
  return p;
}

}  // namespace top_icc
