// Core value types mirroring the Python entities (frozen dataclasses).
#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

#include "pymath.hpp"

namespace top_icc {

using Vec2 = std::array<double, 2>;

struct ValueError : std::runtime_error {
  using std::runtime_error::runtime_error;
};
struct MotionError : ValueError {
  using ValueError::ValueError;
};
struct ContactUncertain : ValueError {
  using ValueError::ValueError;
};

inline Vec2 vector2(double x, double y) {
  if (!std::isfinite(x) || !std::isfinite(y)) throw ValueError("Expected a finite 2D vector");
  return {x, y};
}

struct MotionLimits {
  Vec2 velocity{3.0, 3.0};
  Vec2 acceleration{1.5, 1.5};
  void validate() const {
    if (std::min({velocity[0], velocity[1], acceleration[0], acceleration[1]}) <= 0)
      throw ValueError("Axis limits must be positive");
  }
  bool operator==(const MotionLimits& o) const {
    return velocity == o.velocity && acceleration == o.acceleration;
  }
};

struct State {
  Vec2 position{0.0, 0.0};
  Vec2 velocity{0.0, 0.0};
  bool operator==(const State& o) const { return position == o.position && velocity == o.velocity; }
};

struct MotionPiece {
  Vec2 position;
  Vec2 velocity;
  Vec2 acceleration;
  double duration;
  double start_time = 0.0;

  State state(double t) const {
    return State{
        {position[0] + velocity[0] * t + 0.5 * acceleration[0] * t * t,
         position[1] + velocity[1] * t + 0.5 * acceleration[1] * t * t},
        {velocity[0] + acceleration[0] * t, velocity[1] + acceleration[1] * t}};
  }
};

struct Connection {
  std::vector<MotionPiece> pieces;
  double duration = 0.0;
};

constexpr double MOTION_TOL = 1e-8;

struct AgentTrajectory {
  std::vector<MotionPiece> pieces;
  double completion_time = 0.0;
  State start;
  State end;

  State state(double t) const {
    if (t < 0) throw ValueError("Time must be nonnegative");
    if (t > completion_time) return State{end.position, {0.0, 0.0}};
    if (t == completion_time) return end;
    for (const auto& piece : pieces)
      if (piece.start_time <= t && t <= piece.start_time + piece.duration + MOTION_TOL)
        return piece.state(std::min(piece.duration, std::max(0.0, t - piece.start_time)));
    return start;
  }
};
using TrajectoryPtr = std::shared_ptr<const AgentTrajectory>;

struct Task {
  std::string id;
  Vec2 position;
  double reward;
};

enum class Kind : unsigned char { Start, Task, Free, End };
inline const char* kind_name(Kind k) {
  switch (k) {
    case Kind::Start: return "START";
    case Kind::Task: return "TASK";
    case Kind::Free: return "FREE";
    case Kind::End: return "END";
  }
  return "";
}
inline Kind kind_from(const std::string& s) {
  if (s == "START") return Kind::Start;
  if (s == "TASK") return Kind::Task;
  if (s == "FREE") return Kind::Free;
  if (s == "END") return Kind::End;
  throw ValueError("Invalid visit kind");
}

struct Visit {
  std::string id;
  Kind kind = Kind::Free;
  Vec2 position{0.0, 0.0};
  Vec2 velocity{0.0, 0.0};
  std::string task_id;
  bool has_task_id = false;

  // dataclass __post_init__ validation; Python reruns it on dataclasses.replace.
  void validate() const {
    vector2(position[0], position[1]);
    vector2(velocity[0], velocity[1]);
    if (velocity[0] == 0.0 && velocity[1] == 0.0) throw ValueError("Visit velocity must be nonzero");
    if (id.empty()) throw ValueError("Visit needs a stable ID");
    if (kind == Kind::Task && (!has_task_id || task_id.empty()))
      throw ValueError("Task visit needs a task ID");
  }
};

using Route = std::vector<Visit>;
using Routes = std::vector<Route>;

}  // namespace top_icc
