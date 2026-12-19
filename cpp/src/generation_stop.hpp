// Early termination of Neighborhood::generate (Python: `break` / islice stops without resuming the generator).
// The emit callback throws StopGeneration after the last wanted candidate; the callers catch it around generate().
#pragma once
#include <functional>
#include <optional>
#include <string>

#include "neighborhood.hpp"
#include "solution.hpp"

namespace top_icc {

struct StopGeneration {};

// consume returns false to stop (the generator is never resumed afterwards).
inline void generate_until(Neighborhood& neighborhood, const std::string& name, const Solution& solution,
                           const std::string& phase, std::optional<long long> iteration,
                           std::optional<long long> pass_index, long long candidate_limit,
                           const std::function<bool(Solution)>& consume) {
  try {
    neighborhood.generate(name, solution, phase, iteration, pass_index, candidate_limit, [&](Solution candidate) {
      if (!consume(std::move(candidate))) throw StopGeneration{};
    });
  } catch (const StopGeneration&) {
  }
}

}  // namespace top_icc
