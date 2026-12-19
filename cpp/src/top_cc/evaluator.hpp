// Native TOP-CC evaluator: (reward, RSSI at the max pairwise distance, -max path length).
#pragma once
#include "environment.hpp"
#include "evaluator_iface.hpp"

namespace top_icc::cc {

class NativeEvaluator : public EvaluatorBase {
 public:
  explicit NativeEvaluator(const Environment& env, double tx_power = -30.0, double path_loss_exponent = 2.0)
      : env_(env), tx_power_(tx_power), exponent_(path_loss_exponent) {}
  void evaluate(std::vector<Solution>& solutions) override;

 private:
  const Environment& env_;
  double tx_power_, exponent_;
  void score(Solution& s);
};

}  // namespace top_icc::cc
