#include "minimal_record.hpp"

#include <cmath>

#include "runner.hpp"

namespace topcc {

namespace {

constexpr double CHECKPOINT_STEP = 30.0;

// Python float floor division x // y for positive finite operands.
double py_floordiv(double x, double y) {
  double mod = std::fmod(x, y);
  double div = (x - mod) / y;
  if (mod != 0.0 && (y < 0) != (mod < 0)) div -= 1.0;
  double floordiv;
  if (div != 0.0) {
    floordiv = std::floor(div);
    if (div - floordiv > 0.5) floordiv += 1.0;
  } else {
    floordiv = std::copysign(0.0, x / y);
  }
  return floordiv;
}

}  // namespace

void MinimalRecorder::configure(const Config& config) {
  max_seconds_ = config.max_seconds;
  double horizon = config.max_cpu_seconds ? *config.max_cpu_seconds : config.max_seconds;
  total_checkpoints_ = std::isfinite(horizon) && horizon > 0 ? static_cast<long long>(py_floordiv(horizon, CHECKPOINT_STEP)) : 0;
}

void MinimalRecorder::emit(double t, const State& state) {
  Json o = Json::object();
  o.set("t", Json(t));
  o.set("best_reward", state.valid ? num_json(state.best, state.kind) : Json());
  o.set("front_size", state.valid ? Json(state.front) : Json());
  o.set("hypervolume", state.valid ? Json(state.hv) : Json());
  checkpoints_.push_back(std::move(o));
}

void MinimalRecorder::row(double elapsed, double best_reward, NumKind kind, long long front_size, double hypervolume) {
  if (!(elapsed <= max_seconds_)) return;
  while (next_checkpoint_ <= total_checkpoints_ && static_cast<double>(next_checkpoint_) * CHECKPOINT_STEP < elapsed) {
    emit(static_cast<double>(next_checkpoint_) * CHECKPOINT_STEP, prev_);
    ++next_checkpoint_;
  }
  prev_ = State{true, best_reward, kind, front_size, hypervolume};
}

void MinimalRecorder::tally(const SelectionRecord& selection, bool ruin_recreate_enabled) {
  if (ruin_recreate_enabled) ++shaken_;
  if (selection.source == SelectionSource::Elite) ++elite_expansions_;
  if (selection.has(SelectionRecord::HasShake) && selection.shake_attempts.size() > 1) {
    ++retried_;
    if (selection.shake_attempts.back().evaluated) ++successful_retries_;
  }
}

void MinimalRecorder::set_final(const std::string& kind, double observed) {
  final_kind_ = kind;
  final_observed_ = observed;
}

Json MinimalRecorder::core(const Runner& runner, const std::string& status) {
  if (!closed_) {
    while (next_checkpoint_ <= total_checkpoints_) {
      emit(static_cast<double>(next_checkpoint_) * CHECKPOINT_STEP, prev_);
      ++next_checkpoint_;
    }
    closed_ = true;
  }
  const Counter& counts = runner.counts;
  const CounterMap& families = runner.by_family;
  Json effort = Json::object();
  effort.set("search_wall_seconds", Json(final_observed_));
  effort.set("iterations", Json(runner.iterations));
  effort.set("exact_evaluations", Json(counts.geti("exact_evaluations")));
  effort.set("generated_candidates", Json(counts.geti("generated")));
  effort.set("stop_reason", Json(final_kind_));
  effort.set("status", Json(status));

  long long repair_evaluations = 0;
  for (const std::string& name : families.keys())
    if (name.rfind("communication_repair", 0) == 0) repair_evaluations += families.at(name).geti("exact_evaluations");
  Json repair = Json::object();
  repair.set("calls", Json(counts.geti("communication_repair_calls")));
  repair.set("reduced_cv", Json(counts.geti("communication_repair_reduced")));
  repair.set("zeroed_cv", Json(counts.geti("communication_repair_zeroed")));
  repair.set("repair_evaluations", Json(repair_evaluations));

  long long ruin_hits = 0, ruin_valid = 0;
  if (families.contains("ruin_recreate")) {
    ruin_hits = families.at("ruin_recreate").geti("cache_hits");
    ruin_valid = families.at("ruin_recreate").geti("valid");
  }
  Json perturbation = Json::object();
  perturbation.set("elite_expansions", Json(elite_expansions_));
  perturbation.set("duplicates", Json(ruin_hits));
  perturbation.set("expansions_with_retry", Json(retried_));
  perturbation.set("successful_retries", Json(successful_retries_));
  perturbation.set("expansions_returned_to_base", Json(shaken_ > ruin_valid ? shaken_ - ruin_valid : 0LL));
  Json counters = Json::object();
  counters.set("repair", std::move(repair));
  counters.set("perturbation", std::move(perturbation));

  Json cps = Json::array();
  for (const Json& c : checkpoints_) cps.push_back(c);
  Json out = Json::object();
  out.set("effort", std::move(effort));
  out.set("counters", std::move(counters));
  out.set("checkpoints", std::move(cps));
  return out;
}

}  // namespace topcc
