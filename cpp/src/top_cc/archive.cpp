#include "archive.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace top_icc::cc {

void Archive::update_archive(std::vector<Solution>& neighbors) {
  std::vector<Solution> all;
  all.reserve(front.size() + dominated.size() + neighbors.size());
  for (Solution& s : front) all.push_back(std::move(s));
  for (Solution& s : dominated) all.push_back(std::move(s));
  for (Solution& s : neighbors) all.push_back(std::move(s));
  neighbors.clear();

  std::vector<Solution> new_front, all_dominated;
  non_dominated_sort(all, new_front, all_dominated);
  front = std::move(new_front);
  if (front.size() > static_cast<std::size_t>(max_size)) select_by_crowding(front, max_size);

  dominated.clear();
  if (front.size() < static_cast<std::size_t>(max_size)) {
    std::size_t keep = std::min(static_cast<std::size_t>(max_size) - front.size(), all_dominated.size());
    select_by_crowding(all_dominated, keep);
    dominated = std::move(all_dominated);
  }
  if (after_update) after_update(*this);
}

Solution Archive::select_solution_to_optimize(int iteration, Rng& rng) {
  std::vector<Solution>& pool = choose_pool(rng);
  std::vector<std::size_t> cand = available_candidates(pool);
  std::size_t pick = iteration % 2 == 0 ? select_by_reward(pool, cand, rng) : select_by_rssi(pool, cand, rng);
  return take(pool, pick);
}

void Archive::non_dominated_sort(std::vector<Solution>& all, std::vector<Solution>& non_dominated,
                                 std::vector<Solution>& dominated_out) {
  sort_by_dominance(all, non_dominated, dominated_out);
}

void Archive::sort_by_dominance(std::vector<Solution>& all, std::vector<Solution>& non_dominated,
                                std::vector<Solution>& dominated_out) {
  const std::size_t n = all.size();
  if (n <= 1) {
    non_dominated = std::move(all);
    return;
  }
  std::vector<int> count(n, 0);
  for (std::size_t i = 0; i < n; ++i)
    for (std::size_t j = i + 1; j < n; ++j) {
      if (dominates_(all[i], all[j])) ++count[j];
      else if (dominates_(all[j], all[i])) ++count[i];
    }
  for (std::size_t i = 0; i < n; ++i) (count[i] == 0 ? non_dominated : dominated_out).push_back(std::move(all[i]));
}

void Archive::assign_crowding(std::vector<Solution>& solutions) {
  const std::size_t num = solutions.size();
  if (num == 0) return;
  for (Solution& s : solutions) s.crowding_distance = 0;
  const std::size_t objectives = solutions[0].score.size();
  for (std::size_t i = 0; i < objectives; ++i) {
    std::stable_sort(solutions.begin(), solutions.end(),
                     [i](const Solution& a, const Solution& b) { return a.score[i] < b.score[i]; });
    solutions.front().crowding_distance = std::numeric_limits<double>::infinity();
    solutions.back().crowding_distance = std::numeric_limits<double>::infinity();
    double max_s = solutions.back().score[i], min_s = solutions.front().score[i];
    if (max_s == min_s) continue;
    for (std::size_t j = 1; j + 1 < num; ++j)
      if (solutions[j + 1].score[i] != solutions[j - 1].score[i])
        solutions[j].crowding_distance += (solutions[j + 1].score[i] - solutions[j - 1].score[i]) / (max_s - min_s);
  }
}

void Archive::select_by_crowding(std::vector<Solution>& solutions, std::size_t k) {
  assign_crowding(solutions);
  std::stable_sort(solutions.begin(), solutions.end(),
                   [](const Solution& a, const Solution& b) { return a.crowding_distance > b.crowding_distance; });
  if (solutions.size() > k) solutions.resize(k);
}

std::vector<Solution>& Archive::choose_pool(Rng& rng) {
  bool use_front = rng.random() < front_selection_prob || dominated.empty();
  return use_front ? front : dominated;
}

std::vector<std::size_t> Archive::available_candidates(std::vector<Solution>& pool) {
  std::vector<std::size_t> cand;
  for (std::size_t i = 0; i < pool.size(); ++i)
    if (!pool[i].visited) cand.push_back(i);
  if (cand.empty()) {
    for (std::size_t i = 0; i < pool.size(); ++i) {
      pool[i].visited = false;
      cand.push_back(i);
    }
  }
  return cand;
}

std::size_t Archive::select_by_reward(const std::vector<Solution>& pool, const std::vector<std::size_t>& cand,
                                      Rng& rng) {
  if (cand.empty()) throw std::runtime_error("Cannot select from an empty archive");
  std::vector<double> p;
  double sum = 0.0;
  for (std::size_t i : cand) {
    p.push_back(pool[i].score[0]);
    sum += pool[i].score[0];
  }
  if (sum == 0) return cand[rng.below(cand.size())];
  for (double& v : p) v /= sum;
  return cand[rng.weighted(p)];
}

std::size_t Archive::select_by_rssi(const std::vector<Solution>& pool, const std::vector<std::size_t>& cand,
                                    Rng& rng) {
  if (cand.empty()) throw std::runtime_error("Cannot select from an empty archive");
  std::vector<double> p;
  double sum = 0.0;
  for (std::size_t i : cand) {
    double v = 1.0 / std::max(std::fabs(pool[i].score[1]), 1e-9);
    p.push_back(v);
    sum += v;
  }
  for (double& v : p) v /= sum;
  return cand[rng.weighted(p)];
}

Solution Archive::take(std::vector<Solution>& pool, std::size_t index) {
  pool[index].visited = true;
  return pool[index];
}

}  // namespace top_icc::cc
