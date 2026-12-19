// Evaluator interface shared by the native and matched TOP-CC variants.
#pragma once
#include <utility>
#include <vector>

#include "json.hpp"
#include "solution.hpp"
#include "stop.hpp"

namespace top_icc::cc {

// One row of the anytime history. `time` is steady-clock seconds (Python perf_counter).
struct HistoryRow {
  double time = 0.0;
  bool has_reward = false;
  double reward = 0.0;
  bool has_cv = false;  // matched rows add the "cv" key (null when !cv_finite)
  bool cv_finite = false;
  double cv = 0.0;
};

class EvaluatorBase {
 public:
  virtual ~EvaluatorBase() = default;

  // Scores every solution in place (sets Solution::score). Implementations must call begin_batch(n) first
  // (which enforces --max-evaluations and counts the batch), call stop()->check_deadline() periodically, and
  // push one history row per non-empty batch via push_history().
  virtual void evaluate(std::vector<Solution>& solutions) = 0;

  void evaluate_one(Solution& s) {
    std::vector<Solution> one;
    one.push_back(std::move(s));
    evaluate(one);
    s = std::move(one[0]);
  }

  long long evaluations() const { return evaluations_; }
  const std::vector<HistoryRow>& history() const { return history_; }
  void set_stop(const StopControl* stop) { stop_ = stop; }
  const StopControl* stop() const { return stop_; }

 protected:
  void begin_batch(std::size_t n) {
    if (n == 0) return;
    if (stop_) stop_->check_evaluations(evaluations_);
    evaluations_ += static_cast<long long>(n);
  }
  void push_history(HistoryRow row) { history_.push_back(row); }

 private:
  long long evaluations_ = 0;
  std::vector<HistoryRow> history_;
  const StopControl* stop_ = nullptr;
};

}  // namespace top_icc::cc
