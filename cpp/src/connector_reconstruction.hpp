// Incremental reconstruction of a route trajectory after a local edit
// (core/motion/connector_reconstruction.py).
#pragma once
#include <memory>
#include <utility>
#include <vector>

#include "problem.hpp"
#include "solution.hpp"
#include "types.hpp"

namespace top_icc {

struct SuffixReconstruction {
  TrajectoryPtr trajectory;
  std::vector<std::pair<double, double>> visit_times;  // frozen_times
  std::shared_ptr<const RouteTimeline> timeline;
  TimingImpact impact;
  int connector = 0;
  int rebuilt = 0;
};

SuffixReconstruction reconstruct_connection_suffix(int agent, const Route& route, const Solution& parent,
                                                   const RouteEdit& edit, const Problem& problem);

}  // namespace top_icc
