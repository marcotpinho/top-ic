// Matched TOP-CC harness variant (--matched, --matched --reward-only).
#pragma once
#include "harness.hpp"

namespace top_icc::cc {

class MatchedVariant : public Variant {
 public:
  explicit MatchedVariant(bool reward_only) : reward_only_(reward_only) {}

  std::string algorithm_name() const override;
  std::string objective_mode() const override { return reward_only_ ? "reward_only" : "reward_max_length"; }
  Json matched_protocol() const override;
  bool reward_only() const override { return reward_only_; }

  std::unique_ptr<Archive> make_archive(const Config& config) const override;
  std::unique_ptr<EvaluatorBase> make_evaluator(const Instance& instance, const Options& options) const override;
  bool snapshot_feasible(const Solution& solution, const Instance& instance, const Options& options) const override;
  void before_search(const Instance& instance, EvaluatorBase& evaluator, Archive& archive) override;
  void adjust_metrics(const Solution& source, Metrics& row, EvaluatorBase& evaluator) const override;

 private:
  bool reward_only_;
};

}  // namespace top_icc::cc
