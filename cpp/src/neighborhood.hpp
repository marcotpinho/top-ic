// Neighborhood dispatcher (mirrors entities/search/Neighborhood.py). Declarations frozen; implementation in neighborhood.cpp.
#pragma once
#include <functional>
#include <string>
#include <vector>

#include "config.hpp"
#include "history.hpp"
#include "json.hpp"
#include "problem.hpp"
#include "pyrandom.hpp"
#include "solution.hpp"

namespace topcc {

class Neighborhood {
 public:
  static const std::vector<std::string>& ICC();  // ("insert","remove","two_opt","assignment","free_segment","velocity_change")

  Neighborhood(const Problem& problem, const Config& config, PyRandom& rng);

  // Python generator semantics: candidates are produced lazily and at most config.neighborhood_candidates are
  // consumed (itertools.islice). `emit` returns false to stop; after the cap is reached the generator MUST NOT run
  // any further code (no more RNG draws), exactly as Python never resumes it. Throws ValueError for unknown/disabled names.
  void generate(const std::string& name, const Solution& solution, const std::string& phase,
                std::optional<long long> iteration, std::optional<long long> pass_index,
                const std::function<void(Solution)>& emit) {
    generate(name, solution, phase, iteration, pass_index, std::nullopt, emit);
  }
  // Variant: `candidate_limit` lowers the islice cap to min(neighborhood_candidates, candidate_limit) and the families
  // see a Config copy with that neighborhood_candidates (cached per limit, as Neighborhood._configs_by_limit).
  void generate(const std::string& name, const Solution& solution, const std::string& phase,
                std::optional<long long> iteration, std::optional<long long> pass_index,
                std::optional<long long> candidate_limit, const std::function<void(Solution)>& emit);
  // Convenience: collect all candidates (same cap semantics).
  std::vector<Solution> generate_all(const std::string& name, const Solution& solution,
                                     const std::string& phase = "search",
                                     std::optional<long long> iteration = std::nullopt,
                                     std::optional<long long> pass_index = std::nullopt,
                                     std::optional<long long> candidate_limit = std::nullopt);

  std::vector<std::string> names;
  bool keep_executions = true;           // false: only the latest row is retained
  std::vector<ExecutionRow> executions;  // rows exported to the result JSON (mutated while generating)

 private:
  const Problem& problem_;
  const Config& config_;
  PyRandom& rng_;
};

}  // namespace topcc
