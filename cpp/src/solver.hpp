// Team ICC optimization entry point (mirrors core/application/solver.py::run_optimization and
// core/problem/environment.py::smoke_problem).
#pragma once
#include "config.hpp"
#include "problem.hpp"
#include "record_mode.hpp"
#include "statistics.hpp"

namespace top_icc {

// Adds the automatic waypoint workspace when missing, rejects unknown disabled neighborhoods (ValueError) and runs
// Runner(problem, config).run().
RunResult run_optimization(const Problem& problem, Config config, RecordMode record_mode = RecordMode::Full);

// environment.smoke_problem(agents) (three tasks, budget 14 s per agent).
Problem smoke_problem(int agents = 1);

}  // namespace top_icc
