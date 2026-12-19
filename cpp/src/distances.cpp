#include "distances.hpp"

#include "problem.hpp"

namespace top_icc {

const std::vector<std::string> FixedPointDistances::empty_;

FixedPointDistances::FixedPointDistances(const Problem& problem) {
  coordinates.reserve(problem.tasks.size() + 2);
  coordinates.push_back(problem.start);
  coordinates.push_back(problem.end);
  task_ids_.reserve(problem.tasks.size());
  for (std::size_t k = 0; k < problem.tasks.size(); ++k) {
    coordinates.push_back(problem.tasks[k].position);
    task_ids_.push_back(problem.tasks[k].id);
    task_indices[problem.tasks[k].id] = static_cast<int>(k) + 2;
  }
}

std::optional<int> FixedPointDistances::point_index(const Visit& visit) const {
  int index;
  if (visit.kind == Kind::Start) {
    index = 0;
  } else if (visit.kind == Kind::End) {
    index = 1;
  } else if (visit.kind == Kind::Task) {
    if (!visit.has_task_id) return std::nullopt;
    auto it = task_indices.find(visit.task_id);
    if (it == task_indices.end()) return std::nullopt;
    index = it->second;
  } else {
    return std::nullopt;
  }
  if (visit.position != coordinates[static_cast<std::size_t>(index)]) return std::nullopt;
  return index;
}

const std::vector<double>* FixedPointDistances::row(int index) {
  if (coordinates.size() > MAX_CACHED_POINTS) return nullptr;
  auto it = rows_.find(index);
  if (it == rows_.end()) {
    const Vec2& point = coordinates[static_cast<std::size_t>(index)];
    std::vector<double> distances;
    distances.reserve(coordinates.size());
    for (const Vec2& other : coordinates) distances.push_back(py_hypot(other[0] - point[0], other[1] - point[1]));
    it = rows_.emplace(index, std::move(distances)).first;
  }
  return &it->second;
}

double FixedPointDistances::between(int first, int second) {
  const std::vector<double>* distances = row(first);
  if (distances != nullptr) return (*distances)[static_cast<std::size_t>(second)];
  const Vec2& a = coordinates[static_cast<std::size_t>(first)];
  const Vec2& b = coordinates[static_cast<std::size_t>(second)];
  return py_hypot(b[0] - a[0], b[1] - a[1]);
}

const std::vector<std::string>& FixedPointDistances::neighbors(const std::string& task_id, double radius) {
  auto found = task_indices.find(task_id);
  if (found == task_indices.end()) return empty_;
  int task_index = found->second;
  auto key = std::make_pair(radius, task_index);
  auto it = neighbors_.find(key);
  if (it != neighbors_.end()) return it->second;
  std::vector<std::string> out;
  const std::vector<double>* distances = row(task_index);
  if (distances == nullptr) {
    const Vec2& point = coordinates[static_cast<std::size_t>(task_index)];
    for (std::size_t k = 0; k < task_ids_.size(); ++k) {
      const Vec2& p = coordinates[k + 2];
      if (py_hypot(p[0] - point[0], p[1] - point[1]) <= radius) out.push_back(task_ids_[k]);
    }
  } else {
    for (std::size_t k = 0; k < task_ids_.size(); ++k)
      if ((*distances)[k + 2] <= radius) out.push_back(task_ids_[k]);
  }
  return neighbors_.emplace(key, std::move(out)).first->second;
}

}  // namespace top_icc
