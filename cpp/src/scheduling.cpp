#include "scheduling.hpp"

#include "motion.hpp"

namespace top_icc {

ScheduleResult schedule(const Routes& routes, const Problem& problem) {
  ScheduleResult out;
  for (std::size_t agent = 0; agent < routes.size(); ++agent) {
    const Route& route = routes[agent];
    double elapsed = 0.0;
    std::vector<std::pair<double, double>> pairs{{elapsed, elapsed}};
    std::vector<double> connection_times;
    for (std::size_t i = 0; i + 1 < route.size(); ++i) {
      double duration = connect(State{route[i].position, route[i].velocity},
                                State{route[i + 1].position, route[i + 1].velocity},
                                problem.limits.at(agent))->duration;
      connection_times.push_back(duration);
      elapsed += duration;
      pairs.emplace_back(elapsed, elapsed);
    }
    out.timing.push_back(std::move(pairs));
    out.durations.push_back(std::move(connection_times));
  }
  return out;
}

}  // namespace top_icc
