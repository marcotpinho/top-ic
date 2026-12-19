#include "connector_reconstruction.hpp"

#include <algorithm>
#include <stdexcept>

#include "motion.hpp"

namespace top_icc {

SuffixReconstruction reconstruct_connection_suffix(int agent, const Route& route, const Solution& parent,
                                                   const RouteEdit& edit, const Problem& problem) {
  const Evaluation& pe = *parent.evaluation;
  const AgentTrajectory& old_trajectory = *pe.trajectories.at(agent);
  const RouteTimeline& old_timeline = *pe.timelines.at(agent);
  int n = static_cast<int>(route.size());
  int connector = std::min(std::max(0, edit.first_changed_connector), n - 2);
  if (connector < 0 || connector >= static_cast<int>(old_timeline.connector_piece_ranges.size()))
    throw std::out_of_range("tuple index out of range");
  std::size_t piece_end = static_cast<std::size_t>(old_timeline.connector_piece_ranges[connector].first);
  std::vector<MotionPiece> pieces(old_trajectory.pieces.begin(),
                                  old_trajectory.pieces.begin() + std::min(piece_end, old_trajectory.pieces.size()));
  auto take = [&](std::size_t k, std::size_t size) { return std::min(k, size); };
  std::vector<double> durations(old_timeline.connector_durations.begin(),
                                old_timeline.connector_durations.begin() +
                                    take(connector, old_timeline.connector_durations.size()));
  std::vector<std::pair<int, int>> ranges(old_timeline.connector_piece_ranges.begin(),
                                          old_timeline.connector_piece_ranges.begin() +
                                              take(connector, old_timeline.connector_piece_ranges.size()));
  std::vector<std::pair<double, double>> times(old_timeline.visit_times.begin(),
                                               old_timeline.visit_times.begin() +
                                                   take(connector + 1, old_timeline.visit_times.size()));
  if (times.empty()) throw std::out_of_range("list index out of range");
  double elapsed = times.back().first;
  int rebuilt = 0;
  for (int i = connector; i + 1 < n; ++i) {
    ConnectionPtr connection = connect(State{route[i].position, route[i].velocity},
                                       State{route[i + 1].position, route[i + 1].velocity},
                                       problem.limits.at(agent));
    ++rebuilt;
    int piece_start = static_cast<int>(pieces.size());
    for (MotionPiece piece : connection->pieces) {
      piece.start_time = piece.start_time + elapsed;
      pieces.push_back(piece);
    }
    ranges.emplace_back(piece_start, static_cast<int>(pieces.size()));
    durations.push_back(connection->duration);
    elapsed += connection->duration;
    times.emplace_back(elapsed, elapsed);
  }
  auto trajectory = std::make_shared<AgentTrajectory>();
  trajectory->pieces = std::move(pieces);
  trajectory->completion_time = elapsed;
  trajectory->start = State{route.front().position, route.front().velocity};
  trajectory->end = State{route.back().position, route.back().velocity};
  auto timeline = std::make_shared<RouteTimeline>();
  timeline->connector_durations = std::move(durations);
  timeline->connector_piece_ranges = std::move(ranges);
  timeline->visit_times = times;
  timeline->completion_time = elapsed;
  double old_completion = old_timeline.completion_time;
  TimingImpact impact;
  impact.agent = agent;
  impact.first_changed_connector = connector;
  impact.first_changed_time = old_timeline.visit_times.at(connector).first;
  impact.old_completion_time = old_completion;
  impact.new_completion_time = elapsed;
  std::size_t m = std::min(times.size(), old_timeline.visit_times.size());
  for (std::size_t index = 0; index < m; ++index)
    impact.visit_deltas.push_back(times[index].first - old_timeline.visit_times[index].first);
  SuffixReconstruction out;
  out.trajectory = std::move(trajectory);
  out.visit_times = std::move(times);
  out.timeline = std::move(timeline);
  out.impact = std::move(impact);
  out.connector = connector;
  out.rebuilt = rebuilt;
  return out;
}

}  // namespace top_icc
