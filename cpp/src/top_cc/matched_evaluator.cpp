#include "matched_evaluator.hpp"

#include <algorithm>
#include <limits>
#include <string>

#include "../evaluator.hpp"
#include "../problem.hpp"
#include "../result_io.hpp"
#include "../routing.hpp"

namespace topcc::cc {

namespace {

std::string route_repr(const Solution& s) {
  std::string key;
  for (const std::vector<int>& path : s.get_solution_paths()) {
    for (int node : path) key += std::to_string(node) + ",";
    key += ";";
  }
  return key;
}

}  // namespace

struct MatchedEvaluator::Impl {
  ::topcc::Problem problem;
  ::topcc::Config config;
  std::unique_ptr<::topcc::Evaluator> evaluator;
  bool reward_only;
  ::topcc::FifoCache<::topcc::Solution> saved;

  Impl(const Instance& instance, double radius, bool reward_only_mode) : reward_only(reward_only_mode) {
    problem = ::topcc::Problem::from_json(instance.raw);
    config.comm_range = radius;
    config.recurrence_bound = 0;
    config.objective_mode = "reward_length";
    config.structural_decoder = true;
    config.finalize();
    evaluator = std::make_unique<::topcc::Evaluator>(problem, config);
  }
};

MatchedEvaluator::MatchedEvaluator(const Instance& instance, double comm_range, bool reward_only)
    : impl_(std::make_unique<Impl>(instance, comm_range, reward_only)) {}

MatchedEvaluator::~MatchedEvaluator() = default;

void MatchedEvaluator::evaluate(std::vector<Solution>& solutions) {
  if (solutions.empty()) return;
  begin_batch(solutions.size());
  Impl& m = *impl_;
  const ::topcc::Problem& problem = m.problem;
  for (Solution& source : solutions) {
    if (stop()) stop()->check_deadline();
    ::topcc::Routes routes;
    std::vector<std::vector<int>> paths = source.get_solution_paths();
    for (std::size_t agent = 0; agent < paths.size(); ++agent) {
      const ::topcc::Vec2 velocity = problem.initial_velocities.at(agent);
      ::topcc::Route route;
      const std::string prefix = std::to_string(agent) + ":";
      ::topcc::Visit start;
      start.id = prefix + "start";
      start.kind = ::topcc::Kind::Start;
      start.position = problem.start;
      start.velocity = velocity;
      start.validate();
      route.push_back(std::move(start));
      for (std::size_t i = 1; i + 1 < paths[agent].size(); ++i) {
        const ::topcc::Task& task = problem.tasks.at(static_cast<std::size_t>(paths[agent][i]));
        ::topcc::Visit visit;
        visit.id = prefix + task.id;
        visit.kind = ::topcc::Kind::Task;
        visit.position = task.position;
        visit.velocity = velocity;
        visit.task_id = task.id;
        visit.has_task_id = true;
        visit.validate();
        route.push_back(std::move(visit));
      }
      ::topcc::Visit end;
      end.id = prefix + "end";
      end.kind = ::topcc::Kind::End;
      end.position = problem.end;
      end.velocity = velocity;
      end.validate();
      route.push_back(std::move(end));
      routes.push_back(std::move(route));
    }
    ::topcc::Solution decoded = ::topcc::decode_structural(::topcc::Solution(std::move(routes)), problem);
    ::topcc::Solution scored = m.evaluator->evaluate(decoded);
    const ::topcc::Evaluation& ev = *scored.evaluation;

    double cv = std::numeric_limits<double>::infinity();
    if (ev.valid) cv = ev.comm_violation <= kFeasibilityTolerance ? 0.0 : ev.comm_violation;
    source.constraint_violation = cv;
    double max_length = 0.0;
    {
      std::vector<double> lengths = problem.route_lengths(decoded.r());
      if (!lengths.empty()) max_length = *std::max_element(lengths.begin(), lengths.end());
    }
    source.score = {ev.valid ? ev.reward() : 0.0, m.reward_only ? 0.0 : -max_length};
    if (ev.valid) {
      m.saved.put(route_repr(source), scored);
      if (m.saved.size() > 4096) m.saved.pop_oldest();
    }
    HistoryRow row;
    row.time = steady_seconds();
    row.has_reward = ev.valid && cv <= kFeasibilityTolerance;
    row.reward = row.has_reward ? ev.reward() : 0.0;
    row.has_cv = true;
    row.cv_finite = cv != std::numeric_limits<double>::infinity();
    row.cv = cv;
    push_history(row);
  }
}

bool MatchedEvaluator::physical_dict(const Solution& source, Json& out) const {
  const ::topcc::Solution* scored = impl_->saved.get(route_repr(source));
  if (!scored) return false;
  out = ::topcc::solution_to_dict(*scored);
  return true;
}

}  // namespace topcc::cc
