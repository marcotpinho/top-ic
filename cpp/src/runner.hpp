// Search coordinator state (mirrors entities/search/Runner.py). Declarations are frozen; implementation in runner.cpp.
// Free functions in other modules (archive_updates, repair, search_loop, seed_construction, statistics) take `Runner&`.
#pragma once
#include <memory>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#include "archive.hpp"
#include "config.hpp"
#include "counter.hpp"
#include "evaluator.hpp"
#include "history.hpp"
#include "minimal_record.hpp"
#include "json.hpp"
#include "neighborhood.hpp"
#include "problem.hpp"
#include "profiling.hpp"
#include "pyrandom.hpp"
#include "solution.hpp"

namespace top_icc {

// dict[str, Counter] with insertion order and setdefault.
class CounterMap {
 public:
  Counter& operator[](const std::string& key) {
    auto it = map_.find(key);
    if (it != map_.end()) return it->second;
    order_.push_back(key);
    return map_[key];
  }
  const std::vector<std::string>& keys() const { return order_; }
  const Counter& at(const std::string& key) const { return map_.at(key); }
  bool contains(const std::string& key) const { return map_.count(key) != 0; }

 private:
  std::vector<std::string> order_;
  std::unordered_map<std::string, Counter> map_;
};

constexpr double HYPERVOLUME_REFERENCE_SPEED = 3.0;

struct RunResult;  // statistics.hpp

class Runner {
 public:
  Runner(Problem problem, Config config);

  Problem problem;
  Config config;
  PyRandom rng;
  Evaluator evaluator;
  Neighborhood neighborhood;
  SearchProfile profile;
  Archive archive;
  Counter counts;
  CounterMap by_family;
  std::unordered_set<std::uint64_t> seen;            // 64-bit digests of Solution::key (duplicate detection)
  std::vector<AcceptedRow> history;                  // accepted_history rows
  std::vector<ObjectiveRow> objective_history;
  std::vector<BudgetRepairRow> budget_repairs;
  std::optional<Solution> active_base;
  std::optional<std::string> active_base_source;
  std::vector<RepairRow> repair_history;
  std::vector<MetricsRow> metrics_history;
  std::vector<InitializationRow> initialization_history;
  Json first_feasible;                               // null or object
  std::optional<Solution> best_feasible;
  std::vector<FeasibleRecord> best_feasible_history;
  std::vector<Json> incumbent_route_snapshots;
  std::unordered_map<std::string, std::uint32_t> incumbent_snapshot_ids;  // Solution::key -> snapshot id
  std::vector<EvaluationEvent> evaluation_history;
  std::vector<Json> time_checkpoints;
  std::size_t next_time_checkpoint = 0;
  double started = 0.0;                              // perf_counter at search start (seconds, steady clock)
  long long iterations = 0;
  RecordMode record_mode = RecordMode::Full;
  MinimalRecorder recorder;                          // online record (minimal and check modes)

  void set_record_mode(RecordMode mode);
  bool keep_history() const { return record_mode != RecordMode::Minimal; }
  bool exhausted() const;
  bool initialization_exhausted() const;
  std::optional<Solution> evaluate(const Solution& solution, const std::string& family, const Solution* parent = nullptr);
  std::vector<std::optional<Solution>> evaluate_batch(const std::vector<Solution>& candidates,
                                                      const std::string& family, const Solution& parent);
  void observe_solution(const Solution& solution, double elapsed);
  void record_evaluation_event(const Solution& solution, double elapsed, bool within_runtime_limit = true);
  bool cpu_exhausted(double fraction = 1.0) const;  // process_time() - cpu_started >= max_cpu_seconds * fraction
  double cpu_started = 0.0;                          // process CPU seconds (user+sys) when the search starts
  void record_time_checkpoints(bool final = false, const std::string& status = "");
  void record_archive_objectives(long long iteration);
  void record_metrics(long long iteration);
  double archive_hypervolume() const;
  std::pair<double, double> hypervolume_scales() const;
  struct RunResultData;  // defined in statistics.hpp
  std::string run_search();  // _run_search: returns status
  RunResult run();    // Runner.run: finish(self, self._run_search()); RunResult is defined in statistics.hpp
  double now() const;       // perf_counter() equivalent (seconds)

 private:
  std::uint32_t snapshot_incumbent(const Solution& solution, const FeasibleRecord& record);
  Json time_checkpoint(double target, bool target_is_int, double observed, const std::string& kind,
                       const std::string& status = "");
  std::pair<double, double> normalize_objectives(const std::vector<double>& objectives, std::pair<double, double> scales) const;
};

}  // namespace top_icc
