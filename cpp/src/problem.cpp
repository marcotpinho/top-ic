#include "problem.hpp"

#include <algorithm>
#include <cmath>
#include <set>

#include "routing.hpp"

namespace top_icc {

namespace {

double jnum(const Json& v) {
  if (v.type() == Json::Type::Bool) return v.as_bool() ? 1.0 : 0.0;
  return v.as_double();
}

// core/problem/config.py::vector on a JSON array.
Vec2 jvector(const Json& v) {
  if (!v.is_array() || v.size() != 2) throw ValueError("Expected a finite 2D vector");
  double x = jnum(v[0]), y = jnum(v[1]);
  return vector2(x, y);
}

std::string py_str(const Json& v) {
  switch (v.type()) {
    case Json::Type::String: return v.as_string();
    case Json::Type::Int: return std::to_string(v.as_int());
    case Json::Type::Double: return format_double(v.as_double());
    case Json::Type::Bool: return v.as_bool() ? "True" : "False";
    case Json::Type::Null: return "None";
    default: throw std::logic_error("unsupported task id type");
  }
}

Json jvec(const Vec2& v) {
  Json a = Json::array();
  a.push_back(Json(v[0]));
  a.push_back(Json(v[1]));
  return a;
}

}  // namespace

const Task* Problem::find_task(const std::string& id) const {
  for (const Task& t : tasks)
    if (t.id == id) return &t;
  return nullptr;
}

FixedPointDistances& Problem::distances() const {
  if (!distances_) distances_ = std::make_shared<FixedPointDistances>(*this);
  return *distances_;
}

void Problem::finalize() {
  vector2(start[0], start[1]);
  vector2(end[0], end[1]);
  for (const Vec2& v : initial_velocities) vector2(v[0], v[1]);
  if (schema_version != 1 && schema_version != 2) throw ValueError("Unsupported instance schema");
  if (budget_unit != "seconds" && budget_unit != "distance")
    throw ValueError("Budget unit must be 'seconds' or 'distance'");
  bool bad = time_budgets.empty();
  for (double b : time_budgets)
    if (!std::isfinite(b) || b <= 0) bad = true;
  if (bad) throw ValueError("Explicit resource budgets must be finite and positive");
  if (limits.size() != static_cast<std::size_t>(num_agents()) ||
      initial_velocities.size() != static_cast<std::size_t>(num_agents()))
    throw ValueError("Per-agent array counts must match");
  std::set<std::string> ids;
  for (const Task& t : tasks) ids.insert(t.id);
  if (ids.size() != tasks.size()) throw ValueError("Duplicate task IDs");
  for (std::size_t i = 0; i < initial_velocities.size(); ++i)
    if (initial_velocities[i][0] == 0.0 && initial_velocities[i][1] == 0.0)
      initial_velocities[i] = moving_velocity(limits[i], start, end);
  for (std::size_t i = 0; i < initial_velocities.size(); ++i)
    for (int d = 0; d < 2; ++d)
      if (std::fabs(initial_velocities[i][d]) > limits[i].velocity[d])
        throw ValueError("Initial velocity exceeds axis limit");
}

std::vector<double> Problem::route_lengths(const Routes& routes) const {
  std::vector<double> out;
  for (const Route& route : routes) {
    std::vector<double> legs;
    for (std::size_t i = 0; i + 1 < route.size(); ++i)
      legs.push_back(py_hypot(route[i + 1].position[0] - route[i].position[0],
                              route[i + 1].position[1] - route[i].position[1]));
    out.push_back(py_sum(legs));
  }
  return out;
}

std::vector<double> Problem::budget_usage(const Routes& routes, const std::vector<double>& completion_times) const {
  if (budget_unit == "distance") return route_lengths(routes);
  return completion_times;
}

bool Problem::budgets_satisfied(const Routes& routes, const std::vector<double>& completion_times,
                                double tolerance) const {
  std::vector<double> usage = budget_usage(routes, completion_times);
  std::size_t n = std::min(usage.size(), time_budgets.size());
  for (std::size_t i = 0; i < n; ++i)
    if (!(usage[i] <= time_budgets[i] + tolerance)) return false;
  return true;
}

Problem Problem::from_json(const Json& data) {
  const Json* schema_j = data.find("schema_version");
  const Json* unit_j = data.find("budget_unit");
  int schema = 0;
  bool schema_ok = false;
  if (schema_j && schema_j->is_number()) {
    double s = schema_j->as_double();
    if (s == 1.0 || s == 2.0) { schema = static_cast<int>(s); schema_ok = true; }
  }
  std::string unit;
  bool unit_ok = unit_j && unit_j->is_string() &&
                 (unit_j->as_string() == "seconds" || unit_j->as_string() == "distance");
  if (unit_ok) unit = unit_j->as_string();
  if (!schema_ok || !unit_ok)
    throw ValueError("Expected schema_version 1/2 and budget_unit='seconds' or 'distance'");
  if (schema == 1 && unit != "seconds")
    throw ValueError("Schema 1 always means temporal budget; use schema 2 for distance");
  const Json& agents = data.at("agents");
  std::string field = unit == "distance" ? "distance_budget" : "time_budget";
  for (const Json& agent : agents.items())
    if (!agent.has(field)) throw ValueError("Every agent must provide " + field + " for budget_unit=" + unit);

  Problem p;
  for (const Json& t : data.at("tasks").items()) {
    std::string id = py_str(t.at("id"));
    const Json& pos = t.at("position");
    double reward = jnum(t.at("reward"));
    Vec2 position = jvector(pos);
    if (id.empty() || !std::isfinite(reward) || reward < 0)
      throw ValueError("Tasks need a stable ID and finite nonnegative reward");
    p.tasks.push_back(Task{id, position, reward});
  }
  const Json& start_j = data.at("start");
  const Json& end_j = data.at("end");
  for (const Json& a : agents.items()) {
    Vec2 vel = jvector(a.find("velocity_axis_limit") ? *a.find("velocity_axis_limit") : [] {
      Json j = Json::array(); j.push_back(Json(3)); j.push_back(Json(3)); return j; }());
    Vec2 acc = jvector(a.find("acceleration_axis_limit") ? *a.find("acceleration_axis_limit") : [] {
      Json j = Json::array(); j.push_back(Json(1.5)); j.push_back(Json(1.5)); return j; }());
    MotionLimits lim;
    lim.velocity = vel;
    lim.acceleration = acc;
    lim.validate();
    p.limits.push_back(lim);
  }
  p.start = jvector(start_j);
  p.end = jvector(end_j);
  for (const Json& a : agents.items()) p.time_budgets.push_back(jnum(a.at(field)));
  for (const Json& a : agents.items()) {
    if (const Json* v = a.find("initial_velocity")) p.initial_velocities.push_back(jvector(*v));
    else p.initial_velocities.push_back(Vec2{0.0, 0.0});
  }
  if (const Json* n = data.find("name")) p.name = n->as_string();
  p.schema_version = schema;
  p.budget_unit = unit;
  p.finalize();
  return p;
}

Json Problem::to_json() const {
  std::string field = budget_unit == "distance" ? "distance_budget" : "time_budget";
  Json o = Json::object();
  o.set("schema_version", Json(static_cast<long long>(schema_version)));
  o.set("budget_unit", Json(budget_unit));
  o.set("name", Json(name));
  o.set("start", jvec(start));
  o.set("end", jvec(end));
  Json ts = Json::array();
  for (const Task& t : tasks) {
    Json to = Json::object();
    to.set("id", Json(t.id));
    to.set("position", jvec(t.position));
    to.set("reward", Json(t.reward));
    ts.push_back(to);
  }
  o.set("tasks", ts);
  Json ag = Json::array();
  for (std::size_t i = 0; i < time_budgets.size(); ++i) {
    Json a = Json::object();
    a.set(field, Json(time_budgets[i]));
    a.set("velocity_axis_limit", jvec(limits.at(i).velocity));
    a.set("acceleration_axis_limit", jvec(limits.at(i).acceleration));
    a.set("initial_velocity", jvec(initial_velocities.at(i)));
    ag.push_back(a);
  }
  o.set("agents", ag);
  return o;
}

Problem Problem::load(const std::string& path) {
  std::size_t dot = path.rfind('.');
  std::size_t slash = path.find_last_of('/');
  bool json_suffix = dot != std::string::npos && (slash == std::string::npos || dot > slash + 1) &&
                     path.substr(dot) == ".json";
  if (!json_suffix)
    throw ValueError("Legacy text maps require explicit conversion to a seconds-budget JSON instance");
  return from_json(Json::parse_file(path));
}

}  // namespace top_icc
