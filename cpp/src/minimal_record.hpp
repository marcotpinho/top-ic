// Online "minimal record": per-run summary computed without accumulating histories.
#pragma once
#include <string>
#include <vector>

#include "config.hpp"
#include "history.hpp"
#include "json.hpp"
#include "record_mode.hpp"

namespace top_icc {

class Runner;

class MinimalRecorder {
 public:
  void configure(const Config& config);
  // State of one completed iteration row (objective_history row); rows past max_seconds are ignored.
  void row(double elapsed, double best_reward, NumKind kind, long long front_size, double hypervolume);
  void tally(const SelectionRecord& selection, bool ruin_recreate_enabled);
  void set_final(const std::string& kind, double observed);
  Json core(const Runner& runner, const std::string& status);  // effort, counters, checkpoints (closes the checkpoints)

 private:
  struct State {
    bool valid = false;
    double best = 0.0;
    NumKind kind = NumKind::Double;
    long long front = 0;
    double hv = 0.0;
  };
  void emit(double t, const State& state);

  double max_seconds_ = 0.0;
  long long total_checkpoints_ = 0;
  long long next_checkpoint_ = 1;
  State prev_;
  bool closed_ = false;
  std::vector<Json> checkpoints_;
  long long elite_expansions_ = 0, shaken_ = 0, retried_ = 0, successful_retries_ = 0;
  std::string final_kind_;
  double final_observed_ = 0.0;
};

}  // namespace top_icc
