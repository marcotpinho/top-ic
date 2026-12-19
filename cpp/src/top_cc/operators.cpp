#include "operators.hpp"

#include <algorithm>
#include <stdexcept>

namespace top_icc::cc {

namespace {

std::vector<int> positive_indices(const Solution& s, int agent) {
  std::vector<int> idx;
  for (int t = 0; t < s.tasks; ++t)
    if (s.at(agent, t) > 0) idx.push_back(t);
  return idx;
}

std::vector<int> negative_indices(const Solution& s, int agent) {
  std::vector<int> idx;
  for (int t = 0; t < s.tasks; ++t)
    if (s.at(agent, t) < 0) idx.push_back(t);
  return idx;
}

void flip_positive_agents(Solution& s, int task) {
  for (int a = 0; a < s.agents; ++a)
    if (s.at(a, task) > 0) s.at(a, task) *= -1;
}

// Moves the value at position `source` of the positive subsequence to position `target`.
void move_in_positive(Solution& s, int agent, const std::vector<int>& pos, std::size_t source, std::size_t target) {
  std::vector<double> values;
  values.reserve(pos.size());
  for (int p : pos) values.push_back(s.at(agent, p));
  double moved = values[source];
  values.erase(values.begin() + static_cast<std::ptrdiff_t>(source));
  std::size_t insert_at = target < source ? target : target - 1;
  values.insert(values.begin() + static_cast<std::ptrdiff_t>(insert_at), moved);
  for (std::size_t k = 0; k < pos.size(); ++k) s.at(agent, pos[k]) = values[k];
}

Solution two_opt_all_paths(const Solution& solution, Rng& rng) {
  Solution out = solution.copy();
  for (int a = 0; a < out.agents; ++a) {
    std::vector<int> pos = positive_indices(out, a);
    if (pos.size() < 2) continue;
    std::size_t p1 = rng.below(pos.size());
    std::size_t p2 = rng.below(pos.size());
    if (p1 > p2) std::swap(p1, p2);
    if (p1 == p2) continue;
    std::vector<double> values;
    for (int p : pos) values.push_back(out.at(a, p));
    std::reverse(values.begin() + static_cast<std::ptrdiff_t>(p1), values.begin() + static_cast<std::ptrdiff_t>(p2) + 1);
    for (std::size_t k = 0; k < pos.size(); ++k) out.at(a, pos[k]) = values[k];
  }
  return out;
}

Solution invert_points_all_agents_unique(const Solution& solution, Rng& rng) {
  Solution out = solution.copy();
  std::vector<char> invert(static_cast<std::size_t>(out.tasks));
  for (int t = 0; t < out.tasks; ++t) invert[static_cast<std::size_t>(t)] = rng.random() < INVERSION_PROBABILITY;
  for (int t = 0; t < out.tasks; ++t) {
    if (!invert[static_cast<std::size_t>(t)]) continue;
    flip_positive_agents(out, t);
    int new_agent = static_cast<int>(rng.below(static_cast<std::size_t>(out.agents)));
    out.at(new_agent, t) = -out.at(new_agent, t);
  }
  return out;
}

void move_point(const Solution& s, int agent, std::vector<Solution>& out) {
  std::vector<int> pos = positive_indices(s, agent);
  if (pos.size() < 2) return;
  for (std::size_t src = 0; src < pos.size(); ++src)
    for (std::size_t tgt = 0; tgt < pos.size(); ++tgt) {
      if (src == tgt) continue;
      Solution n = s.copy();
      move_in_positive(n, agent, pos, src, tgt);
      out.push_back(std::move(n));
    }
}

void swap_points(const Solution& s, int agent, std::vector<Solution>& out) {
  std::vector<int> pos = positive_indices(s, agent);
  for (std::size_t i = 0; i < pos.size(); ++i)
    for (std::size_t j = i + 1; j < pos.size(); ++j) {
      Solution n = s.copy();
      std::swap(n.at(agent, pos[i]), n.at(agent, pos[j]));
      out.push_back(std::move(n));
    }
}

void two_opt(const Solution& s, int agent, std::vector<Solution>& out) {
  std::vector<int> pos = positive_indices(s, agent);
  if (pos.size() < 2) return;
  for (std::size_t i = 0; i + 1 < pos.size(); ++i)
    for (std::size_t j = i + 1; j < pos.size(); ++j) {
      Solution n = s.copy();
      for (std::size_t lo = i, hi = j; lo < hi; ++lo, --hi) std::swap(n.at(agent, pos[lo]), n.at(agent, pos[hi]));
      out.push_back(std::move(n));
    }
}

void invert_single_point_unique(const Solution& s, int agent, std::vector<Solution>& out) {
  for (int idx : negative_indices(s, agent)) {
    Solution n = s.copy();
    flip_positive_agents(n, idx);
    n.at(agent, idx) *= -1;
    out.push_back(std::move(n));
  }
  for (int idx : positive_indices(s, agent)) {
    Solution n = s.copy();
    n.at(agent, idx) = -n.at(agent, idx);
    out.push_back(std::move(n));
  }
}

void add_and_move_unique(const Solution& s, int agent, std::vector<Solution>& out) {
  for (int add_idx : negative_indices(s, agent)) {
    Solution temp = s.copy();
    flip_positive_agents(temp, add_idx);
    temp.at(agent, add_idx) *= -1;
    std::vector<int> pos = positive_indices(temp, agent);
    std::size_t src_rel = static_cast<std::size_t>(std::find(pos.begin(), pos.end(), add_idx) - pos.begin());
    for (std::size_t tgt_rel = 0; tgt_rel < pos.size(); ++tgt_rel) {
      if (pos[tgt_rel] == add_idx) continue;
      Solution n = temp.copy();
      move_in_positive(n, agent, pos, src_rel, tgt_rel);
      out.push_back(std::move(n));
    }
  }
}

}  // namespace

Neighborhood::Neighborhood(const std::string& algorithm) {
  if (algorithm != "unique_vis") throw std::invalid_argument("algorithm '" + algorithm + "' is not supported");
}

Solution Neighborhood::perturb(const Solution& solution, Rng& rng) const {
  std::size_t op = rng.below(kPerturbation);
  return op == 0 ? invert_points_all_agents_unique(solution, rng) : two_opt_all_paths(solution, rng);
}

std::vector<Solution> Neighborhood::local_search(const Solution& solution, int neighborhood_id,
                                                 const StopControl* stop) const {
  std::vector<Solution> neighbors;
  for (int agent = 0; agent < solution.agents; ++agent) {
    if (stop) stop->check_deadline();
    switch (neighborhood_id % kLocalSearch) {
      case 0: move_point(solution, agent, neighbors); break;
      case 1: swap_points(solution, agent, neighbors); break;
      case 2: invert_single_point_unique(solution, agent, neighbors); break;
      case 3: add_and_move_unique(solution, agent, neighbors); break;
      default: two_opt(solution, agent, neighbors); break;
    }
  }
  return neighbors;
}

}  // namespace top_icc::cc
