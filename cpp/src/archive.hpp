// Feasible epsilon archive + Pareto pool (mirrors entities/search/Archive.py, ParetoPool.py,
// PoolMember.py, epsilon/Archive.py).
#pragma once
#include <array>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include "config.hpp"
#include "history.hpp"
#include "json.hpp"
#include "profiling.hpp"
#include "pyrandom.hpp"
#include "selection.hpp"
#include "solution.hpp"

namespace top_icc {

namespace epsilon {

// Two-objective epsilon-box archive (epsilon/Archive.py with eps_delta=None, zero_separated_last=False).
class Archive {
 public:
  Archive(int max_size = 40, double eps_reward = 1.0, double eps_time = 0.1);

  int max_size;
  std::array<double, 2> epsilon;
  std::vector<Solution> front;
  std::vector<Solution> alternatives;
  long long coarsenings = 0;

  std::array<double, 2> box(const Solution& solution) const;
  static bool box_dominates(const std::array<double, 2>& a, const std::array<double, 2>& b);
  bool add(const Solution& solution);

 private:
  std::vector<Solution> filter(const std::vector<Solution>& solutions) const;
};

}  // namespace epsilon

struct PoolMember {
  Solution solution;
  long long age = 0;
};

struct PoolDiagnostics {
  long long size = 0;
  std::string fingerprint;
  std::vector<PoolVector> objective_vectors;
  long long entries = 0, discards = 0, age_discards = 0, dominance_discards = 0, capacity_discards = 0,
            front_transfers = 0;
  std::vector<long long> ages;
  Json to_json() const;
};

class ParetoPool {
 public:
  ParetoPool(int capacity, int max_age, SearchProfile* profile = nullptr,
             std::string objective_mode = "reward_time");

  SearchProfile* profile;
  int capacity;
  int max_age;
  std::string objective_mode;
  std::vector<PoolMember> members;  // mutate only through the methods (solutions() cache)
  long long entries = 0, discards = 0, age_discards = 0, dominance_discards = 0, capacity_discards = 0,
            front_transfers = 0;

  const std::vector<Solution>& solutions() const { return solutions_; }
  void update(const std::vector<Solution>& candidates, const std::vector<Solution>& front);
  void set_expansion_result(const Solution& solution, bool improved);
  PoolDiagnostics diagnostics() const;

 private:
  std::vector<Solution> solutions_;
  void sync();
  SearchProfile own_profile_;
};

struct SourceStats {
  long long attempts = 0;
  long long improvements = 0;
  double hypervolume_gain = 0.0;
  long long evaluations = 0;
  Json to_json() const;
};

struct LastAddition {
  bool front = false;
  bool pool = false;
  long long displaced = 0;
};

class Archive {
 public:
  Archive(const Config& config, PyRandom& rng, SearchProfile* profile = nullptr);
  Archive(const Archive&) = delete;
  Archive& operator=(const Archive&) = delete;

  SearchProfile* profile;
  PyRandom* rng;
  bool pool_enabled;
  bool pool_selection_enabled;
  double elite_selection_probability;
  double pool_selection_probability;
  int elite_cooldown_after;
  int elite_cooldown_iterations;
  long long elite_failures = 0;
  long long elite_cooldown_remaining = 0;
  double tolerance;
  epsilon::Archive epsilon;
  ParetoPool pareto_pool;
  std::vector<SelectionRecord> selection_history;
  bool keep_selection_history = true;  // false: only the current record is retained
  // order: elite, front, pool
  std::array<std::pair<std::string, SourceStats>, 3> selection_source_stats;
  LastAddition last_addition;

  const std::vector<Solution>& front() const { return epsilon.front; }
  const std::vector<Solution>& pool() const { return pareto_pool.solutions(); }

  bool add(const Solution& solution);
  Solution select(long long iteration);  // appends the record to selection_history
  void mark_expansion(const Solution& solution, bool improved);

  SourceStats& stats(const std::string& source);

 private:
  struct Probabilities { double elite, pool, front; };
  Probabilities adaptive_probabilities(bool elite_enabled);
  bool communication_feasible(const Solution& s) const {
    return s.evaluation->comm_violation <= tolerance;
  }
  SearchProfile own_profile_;
};

}  // namespace top_icc
