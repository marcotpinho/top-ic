#include "seed_construction.hpp"

#include <algorithm>
#include <cmath>

#include "edit_helpers.hpp"
#include "generation_stop.hpp"
#include "selection.hpp"

namespace top_icc {

namespace {

Visit task_visit(std::string id, const Task& task, const Vec2& velocity) {
  Visit v;
  v.id = std::move(id);
  v.kind = Kind::Task;
  v.position = vector2(task.position[0], task.position[1]);
  v.velocity = vector2(velocity[0], velocity[1]);
  v.task_id = task.id;
  v.has_task_id = true;
  v.validate();
  return v;
}

Solution build_partition(const Solution& base, const std::vector<Task>& tasks, int shift, const std::string& label) {
  Routes routes = base.r();
  int n = static_cast<int>(routes.size());
  for (int task_index = 0; task_index < static_cast<int>(tasks.size()); ++task_index) {
    const Task& task = tasks[task_index];
    int agent = (task_index + shift) % n;
    Route& route = routes[agent];
    Visit v = task_visit(label + ":" + std::to_string(agent) + ":" + task.id, task, route[0].velocity);
    route.insert(route.end() - 1, std::move(v));
  }
  return port::normalize(routes);
}

Solution cooperative_subset(const Solution& base, const std::vector<Task>& tasks) {
  Routes routes = base.r();
  for (int agent = 0; agent < static_cast<int>(routes.size()); ++agent) {
    Route& route = routes[agent];
    for (const auto& task : tasks) {
      Visit v = task_visit("cooperative:" + std::to_string(agent) + ":" + task.id, task, route[0].velocity);
      route.insert(route.end() - 1, std::move(v));
    }
  }
  return port::normalize(routes);
}

bool task_equal(const Task& a, const Task& b) { return a.id == b.id && a.position == b.position && a.reward == b.reward; }

}  // namespace

void partition_seeds(const Solution& base, const Problem& problem, PyRandom& rng, const SeedConsumer& consume) {
  if (problem.tasks.empty()) return;
  std::vector<Task> tasks = problem.tasks;
  std::vector<std::pair<double, std::string>> keys;
  std::vector<std::size_t> order(tasks.size());
  for (std::size_t i = 0; i < tasks.size(); ++i) {
    order[i] = i;
    keys.emplace_back(std::atan2(tasks[i].position[1] - problem.start[1], tasks[i].position[0] - problem.start[0]),
                      tasks[i].id);
  }
  std::stable_sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) { return keys[a] < keys[b]; });
  std::vector<Task> sorted_tasks;
  for (auto i : order) sorted_tasks.push_back(tasks[i]);
  for (int shift = 0; shift < problem.num_agents(); ++shift)
    if (!consume(build_partition(base, sorted_tasks, shift, "partition"))) return;
  std::vector<Task> shuffled = sorted_tasks;
  rng.shuffle(shuffled);
  consume(build_partition(base, shuffled, 0, "random-partition"));
}

void density_seeds(const Solution& base, const Problem& problem, const SeedConsumer& consume) {
  for (bool reward_weighted : {true, false}) {
    Routes routes = base.r();
    std::vector<Task> remaining = problem.tasks;
    while (!remaining.empty()) {
      bool have = false;
      double best_score = 0, best_neg_reward = 0;
      const std::string* best_id = nullptr;
      int best_agent = 0, best_index = 0;
      std::size_t best_task = 0;
      for (std::size_t t = 0; t < remaining.size(); ++t) {
        const Task& task = remaining[t];
        for (int agent = 0; agent < static_cast<int>(routes.size()); ++agent) {
          const Route& route = routes[agent];
          for (int index = 1; index < static_cast<int>(route.size()); ++index) {
            const Vec2& before = route[index - 1].position;
            const Vec2& after = route[index].position;
            double detour = py_hypot(before[0] - task.position[0], before[1] - task.position[1]) +
                            py_hypot(task.position[0] - after[0], task.position[1] - after[1]) -
                            py_hypot(before[0] - after[0], before[1] - after[1]);
            double score = reward_weighted ? detour / std::max(task.reward, 1e-12) : detour;
            double neg_reward = -task.reward;
            bool better = !have;
            if (have) {
              if (score != best_score) better = score < best_score;
              else if (neg_reward != best_neg_reward) better = neg_reward < best_neg_reward;
              else if (task.id != *best_id) better = task.id < *best_id;
              else if (agent != best_agent) better = agent < best_agent;
              else if (index != best_index) better = index < best_index;
              else better = false;
            }
            if (better) {
              have = true;
              best_score = score;
              best_neg_reward = neg_reward;
              best_id = &task.id;
              best_agent = agent;
              best_index = index;
              best_task = t;
            }
          }
        }
      }
      Task task = remaining[best_task];
      Route& route = routes[best_agent];
      Visit v = task_visit("density:" + std::to_string(reward_weighted ? 1 : 0) + ":" + std::to_string(best_agent) +
                               ":" + task.id,
                           task, route[0].velocity);
      route.insert(route.begin() + best_index, std::move(v));
      // list.remove(task): first equal element
      for (auto it = remaining.begin(); it != remaining.end(); ++it)
        if (task_equal(*it, task)) { remaining.erase(it); break; }
    }
    if (!consume(port::normalize(routes))) return;
  }
}

void cooperative_seeds(const Solution& base, const Problem& problem, const SeedConsumer& consume) {
  if (problem.num_agents() < 2) return;
  const MotionLimits& first_limit = problem.limits[0];
  const Vec2& first_velocity = problem.initial_velocities[0];
  for (int i = 0; i < problem.num_agents(); ++i)
    if (!(problem.limits[i] == first_limit) || problem.initial_velocities[i] != first_velocity) return;
  std::vector<Task> tasks = problem.tasks;
  std::vector<std::pair<double, std::string>> keys;
  std::vector<std::size_t> order(tasks.size());
  for (std::size_t i = 0; i < tasks.size(); ++i) {
    order[i] = i;
    keys.emplace_back(py_hypot(tasks[i].position[0] - problem.start[0], tasks[i].position[1] - problem.start[1]),
                      tasks[i].id);
  }
  std::stable_sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) { return keys[a] < keys[b]; });
  std::vector<Task> sorted_tasks;
  for (auto i : order) sorted_tasks.push_back(tasks[i]);
  if (!consume(cooperative_subset(base, sorted_tasks))) return;
  for (const auto& task : sorted_tasks)
    if (!consume(cooperative_subset(base, std::vector<Task>{task}))) return;
}

void run_seed_phases(Runner& runner, const Solution& direct) {
  auto phase = [&](const char* family) {
    return [&runner, family](Solution seed) {
      if (runner.initialization_exhausted()) return false;
      runner.evaluate(seed, family);
      return true;
    };
  };
  density_seeds(direct, runner.problem, phase("density_seed"));
  partition_seeds(direct, runner.problem, runner.rng, phase("partition_seed"));
  if (!runner.config.route_only) cooperative_seeds(direct, runner.problem, phase("cooperative_seed"));
}

void construct_reward_seed(Runner& runner, const Solution& base) {
  Solution current = base;
  while (!runner.initialization_exhausted()) {
    std::vector<Solution> candidates;
    generate_until(runner.neighborhood, "insert", current, "seed_construction", std::nullopt, std::nullopt,
                   runner.config.neighborhood_candidates, [&](Solution solution) {
                     std::optional<Solution> result = runner.evaluate(solution, "construction");
                     if (result && result->evaluation->reward() > current.evaluation->reward())
                       candidates.push_back(*result);
                     return !runner.initialization_exhausted();
                   });
    if (candidates.empty()) break;
    double best_reward = candidates[0].evaluation->reward();
    for (const auto& item : candidates)
      if (item.evaluation->reward() > best_reward) best_reward = item.evaluation->reward();
    std::vector<Solution> eligible;
    for (const auto& item : candidates)
      if (item.evaluation->reward() == best_reward) eligible.push_back(item);
    const bool reward_only = runner.config.objective_mode == "reward_only";
    auto primary = [&](const Solution& s) { return reward_only ? 0.0 : s.evaluation->objectives[1]; };
    std::vector<std::pair<double, const std::string*>> keys;
    std::vector<std::size_t> order(eligible.size());
    for (std::size_t i = 0; i < eligible.size(); ++i) {
      order[i] = i;
      keys.emplace_back(primary(eligible[i]), &repr_key(eligible[i]));
    }
    std::stable_sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) {
      if (keys[a].first != keys[b].first) return keys[a].first < keys[b].first;
      return *keys[a].second < *keys[b].second;
    });
    std::vector<Solution> ranked;
    std::size_t take = std::min<std::size_t>(3, order.size());
    for (std::size_t i = 0; i < take; ++i) ranked.push_back(eligible[order[i]]);
    current = runner.rng.choice(ranked);
  }
}

}  // namespace top_icc
