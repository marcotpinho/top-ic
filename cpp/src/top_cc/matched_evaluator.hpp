// Matched TOP-CC evaluator: scores TOP-CC route proposals with the TOP-ICC C++ physical evaluator
// (comparison harness KinematicEvaluator). Score = (reward or 0 when invalid, -max route length or 0 if reward_only).
#pragma once
#include <memory>

#include "environment.hpp"
#include "evaluator_iface.hpp"

namespace top_icc::cc {

constexpr double kFeasibilityTolerance = 1e-13;

class MatchedEvaluator : public EvaluatorBase {
 public:
  MatchedEvaluator(const Instance& instance, double comm_range, bool reward_only);
  ~MatchedEvaluator() override;
  void evaluate(std::vector<Solution>& solutions) override;

  // Physical evaluation (solution_to_dict) of the last scoring of `source`; false when the solution was
  // invalid or evicted from the 4096-entry FIFO cache.
  bool physical_dict(const Solution& source, Json& out) const;

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

}  // namespace top_icc::cc
