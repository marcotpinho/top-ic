// Lazy Euclidean distance cache for fixed problem points (mirrors core/problem/distances.py of the variant).
#pragma once
#include <map>
#include <optional>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#include "types.hpp"

namespace top_icc {

struct Problem;

class FixedPointDistances {
 public:
  static constexpr std::size_t MAX_CACHED_POINTS = 1024;

  explicit FixedPointDistances(const Problem& problem);  // copies what it needs; no reference to `problem` is kept

  // 0 = start, 1 = end, 2 + k = task k of Problem::tasks. nullopt for FREE visits, unknown task ids, or when the
  // visit position differs from the fixed point (exact float equality).
  std::optional<int> point_index(const Visit& visit) const;
  // Distances from one fixed point to all fixed points; nullptr when there are more than MAX_CACHED_POINTS points.
  const std::vector<double>* row(int index);
  double between(int first, int second);
  // Fixed tasks within `radius` (inclusive, includes the task itself), in Problem::tasks order.
  const std::vector<std::string>& neighbors(const std::string& task_id, double radius);

  std::vector<Vec2> coordinates;
  std::unordered_map<std::string, int> task_indices;  // task id -> point index (>= 2)

 private:
  std::vector<std::string> task_ids_;  // by task order
  std::unordered_map<int, std::vector<double>> rows_;
  std::map<std::pair<double, int>, std::vector<std::string>> neighbors_;
  static const std::vector<std::string> empty_;
};

}  // namespace top_icc
