#include "runner.hpp"

#include <algorithm>

namespace top_icc::cc {

void Runner::save_statistics() {
  if (archive_.front.empty()) return;
  double max_reward = archive_.front[0].score[0], max_rssi = archive_.front[0].score[1];
  for (const Solution& s : archive_.front) {
    max_reward = std::max(max_reward, s.score[0]);
    max_rssi = std::max(max_rssi, s.score[1]);
  }
  log.push_back({max_reward, max_rssi});
}

void Runner::run() {
  const double start = steady_seconds();
  Solution initial = make_initial_solution(instance_.ctx, instance_.env, rng_);
  evaluator_.evaluate_one(initial);

  for (int id = 0; id < neighborhood_.num_neighborhoods(); ++id) {
    std::vector<Solution> neighbors = neighborhood_.local_search(initial, id, &stop_);
    neighborhood_log.push_back({false, 0, id, neighbors.size(), steady_seconds() - start});
    evaluator_.evaluate(neighbors);
    archive_.update_archive(neighbors);
  }

  long long iteration = 0;
  while (iteration < max_iterations_) {
    stop_.check_deadline();
    Solution solution = archive_.select_solution_to_optimize(static_cast<int>(iteration), rng_);
    for (int id = 0; id < neighborhood_.num_neighborhoods(); ++id) {
      stop_.check_deadline();
      Solution perturbed = neighborhood_.perturb(solution, rng_);
      std::vector<Solution> neighbors = neighborhood_.local_search(perturbed, id, &stop_);
      neighborhood_log.push_back({true, iteration, id, neighbors.size(), steady_seconds() - start});

      std::vector<Solution> batch;
      batch.reserve(neighbors.size() + 1);
      batch.push_back(std::move(perturbed));
      for (Solution& n : neighbors) batch.push_back(std::move(n));
      evaluator_.evaluate(batch);
      archive_.update_archive(batch);
      save_statistics();
    }
    ++iteration;
    iterations_completed = iteration;
  }
  iteration_limit_reached_ = true;
}

}  // namespace top_icc::cc
