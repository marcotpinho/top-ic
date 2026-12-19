// Harness of run_top_cc.py: instance loading, seeds, search under limits, metrics, result files.
// Variant is the extension point: native defaults here, the matched mode overrides the virtuals.
#pragma once
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "archive.hpp"
#include "environment.hpp"
#include "evaluator_iface.hpp"
#include "json.hpp"
#include "solution.hpp"

namespace top_icc::cc {

struct Options {
  std::string instance, output_dir;
  double comm_range = 0.0;
  double speed = 3.0;
  std::uint64_t seed = 42;
  double max_seconds = 600.0;
  double max_cpu_seconds = 0.0;         // <= 0: no CPU limit
  long long max_evaluations = -1;       // < 0: no cap
  long long max_iterations = -1;        // < 0: not set (internal cap 1e9 as in Python)
  int archive_size = 40;
  std::string algorithm = "unique_vis";
  bool connected_convoy_seed = false;
  double deadline_lead = 0.0;
  bool matched = false;
  bool reward_only = false;
  bool compact_artifacts = false;
};

// _metrics of the Python harness for one solution.
struct Metrics {
  std::vector<double> score;
  std::vector<std::vector<int>> paths;  // Python-signed indices (-1 start, -2 end)
  std::vector<int> visited_task_indices;
  double reward = 0.0;
  std::vector<double> path_lengths, completion_times;
  double mean_completion_time = 0.0;
  bool budget_valid = false;
  bool constant_connected = false;
  bool has_kinematic = false;  // matched mode attaches the physical evaluation
  Json kinematic_solution;
  Json to_json() const;
};

Metrics compute_metrics(const Solution& solution, const Instance& instance, double radius);

class Variant {
 public:
  virtual ~Variant() = default;

  virtual std::string algorithm_name() const { return "TOPCC-native"; }
  virtual std::string objective_mode() const { return "reward_rssi_length"; }
  virtual Json matched_protocol() const { return Json(); }  // null for native
  virtual bool reward_only() const { return false; }

  virtual std::unique_ptr<Archive> make_archive(const Config& config) const;
  virtual std::unique_ptr<EvaluatorBase> make_evaluator(const Instance& instance, const Options& options) const;

  // Whether a front solution counts for the archive_history snapshots (native: budget-valid and connected).
  virtual bool snapshot_feasible(const Solution& solution, const Instance& instance, const Options& options) const;

  // Runs inside the stop-controlled search before Runner::run (matched: common direct seed).
  virtual void before_search(const Instance& instance, EvaluatorBase& evaluator, Archive& archive) {}

  // Adjusts the metrics row of a saved solution after the final re-evaluation (matched: physical feasibility).
  virtual void adjust_metrics(const Solution& source, Metrics& row, EvaluatorBase& evaluator) const {}
};

// Runs the whole harness; returns the process exit status.
int run_top_cc(const Options& options, Variant& variant);

}  // namespace top_icc::cc
