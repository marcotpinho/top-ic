// Evaluator (mirrors entities/evaluation/Evaluator.py). Declarations are frozen; implementation in evaluator.cpp.
#pragma once
#include <deque>
#include <memory>
#include <optional>
#include <set>
#include <unordered_map>
#include <utility>
#include <vector>

#include "config.hpp"
#include "counter.hpp"
#include "json.hpp"
#include "problem.hpp"
#include "solution.hpp"

namespace top_icc {

using VisitTimes = std::vector<std::vector<std::pair<double, double>>>;  // [agent][visit] -> (arrive, depart)
using Timing = VisitTimes;

// dict with Python insertion-order semantics and FIFO eviction (`pop(next(iter(d)))`).
template <class V>
class FifoCache {
 public:
  const V* get(const std::string& key) const {
    auto it = map_.find(key);
    return it == map_.end() ? nullptr : &it->second;
  }
  bool contains(const std::string& key) const { return map_.count(key) != 0; }
  void put(const std::string& key, V value) {  // d[key] = value (existing key keeps its position)
    auto it = map_.find(key);
    if (it != map_.end()) { it->second = std::move(value); return; }
    order_.push_back(key);
    map_.emplace(key, std::move(value));
  }
  void pop_oldest() {
    map_.erase(order_.front());
    order_.pop_front();
  }
  std::size_t size() const { return map_.size(); }

 private:
  std::unordered_map<std::string, V> map_;
  std::deque<std::string> order_;
};

class Evaluator {
 public:
  Evaluator(const Problem& problem, const Config& config);

  // Returns the solution with its evaluation attached (cached by solution.key). `parent` enables incremental reuse.
  Solution evaluate(const Solution& solution, const Solution* parent = nullptr);
  bool check_budgets(const std::vector<double>& completions, const Solution* solution = nullptr) const;
  // Evaluator.build_trajectories: returns (trajectories, visit_times)
  std::pair<std::vector<TrajectoryPtr>, VisitTimes> build_trajectories(const Solution& solution, const Timing& timing);
  Timing schedule_solution(const Solution& solution);

  long long cache_hits = 0;
  long long cache_misses = 0;
  Counter incremental_metrics;
  std::vector<Json> incremental_divergences;
  FifoCache<EvaluationPtr> cache;
  std::size_t cache_capacity = 0;

 private:
  struct RouteEntry {
    TrajectoryPtr trajectory;
    std::vector<std::pair<double, double>> times;
    std::shared_ptr<const RouteTimeline> timeline;
  };
  struct Built {
    std::vector<TrajectoryPtr> trajectories;
    VisitTimes visit_times;
    std::vector<std::shared_ptr<const RouteTimeline>> timelines;
  };
  EvaluationPtr safe_evaluate(const Solution& solution, const Solution* parent);
  Evaluation evaluate_impl(const Solution& solution, const Solution* parent);
  Built build_all(const Solution& solution, const Timing& timing);
  RouteEntry build_route_trajectory(int agent, const Route& route, const Timing* timing);
  std::pair<std::shared_ptr<const CommunicationResult>, double> evaluate_links(
      const std::vector<TrajectoryPtr>& trajectories, bool feasible, const Solution* parent,
      const std::set<int>& reusable_agents, const std::vector<TimingImpact>& timing_impacts);

  const Problem& problem_;
  const Config& config_;
  FifoCache<RouteEntry> route_cache_;
};

}  // namespace top_icc
