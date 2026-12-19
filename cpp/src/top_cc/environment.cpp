#include "environment.hpp"

#include <cmath>

namespace top_icc::cc {

Instance load_instance(const std::string& path, double speed) {
  Instance inst;
  inst.raw = Json::parse_file(path);
  const Json& j = inst.raw;
  const Json& tasks = j.at("tasks");
  Environment& env = inst.env;
  env.tasks = static_cast<int>(tasks.size());
  for (std::size_t i = 0; i < tasks.size(); ++i) {
    const Json& p = tasks[i].at("position");
    env.x.push_back(p[0].as_double());
    env.y.push_back(p[1].as_double());
    env.rvalues.push_back(tasks[i].at("reward").as_double());
  }
  for (const char* key : {"end", "start"}) {
    env.x.push_back(j.at(key)[0].as_double());
    env.y.push_back(j.at(key)[1].as_double());
    env.rvalues.push_back(0.0);
  }
  const int n = env.points();
  env.dist.assign(static_cast<std::size_t>(n) * n, 0.0);
  for (int a = 0; a < n; ++a)
    for (int b = 0; b < n; ++b) {
      double dx = env.x[a] - env.x[b], dy = env.y[a] - env.y[b];
      env.dist[static_cast<std::size_t>(a) * n + b] = std::sqrt(dx * dx + dy * dy);
    }
  const Json& agents = j.at("agents");
  bool distance =
      j.has("budget_unit") && j.at("budget_unit").is_string() && j.at("budget_unit").as_string() == "distance";
  for (std::size_t i = 0; i < agents.size(); ++i) {
    inst.budgets.push_back(distance ? agents[i].at("distance_budget").as_double()
                                    : agents[i].at("time_budget").as_double() * speed);
    inst.speeds.push_back(speed);
  }
  inst.ctx.begin = env.begin_index();
  inst.ctx.end = env.end_index();
  inst.ctx.num_agents = static_cast<int>(agents.size());
  inst.ctx.budget = inst.budgets;
  inst.ctx.speeds = inst.speeds;
  return inst;
}

}  // namespace top_icc::cc
