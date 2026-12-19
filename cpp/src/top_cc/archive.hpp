// Pareto archive with crowding-distance truncation (topcc/archive.py).
#pragma once
#include <functional>
#include <string>
#include <vector>

#include "rng.hpp"
#include "solution.hpp"

namespace top_icc::cc {

struct Config {
  int archive_size = 40;
  double front_selection_prob = 0.9;
  std::string algorithm = "unique_vis";
};

class Archive {
 public:
  explicit Archive(const Config& config, DominatesFn dominates = native_dominates)
      : max_size(config.archive_size), front_selection_prob(config.front_selection_prob), dominates_(dominates) {}
  virtual ~Archive() = default;

  // front + dominated + neighbors -> non-dominated sort -> crowding truncation. Consumes `neighbors`.
  void update_archive(std::vector<Solution>& neighbors);

  // Returns a copy of the selected archive member and marks the archive member visited.
  virtual Solution select_solution_to_optimize(int iteration, Rng& rng);

  std::vector<Solution> front, dominated;
  int max_size;
  double front_selection_prob;
  long long duplicates_removed = 0;
  // Invoked at the end of every update_archive (the Python harness wraps update_archive the same way).
  std::function<void(const Archive&)> after_update;

 protected:
  // Hook for the matched variant (duplicate removal before sorting). `all` holds front+dominated+neighbors.
  // Must fill `non_dominated` and `dominated_out`; the default is the native fast non-dominated sort.
  virtual void non_dominated_sort(std::vector<Solution>& all, std::vector<Solution>& non_dominated,
                                  std::vector<Solution>& dominated_out);

  // Native sort body using dominates_ (n <= 1 returns all as the front).
  void sort_by_dominance(std::vector<Solution>& all, std::vector<Solution>& non_dominated,
                         std::vector<Solution>& dominated_out);

  // Selection building blocks (reward-only matched selection composes these).
  std::vector<Solution>& choose_pool(Rng& rng);  // draws random() < p, falls back to front when no dominated
  static std::vector<std::size_t> available_candidates(std::vector<Solution>& pool);
  static std::size_t select_by_reward(const std::vector<Solution>& pool, const std::vector<std::size_t>& cand,
                                      Rng& rng);
  static std::size_t select_by_rssi(const std::vector<Solution>& pool, const std::vector<std::size_t>& cand,
                                    Rng& rng);
  static Solution take(std::vector<Solution>& pool, std::size_t index);  // marks visited, returns a copy

  DominatesFn dominates_;

 private:
  static void select_by_crowding(std::vector<Solution>& solutions, std::size_t k);
  static void assign_crowding(std::vector<Solution>& solutions);
};

}  // namespace top_icc::cc
