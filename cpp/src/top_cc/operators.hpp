// Perturbation and local-search operators of the unique_vis variant (topcc/operators.py + numba kernels).
#pragma once
#include <string>
#include <vector>

#include "rng.hpp"
#include "solution.hpp"
#include "stop.hpp"

namespace top_icc::cc {

constexpr double INVERSION_PROBABILITY = 0.75;
constexpr double EPSILON = 1e-4;

class Neighborhood {
 public:
  explicit Neighborhood(const std::string& algorithm);  // only "unique_vis" is supported

  int num_neighborhoods() const { return kLocalSearch * kPerturbation; }

  // perturb_solution: picks one of the two perturbation operators (one randint) and applies it to a copy.
  Solution perturb(const Solution& solution, Rng& rng) const;
  // local_search: neighborhood_id % 5 selects the operator, applied agent by agent.
  std::vector<Solution> local_search(const Solution& solution, int neighborhood_id, const StopControl* stop) const;

 private:
  static constexpr int kPerturbation = 2;
  static constexpr int kLocalSearch = 5;
};

}  // namespace top_icc::cc
