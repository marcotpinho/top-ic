// Wall-clock accumulators (mirrors entities/search/SearchProfile.py, NeighborhoodTiming.py, core/search/profiling.py).
#pragma once
#include <chrono>
#include <string>
#include <utility>
#include <vector>

#include "counter.hpp"
#include "json.hpp"

namespace top_icc {

struct NeighborhoodTiming {
  long long calls = 0;
  double total_seconds = 0.0;
  double shake_seconds = 0.0;
  double generation_seconds = 0.0;
  double evaluation_seconds = 0.0;

  Json to_json() const {
    Json o = Json::object();
    o.set("calls", calls);
    o.set("total_seconds", total_seconds);
    o.set("shake_seconds", shake_seconds);
    o.set("generation_seconds", generation_seconds);
    o.set("evaluation_seconds", evaluation_seconds);
    return o;
  }
};

struct SearchProfile {
  double search_loop_seconds = 0.0;
  double evaluation_seconds = 0.0;
  double evaluator_seconds = 0.0;
  double oracle_seconds = 0.0;
  double candidate_preparation_seconds = 0.0;
  double duplicate_check_seconds = 0.0;
  double candidate_counters_seconds = 0.0;
  double archive_update_seconds = 0.0;
  double front_update_seconds = 0.0;
  double pool_update_seconds = 0.0;
  double pool_merge_seconds = 0.0;
  double pool_dominance_seconds = 0.0;
  double pool_crowding_seconds = 0.0;
  double pool_bookkeeping_seconds = 0.0;
  double recording_seconds = 0.0;
  double base_selection_seconds = 0.0;
  double pool_maintenance_seconds = 0.0;
  double budget_repair_seconds = 0.0;
  double budget_precheck_seconds = 0.0;
  double budget_contact_check_seconds = 0.0;
  // dict[str, NeighborhoodTiming] in insertion order. References returned by
  // neighborhood() are invalidated by inserting a new name.
  std::vector<std::pair<std::string, NeighborhoodTiming>> neighborhoods;

  static SearchProfile for_neighborhoods(const std::vector<std::string>& names) {
    SearchProfile p;
    for (const auto& n : names) p.neighborhoods.emplace_back(n, NeighborhoodTiming{});
    return p;
  }
  NeighborhoodTiming& neighborhood(const std::string& name) {
    for (auto& kv : neighborhoods)
      if (kv.first == name) return kv.second;
    neighborhoods.emplace_back(name, NeighborhoodTiming{});
    return neighborhoods.back().second;
  }

  Json to_json() const {  // asdict(profile)
    Json o = Json::object();
    o.set("search_loop_seconds", search_loop_seconds);
    o.set("evaluation_seconds", evaluation_seconds);
    o.set("evaluator_seconds", evaluator_seconds);
    o.set("oracle_seconds", oracle_seconds);
    o.set("candidate_preparation_seconds", candidate_preparation_seconds);
    o.set("duplicate_check_seconds", duplicate_check_seconds);
    o.set("candidate_counters_seconds", candidate_counters_seconds);
    o.set("archive_update_seconds", archive_update_seconds);
    o.set("front_update_seconds", front_update_seconds);
    o.set("pool_update_seconds", pool_update_seconds);
    o.set("pool_merge_seconds", pool_merge_seconds);
    o.set("pool_dominance_seconds", pool_dominance_seconds);
    o.set("pool_crowding_seconds", pool_crowding_seconds);
    o.set("pool_bookkeeping_seconds", pool_bookkeeping_seconds);
    o.set("recording_seconds", recording_seconds);
    o.set("base_selection_seconds", base_selection_seconds);
    o.set("pool_maintenance_seconds", pool_maintenance_seconds);
    o.set("budget_repair_seconds", budget_repair_seconds);
    o.set("budget_precheck_seconds", budget_precheck_seconds);
    o.set("budget_contact_check_seconds", budget_contact_check_seconds);
    Json n = Json::object();
    for (const auto& kv : neighborhoods) n.set(kv.first, kv.second.to_json());
    o.set("neighborhoods", std::move(n));
    return o;
  }
};

// `with profiling(target, field)`: adds elapsed seconds on scope exit.
class ScopedTimer {
 public:
  explicit ScopedTimer(double& field) : field_(&field), start_(clock::now()) {}
  ScopedTimer(Counter& counter, std::string key)
      : counter_(&counter), key_(std::move(key)), start_(clock::now()) {}
  ScopedTimer(const ScopedTimer&) = delete;
  ScopedTimer& operator=(const ScopedTimer&) = delete;
  ~ScopedTimer() {
    double elapsed = std::chrono::duration<double>(clock::now() - start_).count();
    if (field_) *field_ = *field_ + elapsed;
    else counter_->add(key_, elapsed);
  }

 private:
  using clock = std::chrono::steady_clock;
  double* field_ = nullptr;
  Counter* counter_ = nullptr;
  std::string key_;
  clock::time_point start_;
};

}  // namespace top_icc
