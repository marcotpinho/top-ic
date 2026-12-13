// Archive selection (mirrors core/search/selection.py).
//
// Python orders by repr(solution.key) (a tuple repr string), not by the key itself; repr_key() rebuilds that
// string from the solution routes so tie-breaks and fingerprints are identical.
#pragma once
#include <array>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"
#include "pyrandom.hpp"
#include "solution.hpp"

namespace topcc {

using PoolVector = std::array<double, 3>;

std::string sha256_hex(const std::string& data);
// repr(solution.key) (cached per Routes object; reference valid until repr_cache_trim()).
const std::string& repr_key(const Solution& solution);
void repr_cache_trim();  // call between operations, never during one

PoolVector pool_vector(const Solution& solution, const std::string& objective_mode = "reward_time");

template <std::size_t N>
bool vector_dominates(const std::array<double, N>& first, const std::array<double, N>& second) {
  bool all_le = true, any_lt = false;
  for (std::size_t i = 0; i < N; ++i) {
    if (!(first[i] <= second[i])) all_le = false;
    if (first[i] < second[i]) any_lt = true;
  }
  return all_le && any_lt;
}

// nondominated(source, lambda s: s.objectives[:2]) / pool_vector variants
std::vector<Solution> nondominated_front(const std::vector<Solution>& source);
std::vector<Solution> nondominated_pool(const std::vector<Solution>& source,
                                        const std::string& objective_mode = "reward_time");

// crowding_distances(source, vector): result[i] is the distance of source[i] (Python keys by solution.key,
// which is unique inside every archive list).
std::vector<double> crowding_distances_front(const std::vector<Solution>& source);
std::vector<double> crowding_distances_pool(const std::vector<Solution>& source,
                                            const std::string& objective_mode = "reward_time");

// min(first, second, key=_stable_key): returns true if `second` is strictly smaller (so result = second).
bool stable_key_less(const Solution& a, const Solution& b, const std::string& objective_mode);
const Solution& front_tournament(const std::vector<Solution>& source, PyRandom& rng,
                                 const std::string& objective_mode);
const Solution& pool_tournament(const std::vector<Solution>& source, PyRandom& rng,
                                const std::string& objective_mode);
const Solution& elite(const std::vector<Solution>& source, const std::string& objective_mode);

// Returns the chosen solution and the selection record (dict with Python's key order).
std::pair<Solution, Json> select_base(const std::vector<Solution>& front, const std::vector<Solution>& pool,
                                      PyRandom& rng, bool pool_selection_enabled = true,
                                      double elite_probability = 0.3, double fixed_pool_probability = 0.3,
                                      bool elite_enabled = true,
                                      const std::string& objective_mode = "reward_time");

}  // namespace topcc
