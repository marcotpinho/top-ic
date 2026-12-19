// Search stop control: wall clock, process CPU time and evaluation caps.
#pragma once
#include <time.h>

#include <chrono>
#include <limits>
#include <string>

namespace top_icc::cc {

inline double steady_seconds() {
  return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

inline double process_cpu_seconds() {
  timespec ts{};
  clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &ts);
  return static_cast<double>(ts.tv_sec) + static_cast<double>(ts.tv_nsec) * 1e-9;
}

enum class StopReason { None, TimeLimit, CpuTimeLimit, EvaluationLimit, IterationLimit };

inline std::string stop_status(StopReason r) {
  switch (r) {
    case StopReason::TimeLimit: return "time_limit";
    case StopReason::CpuTimeLimit: return "cpu_time_limit";
    case StopReason::EvaluationLimit: return "evaluation_limit";
    case StopReason::IterationLimit: return "iteration_limit";
    default: return "ok";
  }
}

struct SearchStop {
  StopReason reason;
};

class StopControl {
 public:
  // wall_seconds / cpu_seconds <= 0 disable... wall must be > 0; cpu_seconds <= 0 disables the CPU limit;
  // max_evaluations < 0 disables the cap.
  void arm(double wall_seconds, double cpu_seconds, long long max_evaluations) {
    armed_ = true;
    wall_deadline_ = steady_seconds() + wall_seconds;
    cpu_deadline_ = cpu_seconds > 0 ? process_cpu_seconds() + cpu_seconds : std::numeric_limits<double>::infinity();
    max_evaluations_ = max_evaluations;
  }
  void disarm() { armed_ = false; }

  void check_deadline() const {
    if (!armed_) return;
    if (steady_seconds() >= wall_deadline_) throw SearchStop{StopReason::TimeLimit};
    if (cpu_deadline_ != std::numeric_limits<double>::infinity() && process_cpu_seconds() >= cpu_deadline_)
      throw SearchStop{StopReason::CpuTimeLimit};
  }

  // Called by evaluators before scoring a non-empty batch.
  void check_evaluations(long long evaluated_so_far) const {
    if (armed_ && max_evaluations_ >= 0 && evaluated_so_far >= max_evaluations_)
      throw SearchStop{StopReason::EvaluationLimit};
  }

 private:
  bool armed_ = false;
  double wall_deadline_ = 0.0;
  double cpu_deadline_ = std::numeric_limits<double>::infinity();
  long long max_evaluations_ = -1;
};

}  // namespace top_icc::cc
