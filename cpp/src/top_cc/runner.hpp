// MOVNS main loop (topcc/runner.py).
#pragma once
#include <array>
#include <vector>

#include "archive.hpp"
#include "environment.hpp"
#include "evaluator_iface.hpp"
#include "operators.hpp"
#include "stop.hpp"

namespace top_icc::cc {

struct NeighborhoodRow {
  bool search = false;  // phase "search" (else "initialization")
  long long iteration = 0;
  int neighborhood_id = 0;
  std::size_t candidates = 0;
  double elapsed_seconds = 0.0;
};

class Runner {
 public:
  Runner(long long max_iterations, Archive& archive, const Neighborhood& neighborhood, const Instance& instance,
         EvaluatorBase& evaluator, Rng& rng, const StopControl& stop)
      : archive_(archive), neighborhood_(neighborhood), instance_(instance), evaluator_(evaluator), rng_(rng),
        stop_(stop), max_iterations_(max_iterations) {}

  // Runs until max_iterations (returns normally; iteration_limit_reached() set) or throws SearchStop.
  void run();

  std::vector<std::array<double, 2>> log;  // (max reward, max rssi) after every archive update in the loop
  std::vector<NeighborhoodRow> neighborhood_log;
  long long iterations_completed = 0;
  bool iteration_limit_reached() const { return iteration_limit_reached_; }

 private:
  Archive& archive_;
  const Neighborhood& neighborhood_;
  const Instance& instance_;
  EvaluatorBase& evaluator_;
  Rng& rng_;
  const StopControl& stop_;
  long long max_iterations_;
  bool iteration_limit_reached_ = false;
  void save_statistics();
};

}  // namespace top_icc::cc
