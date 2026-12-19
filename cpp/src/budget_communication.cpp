#include "budget_communication.hpp"

#include <stdexcept>

namespace top_icc {

namespace {
// Python max/min keep the first operand on ties.
double pmax(double a, double b) { return b > a ? b : a; }
double pmin(double a, double b) { return b < a ? b : a; }
}  // namespace

std::vector<Interval> budget_contacts(const std::vector<MotionPiece>& pieces, const AgentTrajectory& other,
                                      double horizon, double radius, double start, double end) {
  std::vector<Interval> intervals;
  std::vector<MotionPiece> other_pieces = trajectory_pieces(other, horizon);
  for (const auto& first : pieces) {
    if (first.start_time > end || first.start_time + first.duration < start) continue;
    for (const auto& second : other_pieces) {
      double left = pmax(pmax(start, first.start_time), second.start_time);
      double right = pmin(pmin(end, first.start_time + first.duration), second.start_time + second.duration);
      if (right < left) continue;
      State a = first.state(pmax(0.0, left - first.start_time));
      State b = second.state(pmax(0.0, left - second.start_time));
      std::vector<Interval> local = range_intervals(
          Vec2{a.position[0] - b.position[0], a.position[1] - b.position[1]},
          Vec2{a.velocity[0] - b.velocity[0], a.velocity[1] - b.velocity[1]},
          Vec2{first.acceleration[0] - second.acceleration[0], first.acceleration[1] - second.acceleration[1]},
          right - left, radius);
      for (const auto& se : local) intervals.emplace_back(left + se.first, left + se.second);
    }
  }
  return merge_intervals(std::move(intervals));
}

bool preserves_local_contacts(Runner& runner, const std::vector<TrajectoryPtr>& old_trajectories,
                              const std::vector<TrajectoryPtr>& new_trajectories, int agent, double old_start,
                              double old_end, double new_start, double new_end) {
  bool have = false;
  double horizon = 0.0;
  for (const auto* group : {&old_trajectories, &new_trajectories})
    for (const auto& t : *group) {
      if (!have || t->completion_time > horizon) horizon = t->completion_time;
      have = true;
    }
  if (!have) throw std::logic_error("max() arg is an empty sequence");
  double tolerance = runner.config.contact_tolerance;
  for (std::size_t other_agent = 0; other_agent < new_trajectories.size(); ++other_agent) {
    const AgentTrajectory& other = *new_trajectories[other_agent];
    if (runner.exhausted()) return false;
    if (static_cast<int>(other_agent) == agent) continue;
    std::vector<Interval> old = budget_contacts(old_trajectories[agent]->pieces, *old_trajectories[other_agent],
                                                horizon, runner.config.comm_range, old_start, old_end);
    if (old.empty()) continue;
    std::vector<Interval> fresh = budget_contacts(new_trajectories[agent]->pieces, other, horizon,
                                                  runner.config.comm_range, new_start, new_end);
    for (const auto& ab : old) {
      bool covered = false;
      for (const auto& cd : fresh)
        if (cd.first <= ab.first + tolerance && cd.second >= ab.second - tolerance) { covered = true; break; }
      if (!covered) return false;
    }
  }
  return true;
}

}  // namespace top_icc
