#include "neighborhood.hpp"

#include <algorithm>
#include <chrono>
#include <set>

#include "neighborhoods.hpp"

namespace topcc {

const std::vector<std::string>& Neighborhood::ICC() {
  static const std::vector<std::string> names{"insert", "remove", "two_opt", "assignment", "free_segment",
                                              "velocity_change"};
  return names;
}

Neighborhood::Neighborhood(const Problem& problem, const Config& config, PyRandom& rng)
    : problem_(problem), config_(config), rng_(rng) {
  std::set<std::string> disabled(config.disabled.begin(), config.disabled.end());
  if (!config.free_moves_enabled) disabled.insert("free_segment");
  if (!config.optimize_velocities) disabled.insert("velocity_change");
  for (const auto& name : ICC())
    if (!disabled.count(name)) names.push_back(name);
}

namespace {

// profiling(execution, "generation_seconds") on a dict row: the key is appended on scope exit.
struct GenerationTimer {
  std::vector<Json>& rows;
  std::size_t index;
  std::chrono::steady_clock::time_point start = std::chrono::steady_clock::now();
  ~GenerationTimer() {
    double elapsed = std::chrono::duration<double>(std::chrono::steady_clock::now() - start).count();
    Json& row = rows[index];
    const Json* old = row.find("generation_seconds");
    double base = old ? old->as_double() : 0.0;
    row.set("generation_seconds", base + elapsed);
  }
};

}  // namespace

void Neighborhood::generate(const std::string& name, const Solution& solution, const std::string& phase,
                            std::optional<long long> iteration, std::optional<long long> pass_index,
                            std::optional<long long> candidate_limit, const std::function<void(Solution)>& emit) {
  if (std::find(names.begin(), names.end(), name) == names.end())
    throw ValueError("Disabled or unknown neighborhood: " + name);
  long long limit = config_.neighborhood_candidates;
  if (candidate_limit) limit = std::min<long long>(limit, *candidate_limit);
  // dataclasses.replace re-runs Config.__post_init__, which rejects a non-positive candidate count
  if (limit != config_.neighborhood_candidates && limit <= 0) throw ValueError("Search counts must be positive");
  const Config* family_config = &config_;
  Config limited;
  if (limit != config_.neighborhood_candidates) {
    limited = config_;
    limited.neighborhood_candidates = static_cast<int>(limit);
    family_config = &limited;
  }
  Json row = Json::object();
  row.set("sequence", static_cast<long long>(executions.size()) + 1);
  row.set("neighborhood", name);
  row.set("phase", phase);
  row.set("iteration", iteration ? Json(*iteration) : Json());
  row.set("pass", pass_index ? Json(*pass_index) : Json());
  row.set("candidates_generated", 0LL);
  executions.push_back(std::move(row));
  const std::size_t index = executions.size() - 1;
  GenerationTimer timer{executions, index};
  const long long cap = limit;
  if (cap <= 0) return;  // islice(candidates, cap) never advances the generator
  long long count = 0;
  EmitStop wrapped = [&](Solution candidate) {
    ++count;
    executions[index].set("candidates_generated", count);
    emit(std::move(candidate));
    return count < cap;
  };
  generate_family(name, solution, problem_, *family_config, rng_, wrapped);
}

std::vector<Solution> Neighborhood::generate_all(const std::string& name, const Solution& solution,
                                                 const std::string& phase, std::optional<long long> iteration,
                                                 std::optional<long long> pass_index,
                                                 std::optional<long long> candidate_limit) {
  std::vector<Solution> out;
  generate(name, solution, phase, iteration, pass_index, candidate_limit, [&](Solution s) { out.push_back(std::move(s)); });
  return out;
}

}  // namespace topcc
