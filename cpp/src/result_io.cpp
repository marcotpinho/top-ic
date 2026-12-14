#include "result_io.hpp"

#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <limits>

#include "entity_json.hpp"
#include "motion.hpp"
#include "physical_audit.hpp"
#include "rssi.hpp"

namespace topcc {

namespace {

constexpr double INF = std::numeric_limits<double>::infinity();

void escape_ascii(std::string& out, const std::string& s) {
  out += '"';
  std::size_t i = 0;
  auto emit_u = [&](unsigned cp) {
    char b[8];
    std::snprintf(b, sizeof b, "\\u%04x", cp);
    out += b;
  };
  while (i < s.size()) {
    unsigned char c = static_cast<unsigned char>(s[i]);
    if (c < 0x80) {
      switch (c) {
        case '"': out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        case '\b': out += "\\b"; break;
        case '\f': out += "\\f"; break;
        default:
          if (c < 0x20 || c == 0x7f) emit_u(c);
          else out += static_cast<char>(c);
      }
      ++i;
      continue;
    }
    unsigned cp = 0;
    int extra = 0;
    if ((c & 0xE0) == 0xC0) { cp = c & 0x1F; extra = 1; }
    else if ((c & 0xF0) == 0xE0) { cp = c & 0x0F; extra = 2; }
    else if ((c & 0xF8) == 0xF0) { cp = c & 0x07; extra = 3; }
    else { cp = 0xFFFD; }
    ++i;
    for (int k = 0; k < extra && i < s.size(); ++k, ++i) cp = (cp << 6) | (static_cast<unsigned char>(s[i]) & 0x3F);
    if (cp > 0xFFFF) {
      cp -= 0x10000;
      emit_u(0xD800 | (cp >> 10));
      emit_u(0xDC00 | (cp & 0x3FF));
    } else {
      emit_u(cp);
    }
  }
  out += '"';
}

void dump_value(std::string& out, const Json& v, int indent, bool allow_nan, int level) {
  const bool pretty = indent >= 0;
  const char* item_sep = pretty ? "," : (indent == -2 ? ", " : ",");
  const char* key_sep = (pretty || indent == -2) ? ": " : ":";
  auto nl = [&](int lv) {
    if (pretty) {
      out += '\n';
      out.append(static_cast<std::size_t>(indent) * static_cast<std::size_t>(lv), ' ');
    }
  };
  switch (v.type()) {
    case Json::Type::Null: out += "null"; break;
    case Json::Type::Bool: out += v.as_bool() ? "true" : "false"; break;
    case Json::Type::Int: out += std::to_string(v.as_int()); break;
    case Json::Type::Double: {
      double d = v.as_double();
      if (!std::isfinite(d) && !allow_nan)
        throw ValueError(std::string("Out of range float values are not JSON compliant: ") +
                         (std::isnan(d) ? "nan" : (d > 0 ? "inf" : "-inf")));
      out += format_double(d);
      break;
    }
    case Json::Type::String: escape_ascii(out, v.as_string()); break;
    case Json::Type::Array:
      if (v.size() == 0) { out += "[]"; break; }
      out += '[';
      for (std::size_t i = 0; i < v.size(); ++i) {
        if (i) out += item_sep;
        nl(level + 1);
        if (v.is_lazy()) dump_value(out, v.item(i), indent, allow_nan, level + 1);
        else dump_value(out, v[i], indent, allow_nan, level + 1);
      }
      nl(level);
      out += ']';
      break;
    case Json::Type::Object:
      if (v.size() == 0) { out += "{}"; break; }
      out += '{';
      for (std::size_t i = 0; i < v.keys().size(); ++i) {
        if (i) out += item_sep;
        nl(level + 1);
        escape_ascii(out, v.keys()[i]);
        out += key_sep;
        dump_value(out, v.values()[i], indent, allow_nan, level + 1);
      }
      nl(level);
      out += '}';
      break;
  }
}

Json jd(double x) { return Json(x); }

Json dvec_json(const std::vector<double>& v) {
  Json a = Json::array();
  for (double x : v) a.push_back(Json(x));
  return a;
}

// sum() of floats over route segments (empty sum is the int 0).
Json segment_length(const Route& route, double& value) {
  std::vector<double> parts;
  for (std::size_t i = 0; i + 1 < route.size(); ++i)
    parts.push_back(py_hypot(route[i + 1].position[0] - route[i].position[0],
                             route[i + 1].position[1] - route[i].position[1]));
  value = py_sum(parts);
  return parts.empty() ? Json(0LL) : Json(value);
}

}  // namespace

std::string json_dumps(const Json& value, int indent, bool allow_nan) {
  std::string out;
  dump_value(out, value, indent, allow_nan, 0);
  return out;
}

std::string path_name(const std::string& path) {
  std::string p = path;
  while (p.size() > 1 && p.back() == '/') p.pop_back();
  auto slash = p.rfind('/');
  std::string name = slash == std::string::npos ? p : p.substr(slash + 1);
  if (name == ".") return "";
  return name;
}

std::string path_suffix(const std::string& path) {
  std::string name = path_name(path);
  auto i = name.rfind('.');
  if (i != std::string::npos && i > 0 && i + 1 < name.size()) return name.substr(i);
  return "";
}

std::string path_stem(const std::string& path) {
  std::string name = path_name(path);
  auto i = name.rfind('.');
  if (i != std::string::npos && i > 0 && i + 1 < name.size()) return name.substr(0, i);
  return name;
}

Json solution_to_dict(const Solution& s, const Problem* problem, const Config* config, const Json* problem_dict) {
  const Evaluation& ev = *s.evaluation;
  std::vector<double> lengths;
  Json lengths_json = Json::array();
  for (const Route& route : s.r()) {
    double value;
    lengths_json.push_back(segment_length(route, value));
    lengths.push_back(value);
  }
  Json min_rssi;
  if (!ev.trajectories.empty()) {
    std::vector<double> distances;
    if (ev.communication) {
      for (const ContactRecord& record : ev.communication->contacts) {
        for (const auto& interval : record.raw) {
          Vec2 a = ev.trajectories[static_cast<std::size_t>(record.agents.first)]->state(interval.first).position;
          Vec2 b = ev.trajectories[static_cast<std::size_t>(record.agents.second)]->state(interval.first).position;
          distances.push_back(py_hypot(a[0] - b[0], a[1] - b[1]));
        }
      }
    }
    if (!distances.empty()) {
      double mx = distances[0];
      for (double d : distances)
        if (d > mx) mx = d;
      min_rssi = Json(rssi(mx));
    }
  }
  Json r = Json::object();
  r.set("objectives", objectives_json(ev));
  r.set("reward", reward_json(ev));
  r.set("feasible", Json(ev.valid && ev.comm_violation <= 1e-13));
  r.set("motion_budget_valid", Json(ev.motion_budget_valid));
  r.set("validation_status", Json(ev.validation_status));
  r.set("reason", Json(ev.reason));
  r.set("peak_staleness", ev.peak_staleness ? Json(*ev.peak_staleness) : Json());
  r.set("comm_violation", jd(ev.comm_violation));
  r.set("route_lengths", std::move(lengths_json));
  {
    double mx = 0.0;
    bool first = true;
    for (double d : lengths) {
      if (first || d > mx) mx = d;
      first = false;
    }
    r.set("maximum_route_length", jd(mx));
  }
  r.set("minimum_pair_rssi", min_rssi);
  r.set("completion_times", dvec_json(ev.completion_times));
  {
    Json vt = Json::array();
    for (const auto& agent : ev.visit_times) {
      Json row = Json::array();
      for (const auto& p : agent) {
        Json pair = Json::array();
        pair.push_back(Json(p.first));
        pair.push_back(Json(p.second));
        row.push_back(std::move(pair));
      }
      vt.push_back(std::move(row));
    }
    r.set("visit_times", std::move(vt));
  }
  {
    Json rt = Json::array();
    for (const auto& tasks : ev.reached_tasks) {
      Json row = Json::array();
      for (const std::string& t : tasks) row.push_back(Json(t));
      rt.push_back(std::move(row));
    }
    r.set("reached_tasks", std::move(rt));
  }
  {
    Json fv = Json::array();
    for (const FirstVisitor& f : ev.first_visitors) fv.push_back(to_json(f));
    r.set("first_visitors", std::move(fv));
  }
  r.set("routes", to_json(s.r()));
  {
    Json tr = Json::array();
    for (const TrajectoryPtr& t : ev.trajectories) tr.push_back(to_json(*t));
    r.set("trajectories", std::move(tr));
  }
  r.set("communication", ev.communication ? to_json(*ev.communication) : Json());
  if (problem != nullptr && config != nullptr) {
    Json local_problem;
    if (problem_dict == nullptr) {
      local_problem = problem->to_json();
      problem_dict = &local_problem;
    }
    Json physical = audit(r, *problem_dict, config->communication_rssi_threshold(), config->recurrence_bound,
                          config->rssi_tx_power, config->rssi_path_loss_exponent, config->rssi_min_distance);
    if (config->recurrence_bound == INF) physical.set("recurrence_bound", Json("inf"));
    r.set("physical_metrics", physical);
    r.set("minimum_pair_rssi", physical.at("minimum_pair_rssi"));
    r.set("minimum_network_rssi", physical.at("minimum_network_rssi"));
    r.set("actual_flown_lengths", physical.at("actual_flown_lengths"));
    r.set("mean_completion_time", jd(py_sum(ev.completion_times) / static_cast<double>(ev.completion_times.size())));
    double mx = ev.completion_times.at(0);
    for (double d : ev.completion_times)
      if (d > mx) mx = d;
    r.set("maximum_completion_time", jd(mx));
  }
  return r;
}

Json tc_slice(const std::vector<Solution>& front, double tc) {
  std::vector<std::size_t> eligible;
  for (std::size_t i = 0; i < front.size(); ++i)
    if (front[i].evaluation->comm_violation <= 1e-13) eligible.push_back(i);
  std::vector<std::size_t> selected;
  for (std::size_t index : eligible) {
    const auto& cand = front[index].evaluation->objectives;
    bool dominated = false;
    for (std::size_t other : eligible) {
      if (other == index) continue;
      const auto& o = front[other].evaluation->objectives;
      bool all_le = o[0] <= cand[0] && o[1] <= cand[1];
      bool different = !(o[0] == cand[0] && o[1] == cand[1]);
      if (all_le && (different || other < index)) {
        dominated = true;
        break;
      }
    }
    if (!dominated) selected.push_back(index);
  }
  const Solution* chosen = nullptr;
  for (std::size_t index : selected) {
    const Solution& s = front[index];
    if (chosen == nullptr) {
      chosen = &s;
      continue;
    }
    double r1 = s.evaluation->reward(), r0 = chosen->evaluation->reward();
    double t1 = -s.evaluation->objectives[1], t0 = -chosen->evaluation->objectives[1];
    bool greater = r1 != r0 ? r1 > r0 : t1 > t0;
    if (greater) chosen = &s;
  }
  Json o = Json::object();
  o.set("tc", Json(tc));
  Json idx = Json::array();
  for (std::size_t i : selected) idx.push_back(Json(static_cast<long long>(i)));
  o.set("front_indices", std::move(idx));
  o.set("front_size", Json(static_cast<long long>(selected.size())));
  o.set("best_reward", chosen ? reward_json(*chosen->evaluation) : Json());
  o.set("mean_time_at_best_reward", chosen ? Json(chosen->evaluation->objectives[1]) : Json());
  return o;
}

Json result_config_dict(const Config& config, const ResultOptions& options) {
  Json config_dict = config.to_json();
  if (config.recurrence_bound == INF) config_dict.set("recurrence_bound", Json("inf"));
  if (options.speed_fractions_default_int) {
    const Json& sf = config_dict.at("speed_fractions");
    Json fixed = Json::array();
    for (std::size_t i = 0; i < sf.size(); ++i)
      fixed.push_back(i + 1 == sf.size() && sf[i].as_double() == 1.0 ? Json(1LL) : sf[i]);
    config_dict.set("speed_fractions", std::move(fixed));
  }
  return config_dict;
}

Json minimal_record(const RunResult& result, const ResultOptions& options) {
  const Problem& problem = result.problem;
  const bool distance = problem.budget_unit == "distance";
  Json problem_json = Json::object();
  problem_json.set("name", Json(problem.name));
  problem_json.set("budget_unit", Json(problem.budget_unit));
  problem_json.set("tasks", Json(static_cast<long long>(problem.tasks.size())));
  problem_json.set("agents", Json(static_cast<long long>(problem.time_budgets.size())));

  Json front = Json::array();
  for (const Solution& s : result.front) {
    const Evaluation& ev = *s.evaluation;
    if (!(ev.valid && ev.comm_violation <= 1e-13)) continue;
    std::vector<double> usage;
    if (distance) {
      for (const Route& route : s.r()) {
        double value;
        segment_length(route, value);
        usage.push_back(value);
      }
    } else {
      usage = ev.completion_times;
    }
    Json routes = Json::array();
    for (std::size_t agent = 0; agent < s.r().size(); ++agent) {
      const Vec2& limit = problem.limits.at(agent).velocity;
      auto fraction = [&](const Vec2& v) {
        double a = std::fabs(v[0]) / limit[0], b = std::fabs(v[1]) / limit[1];
        return py_round(b > a ? b : a, 6);
      };
      Json items = Json::array();
      for (const Visit& v : s.r()[agent]) {
        if (v.kind == Kind::Task) {
          Json item = Json::array();
          item.push_back(Json("T"));
          item.push_back(Json(v.task_id));
          item.push_back(Json(fraction(v.velocity)));
          items.push_back(std::move(item));
        } else if (v.kind == Kind::Free) {
          Json item = Json::array();
          item.push_back(Json("W"));
          item.push_back(Json(v.position[0]));
          item.push_back(Json(v.position[1]));
          item.push_back(Json(fraction(v.velocity)));
          items.push_back(std::move(item));
        }
      }
      routes.push_back(std::move(items));
    }
    double worst = 0.0;
    const std::size_t n = std::min(usage.size(), problem.time_budgets.size());
    for (std::size_t i = 0; i < n; ++i) {
      double q = usage[i] / problem.time_budgets[i];
      if (i == 0 || q > worst) worst = q;
    }
    Json member = Json::object();
    member.set("reward", reward_json(ev));
    member.set("mean_completion_time", jd(py_sum(ev.completion_times) / static_cast<double>(ev.completion_times.size())));
    member.set("max_budget_fraction", jd(py_round(worst, 6)));
    member.set("routes", std::move(routes));
    front.push_back(std::move(member));
  }

  Json out = Json::object();
  out.set("schema", Json("topcc-minimal-record-1"));
  out.set("status", Json(result.status));
  out.set("config", result_config_dict(result.config, options));
  out.set("problem", std::move(problem_json));
  for (const char* key : {"effort", "counters", "checkpoints"}) out.set(key, result.minimal_core.at(key));
  out.set("front", std::move(front));
  return out;
}

Json result_to_dict(const RunResult& result, const ResultOptions& options) {
  const Config& config = result.config;
  Json slice = tc_slice(result.front, config.recurrence_bound);
  bool inf_bound = config.recurrence_bound == INF;
  Json problem_dict = result.problem.to_json();
  Json config_dict = result_config_dict(config, options);
  Json out = Json::object();
  out.set("schema_version", Json(7LL));
  out.set("reward_policy", Json("explicit_task_visits"));
  out.set("objective_policy", Json(config.objective_mode == "reward_only" ? "reward_only_feasible_archive"
                                                                           : "reward_time_feasible_archive"));
  out.set("model", Json("box_double_integrator"));
  out.set("communication_policy", Json("topcc_log_distance_rssi_threshold"));
  out.set("communication_rssi_threshold", Json(config.communication_rssi_threshold()));
  out.set("connector_version", Json(MOTION_VERSION));
  out.set("problem", problem_dict);
  out.set("config", std::move(config_dict));
  out.set("status", Json(result.status));
  out.set("elapsed_seconds", Json(result.elapsed_seconds));
  out.set("statistics", result.statistics);
  {
    Json front = Json::array();
    for (const Solution& s : result.front) front.push_back(solution_to_dict(s, &result.problem, &config, &problem_dict));
    out.set("front", std::move(front));
  }
  out.set("best_feasible_incumbent",
          result.best_feasible ? solution_to_dict(*result.best_feasible, &result.problem, &config, &problem_dict)
                               : Json());
  {
    Json s2 = slice;
    s2.set("tc", inf_bound ? Json("inf") : Json(config.recurrence_bound));
    Json arr = Json::array();
    arr.push_back(std::move(s2));
    out.set("tc_slices", std::move(arr));
  }
  out.set("feasible_front_indices", slice.at("front_indices"));
  {
    Json bank = Json::array();
    for (const Solution& s : result.candidate_bank) bank.push_back(solution_to_dict(s, &result.problem, &config, &problem_dict));
    out.set("candidate_bank", std::move(bank));
    Json dom = Json::array();
    for (const Solution& s : result.dominated_archive) dom.push_back(solution_to_dict(s, &result.problem, &config, &problem_dict));
    out.set("dominated_archive", std::move(dom));
  }
  return out;
}

Json campaign_statistics(const Json& statistics) {
  static const char* const omitted[] = {"accepted_history", "objective_history", "metrics_history",
                                        "selection_history", "initialization_history", "budget_repairs",
                                        "neighborhood_executions", "evaluation_history",
                                        "communication_repair_history"};
  auto is_omitted = [&](const std::string& k) {
    for (const char* o : omitted)
      if (k == o) return true;
    return false;
  };
  Json summary = Json::object();
  for (std::size_t i = 0; i < statistics.keys().size(); ++i)
    if (!is_omitted(statistics.keys()[i])) summary.set(statistics.keys()[i], statistics.values()[i]);
  auto get_list = [&](const char* key) -> const Json* {
    const Json* v = statistics.find(key);
    return v;
  };
  Json metrics = Json::array();
  if (const Json* m = get_list("metrics_history"))
    if (m->size() > 0) metrics.push_back(m->item(m->size() - 1));
  summary.set("metrics_history", std::move(metrics));
  const Json* br = get_list("budget_repairs");
  summary.set("budget_repair_count", Json(static_cast<long long>(br ? br->size() : 0)));
  const Json* cr = get_list("communication_repair_history");
  summary.set("communication_repair_history_count", Json(static_cast<long long>(cr ? cr->size() : 0)));
  std::vector<Json> events;
  double best = -INF;
  std::size_t last_index = 0;
  bool has_last = false;
  std::size_t last_event_index = 0;
  if (const Json* eh = get_list("evaluation_history")) {
    for (std::size_t i = 0; i < eh->size(); ++i) {
      Json row = eh->item(i);
      const Json* reward = row.find("archive_best_reward");
      const Json* within = row.find("within_runtime_limit");
      if (reward == nullptr || reward->is_null() || (within != nullptr && !within->as_bool())) continue;
      last_index = i;
      has_last = true;
      if (reward->as_double() > best) {
        best = reward->as_double();
        last_event_index = i;
        events.push_back(std::move(row));
      }
    }
    if (has_last && last_index != last_event_index) events.push_back(eh->item(last_index));
  }
  Json hist = Json::array();
  for (const Json& row : events) {
    Json o = Json::object();
    for (const char* key : {"elapsed_seconds", "exact_evaluations", "archive_best_reward"}) o.set(key, row.at(key));
    hist.push_back(std::move(o));
  }
  summary.set("evaluation_history", std::move(hist));
  return summary;
}

void save_minimal_record(const Json& record, const std::string& path) {
  namespace fs = std::filesystem;
  fs::path p(path);
  if (p.has_parent_path()) fs::create_directories(p.parent_path());
  std::ofstream out(p, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("Cannot write " + p.string());
  out << json_dumps(record, -1, false) << "\n";
}

void save_result(const RunResult& result, const std::string& path, bool campaign_output, const ResultOptions& options,
                 const Json* minimal_record_extra) {
  namespace fs = std::filesystem;
  fs::path p(path);
  if (p.has_parent_path()) fs::create_directories(p.parent_path());
  auto write = [](const fs::path& target, const std::string& text) {
    std::ofstream out(target, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("Cannot write " + target.string());
    out << text;
  };
  if (campaign_output) {
    Json data = result_to_dict(result, options);
    data.set("artifact_profile", Json("campaign"));
    data.set("statistics", campaign_statistics(result.statistics));
    if (minimal_record_extra) data.set("minimal_record", *minimal_record_extra);
    write(p, json_dumps(data, -1, false) + "\n");
    return;
  }
  std::string log_name = path_stem(path) + "_neighborhoods.json";
  fs::path log_path = p.has_parent_path() ? p.parent_path() / log_name : fs::path(log_name);
  Json executions = Json::array();
  if (const Json* e = result.statistics.find("neighborhood_executions")) executions = *e;
  Json log = Json::object();
  log.set("schema_version", Json(1LL));
  log.set("result_file", Json(path_name(path)));
  log.set("execution_count", Json(static_cast<long long>(executions.size())));
  log.set("executions", executions);
  write(log_path, json_dumps(log, 2, false) + "\n");
  Json data = result_to_dict(result, options);
  data.set("neighborhood_log", Json(log_name));
  if (minimal_record_extra) data.set("minimal_record", *minimal_record_extra);
  write(p, json_dumps(data, 2, false) + "\n");
}

}  // namespace topcc
