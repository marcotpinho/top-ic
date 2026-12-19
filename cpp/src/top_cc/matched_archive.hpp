// Matched TOP-CC archive: constraint-aware dominance, duplicate physical-route removal, optional reward-only selection.
#pragma once
#include "archive.hpp"

namespace top_icc::cc {

// Solution.dominates of the matched harness (constraint violation first, then Pareto on the score).
bool constraint_dominates(const Solution& a, const Solution& b);

class MatchedArchive : public Archive {
 public:
  MatchedArchive(const Config& config, bool reward_only)
      : Archive(config, constraint_dominates), reward_only_(reward_only) {}
  Solution select_solution_to_optimize(int iteration, Rng& rng) override;

 protected:
  void non_dominated_sort(std::vector<Solution>& all, std::vector<Solution>& non_dominated,
                          std::vector<Solution>& dominated_out) override;

 private:
  bool reward_only_;
};

}  // namespace top_icc::cc
