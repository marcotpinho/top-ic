#include "matched_variant.hpp"

#include <stdexcept>

#include "matched_archive.hpp"
#include "matched_evaluator.hpp"

namespace top_icc::cc {

std::string MatchedVariant::algorithm_name() const {
  return reward_only_ ? "TOPCC-matched-reward-only" : "TOPCC-matched";
}

Json MatchedVariant::matched_protocol() const {
  Json p = Json::object();
  p.set("revision", Json(2));
  p.set("feasibility_tolerance", Json(kFeasibilityTolerance));
  p.set("deduplicate_physical_routes", Json(true));
  p.set("common_direct_seed", Json(true));
  p.set("objective_mode", Json(objective_mode()));
  return p;
}

std::unique_ptr<Archive> MatchedVariant::make_archive(const Config& config) const {
  return std::make_unique<MatchedArchive>(config, reward_only_);
}

std::unique_ptr<EvaluatorBase> MatchedVariant::make_evaluator(const Instance& instance, const Options& options) const {
  return std::make_unique<MatchedEvaluator>(instance, options.comm_range, reward_only_);
}

bool MatchedVariant::snapshot_feasible(const Solution& solution, const Instance&, const Options&) const {
  return solution.constraint_violation <= kFeasibilityTolerance;
}

void MatchedVariant::before_search(const Instance& instance, EvaluatorBase& evaluator, Archive& archive) {
  std::vector<Solution> seed;
  seed.emplace_back(&instance.ctx, instance.env.tasks,
                    std::vector<double>(static_cast<std::size_t>(instance.ctx.num_agents) * instance.env.tasks, -1.0));
  evaluator.evaluate(seed);
  if (seed[0].constraint_violation != 0.0)
    throw std::runtime_error("Common direct seed must satisfy matched communication and resource constraints");
  archive.update_archive(seed);
}

void MatchedVariant::adjust_metrics(const Solution& source, Metrics& row, EvaluatorBase& evaluator) const {
  Json physical;
  const bool found = static_cast<MatchedEvaluator&>(evaluator).physical_dict(source, physical);
  row.constant_connected = found && physical.at("feasible").as_bool();
  if (!found) return;
  const Json& times = physical.at("completion_times");
  row.completion_times.clear();
  double sum = 0.0;
  for (std::size_t i = 0; i < times.size(); ++i) {
    double t = times.item(i).as_double();
    row.completion_times.push_back(t);
    sum += t;
  }
  row.mean_completion_time = row.completion_times.empty() ? 0.0 : sum / static_cast<double>(row.completion_times.size());
  row.has_kinematic = true;
  row.kinematic_solution = std::move(physical);
}

}  // namespace top_icc::cc
