// Local contact preservation when a budget repair removes a FREE visit (core/repair/budget_communication.py).
#pragma once
#include <vector>

#include "contacts.hpp"
#include "runner.hpp"
#include "types.hpp"

namespace top_icc {

// _contacts(pieces, other, horizon, radius, start, end)
std::vector<Interval> budget_contacts(const std::vector<MotionPiece>& pieces, const AgentTrajectory& other,
                                      double horizon, double radius, double start, double end);

bool preserves_local_contacts(Runner& runner, const std::vector<TrajectoryPtr>& old_trajectories,
                              const std::vector<TrajectoryPtr>& new_trajectories, int agent, double old_start,
                              double old_end, double new_start, double new_end);

}  // namespace top_icc
