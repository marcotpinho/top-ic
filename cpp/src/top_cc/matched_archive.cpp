#include "matched_archive.hpp"

#include <algorithm>
#include <set>

#include "matched_evaluator.hpp"

namespace top_icc::cc {

namespace {

double normalized_violation(double value) { return value <= kFeasibilityTolerance ? 0.0 : value; }

}  // namespace

bool constraint_dominates(const Solution& a, const Solution& b) {
  double va = normalized_violation(a.constraint_violation);
  double vb = normalized_violation(b.constraint_violation);
  if (va != vb) return va < vb;
  bool better = false;
  std::size_t n = std::min(a.score.size(), b.score.size());
  for (std::size_t i = 0; i < n; ++i) {
    if (a.score[i] < b.score[i]) return false;
    if (a.score[i] > b.score[i]) better = true;
  }
  return better;
}

Solution MatchedArchive::select_solution_to_optimize(int iteration, Rng& rng) {
  if (!reward_only_) return Archive::select_solution_to_optimize(iteration, rng);
  std::vector<Solution>& pool = choose_pool(rng);
  std::vector<std::size_t> cand = available_candidates(pool);
  return take(pool, select_by_reward(pool, cand, rng));
}

void MatchedArchive::non_dominated_sort(std::vector<Solution>& all, std::vector<Solution>& non_dominated,
                                        std::vector<Solution>& dominated_out) {
  std::set<std::vector<std::vector<int>>> seen;
  std::vector<Solution> unique;
  unique.reserve(all.size());
  for (Solution& s : all) {
    if (seen.insert(s.get_solution_paths()).second) unique.push_back(std::move(s));
    else ++duplicates_removed;
  }
  sort_by_dominance(unique, non_dominated, dominated_out);
}

}  // namespace top_icc::cc
