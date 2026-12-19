#include "entity_json.hpp"

namespace top_icc {

namespace {

Json vec(const Vec2& v) {
  Json a = Json::array();
  a.push_back(Json(v[0]));
  a.push_back(Json(v[1]));
  return a;
}
Json ipair(const std::pair<int, int>& p) {
  Json a = Json::array();
  a.push_back(Json(p.first));
  a.push_back(Json(p.second));
  return a;
}
Json dpair(const std::pair<double, double>& p) {
  Json a = Json::array();
  a.push_back(Json(p.first));
  a.push_back(Json(p.second));
  return a;
}
Json dvec(const std::vector<double>& v) {
  Json a = Json::array();
  for (double x : v) a.push_back(Json(x));
  return a;
}
Json ivec(const std::vector<int>& v) {
  Json a = Json::array();
  for (int x : v) a.push_back(Json(x));
  return a;
}
Json dmat(const std::vector<std::vector<double>>& m) {
  Json a = Json::array();
  for (const auto& r : m) a.push_back(dvec(r));
  return a;
}
Json dpairs(const std::vector<std::pair<double, double>>& v) {
  Json a = Json::array();
  for (const auto& p : v) a.push_back(dpair(p));
  return a;
}
Json ipairs(const std::vector<std::pair<int, int>>& v) {
  Json a = Json::array();
  for (const auto& p : v) a.push_back(ipair(p));
  return a;
}
template <class T>
Json list(const std::vector<T>& v) {
  Json a = Json::array();
  for (const auto& x : v) a.push_back(to_json(x));
  return a;
}
template <class T>
Json list_ptr(const std::vector<std::shared_ptr<const T>>& v) {
  Json a = Json::array();
  for (const auto& x : v) a.push_back(to_json(*x));
  return a;
}

Vec2 get_vec(const Json& j) { return Vec2{j[0].as_double(), j[1].as_double()}; }
std::pair<int, int> get_ipair(const Json& j) { return {static_cast<int>(j[0].as_int()), static_cast<int>(j[1].as_int())}; }
std::pair<double, double> get_dpair(const Json& j) { return {j[0].as_double(), j[1].as_double()}; }
std::vector<double> get_dvec(const Json& j) {
  std::vector<double> v;
  for (const auto& x : j.items()) v.push_back(x.as_double());
  return v;
}
std::vector<int> get_ivec(const Json& j) {
  std::vector<int> v;
  for (const auto& x : j.items()) v.push_back(static_cast<int>(x.as_int()));
  return v;
}
std::vector<std::vector<double>> get_dmat(const Json& j) {
  std::vector<std::vector<double>> m;
  for (const auto& r : j.items()) m.push_back(get_dvec(r));
  return m;
}
std::vector<std::pair<double, double>> get_dpairs(const Json& j) {
  std::vector<std::pair<double, double>> v;
  for (const auto& x : j.items()) v.push_back(get_dpair(x));
  return v;
}
std::vector<std::pair<int, int>> get_ipairs(const Json& j) {
  std::vector<std::pair<int, int>> v;
  for (const auto& x : j.items()) v.push_back(get_ipair(x));
  return v;
}
int geti(const Json& j, const char* k) { return static_cast<int>(j.at(k).as_int()); }
double getd(const Json& j, const char* k) { return j.at(k).as_double(); }

std::shared_ptr<const PairContactIndex> index_from_json(const Json& j) {
  if (j.is_null()) return nullptr;
  auto p = std::make_shared<PairContactIndex>();
  for (const auto& it : j.at("intervals").items()) {
    ContactInterval c;
    c.id = geti(it, "id");
    c.agents = get_ipair(it.at("agents"));
    c.start = getd(it, "start");
    c.end = getd(it, "end");
    p->intervals.push_back(c);
  }
  for (const auto& r : j.at("by_pair").items()) p->by_pair.push_back(get_ivec(r));
  for (const auto& r : j.at("by_agent").items()) p->by_agent.push_back(get_ivec(r));
  return p;
}

RouteEdit edit_from_json(const Json& j) {
  RouteEdit e;
  e.agent = geti(j, "agent");
  e.first_changed_visit = geti(j, "first_changed_visit");
  e.last_changed_visit = geti(j, "last_changed_visit");
  e.first_changed_connector = geti(j, "first_changed_connector");
  e.old_suffix_start = geti(j, "old_suffix_start");
  e.new_suffix_start = geti(j, "new_suffix_start");
  return e;
}

}  // namespace

Json to_json(const MotionPiece& v) {
  Json o = Json::object();
  o.set("position", vec(v.position));
  o.set("velocity", vec(v.velocity));
  o.set("acceleration", vec(v.acceleration));
  o.set("duration", Json(v.duration));
  o.set("start_time", Json(v.start_time));
  return o;
}
Json to_json(const State& v) {
  Json o = Json::object();
  o.set("position", vec(v.position));
  o.set("velocity", vec(v.velocity));
  return o;
}
Json to_json(const AgentTrajectory& v) {
  Json o = Json::object();
  o.set("pieces", list(v.pieces));
  o.set("completion_time", Json(v.completion_time));
  o.set("start", to_json(v.start));
  o.set("end", to_json(v.end));
  return o;
}
Json to_json(const Visit& v) {
  Json o = Json::object();
  o.set("id", Json(v.id));
  o.set("kind", Json(kind_name(v.kind)));
  o.set("position", vec(v.position));
  o.set("velocity", vec(v.velocity));
  o.set("task_id", v.has_task_id ? Json(v.task_id) : Json());
  return o;
}
Json to_json(const Route& v) { return list(v); }
Json to_json(const Routes& v) { return list(v); }
Json to_json(const RouteEdit& v) {
  Json o = Json::object();
  o.set("agent", Json(v.agent));
  o.set("first_changed_visit", Json(v.first_changed_visit));
  o.set("last_changed_visit", Json(v.last_changed_visit));
  o.set("first_changed_connector", Json(v.first_changed_connector));
  o.set("old_suffix_start", Json(v.old_suffix_start));
  o.set("new_suffix_start", Json(v.new_suffix_start));
  return o;
}
Json to_json(const CandidateImpact& v) {
  Json o = Json::object();
  o.set("edits", list(v.edits));
  return o;
}
Json to_json(const RouteTimeline& v) {
  Json o = Json::object();
  o.set("connector_durations", dvec(v.connector_durations));
  o.set("connector_piece_ranges", ipairs(v.connector_piece_ranges));
  o.set("visit_times", dpairs(v.visit_times));
  o.set("completion_time", Json(v.completion_time));
  return o;
}
Json to_json(const TimingImpact& v) {
  Json o = Json::object();
  o.set("agent", Json(v.agent));
  o.set("first_changed_connector", Json(v.first_changed_connector));
  o.set("first_changed_time", Json(v.first_changed_time));
  o.set("old_completion_time", Json(v.old_completion_time));
  o.set("new_completion_time", Json(v.new_completion_time));
  o.set("visit_deltas", dvec(v.visit_deltas));
  return o;
}
Json to_json(const VisitSlack& v) {
  Json o = Json::object();
  o.set("agent", Json(v.agent));
  o.set("budget_slack", Json(v.budget_slack));
  o.set("by_visit", dvec(v.by_visit));
  return o;
}
Json to_json(const ContactInterval& v) {
  Json o = Json::object();
  o.set("id", Json(v.id));
  o.set("agents", ipair(v.agents));
  o.set("start", Json(v.start));
  o.set("end", Json(v.end));
  return o;
}
Json to_json(const ContactRecord& v) {
  Json o = Json::object();
  o.set("agents", ipair(v.agents));
  o.set("raw", dpairs(v.raw));
  o.set("effective", dpairs(v.effective));
  return o;
}
Json to_json(const PairContactIndex& v) {
  Json o = Json::object();
  o.set("intervals", list(v.intervals));
  Json bp = Json::array();
  for (const auto& r : v.by_pair) bp.push_back(ivec(r));
  o.set("by_pair", std::move(bp));
  Json ba = Json::array();
  for (const auto& r : v.by_agent) ba.push_back(ivec(r));
  o.set("by_agent", std::move(ba));
  return o;
}
Json to_json(const ContactWitness& v) {
  Json o = Json::object();
  o.set("contact_id", Json(v.contact_id));
  o.set("time", Json(v.time));
  o.set("distance_margin", Json(v.distance_margin));
  return o;
}
Json to_json(const ContactSlack& v) {
  Json o = Json::object();
  o.set("contact_id", Json(v.contact_id));
  o.set("allowed_early_shift", Json(v.allowed_early_shift));
  o.set("allowed_late_shift", Json(v.allowed_late_shift));
  return o;
}
Json to_json(const ClockCheckpoint& v) {
  Json o = Json::object();
  o.set("time", Json(v.time));
  o.set("clock", dmat(v.clock));
  o.set("active_edges", ipairs(v.active_edges));
  return o;
}
Json to_json(const Bottleneck& v) {
  Json a = Json::array();
  a.push_back(Json(v.source));
  a.push_back(Json(v.receiver));
  a.push_back(Json(v.time));
  a.push_back(Json(v.phase));
  return a;
}
Json to_json(const IndirectUpdate& v) {
  Json a = Json::array();
  a.push_back(Json(v.time));
  a.push_back(Json(v.phase));
  a.push_back(Json(v.kind));
  a.push_back(Json(v.source));
  a.push_back(Json(v.receiver));
  a.push_back(v.hops ? Json(*v.hops) : Json());
  return a;
}
Json to_json(const CommunicationResult& v) {
  Json o = Json::object();
  o.set("peak_staleness", Json(v.peak_staleness));
  o.set("contacts", list(v.contacts));
  Json h = Json::array();
  for (const auto& t : v.history) {
    Json r = Json::array();
    r.push_back(Json(std::get<0>(t)));
    r.push_back(Json(std::get<1>(t)));
    r.push_back(Json(std::get<2>(t)));
    h.push_back(std::move(r));
  }
  o.set("history", std::move(h));
  o.set("final_clock", dmat(v.final_clock));
  o.set("bottleneck", v.bottleneck ? to_json(*v.bottleneck) : Json());
  o.set("numerical_status", Json(v.numerical_status));
  o.set("pair_peaks", dmat(v.pair_peaks));
  o.set("integrated_excess", Json(v.integrated_excess));
  o.set("index", v.index ? to_json(*v.index) : Json());
  o.set("checkpoints", list(v.checkpoints));
  o.set("relay_policy", Json(v.relay_policy));
  o.set("indirect_clock_updates", list(v.indirect_clock_updates));
  return o;
}
Json to_json(const RepairWitness& v) {
  Json o = Json::object();
  o.set("contact_id", Json(v.contact_id));
  o.set("agents", ipair(v.agents));
  o.set("start", Json(v.start));
  o.set("end", Json(v.end));
  return o;
}
Json to_json(const RepairContext& v) {
  Json o = Json::object();
  o.set("impact", v.impact ? to_json(*v.impact) : Json());
  o.set("first_affected_time", v.first_affected_time ? Json(*v.first_affected_time) : Json());
  o.set("at_risk_contact_ids", ivec(v.at_risk_contact_ids));
  o.set("witnesses", list(v.witnesses));
  o.set("remaining_budget_slack", dvec(v.remaining_budget_slack));
  return o;
}
Json to_json(const FirstVisitor& v) {
  Json a = Json::array();
  a.push_back(Json(v.task));
  a.push_back(Json(v.agent));
  a.push_back(Json(v.time));
  return a;
}
Json to_json(const Evaluation& v) {
  Json o = Json::object();
  o.set("valid", Json(v.valid));
  o.set("objectives", dvec(v.objectives));
  o.set("completion_times", dvec(v.completion_times));
  Json rt = Json::array();
  for (const auto& s : v.reached_tasks) {
    Json a = Json::array();
    for (const auto& t : s) a.push_back(Json(t));  // std::set<string>: byte order == sorted()
    rt.push_back(std::move(a));
  }
  o.set("reached_tasks", std::move(rt));
  o.set("trajectories", list_ptr(v.trajectories));
  o.set("reason", Json(v.reason));
  o.set("peak_staleness", v.peak_staleness ? Json(*v.peak_staleness) : Json());
  o.set("first_visitors", list(v.first_visitors));
  o.set("motion_budget_valid", Json(v.motion_budget_valid));
  o.set("comm_violation", Json(v.comm_violation));
  o.set("communication", v.communication ? to_json(*v.communication) : Json());
  Json vt = Json::array();
  for (const auto& r : v.visit_times) vt.push_back(dpairs(r));
  o.set("visit_times", std::move(vt));
  o.set("validation_status", Json(v.validation_status));
  o.set("timelines", list_ptr(v.timelines));
  o.set("timing_impacts", list(v.timing_impacts));
  o.set("visit_slacks", list(v.visit_slacks));
  o.set("contact_index", v.contact_index ? to_json(*v.contact_index) : Json());
  o.set("contact_witnesses", list(v.contact_witnesses));
  o.set("contact_slacks", list(v.contact_slacks));
  o.set("repair_context", v.repair_context ? to_json(*v.repair_context) : Json());
  return o;
}

MotionPiece motion_piece_from_json(const Json& j) {
  MotionPiece p;
  p.position = get_vec(j.at("position"));
  p.velocity = get_vec(j.at("velocity"));
  p.acceleration = get_vec(j.at("acceleration"));
  p.duration = getd(j, "duration");
  p.start_time = getd(j, "start_time");
  return p;
}
State state_from_json(const Json& j) {
  return State{get_vec(j.at("position")), get_vec(j.at("velocity"))};
}
TrajectoryPtr trajectory_from_json(const Json& j) {
  auto t = std::make_shared<AgentTrajectory>();
  for (const auto& p : j.at("pieces").items()) t->pieces.push_back(motion_piece_from_json(p));
  t->completion_time = getd(j, "completion_time");
  t->start = state_from_json(j.at("start"));
  t->end = state_from_json(j.at("end"));
  return t;
}
Visit visit_from_json(const Json& j) {
  Visit v;
  v.id = j.at("id").as_string();
  v.kind = kind_from(j.at("kind").as_string());
  v.position = get_vec(j.at("position"));
  v.velocity = get_vec(j.at("velocity"));
  const Json& t = j.at("task_id");
  v.has_task_id = !t.is_null();
  if (v.has_task_id) v.task_id = t.as_string();
  return v;
}
Route route_from_json(const Json& j) {
  Route r;
  for (const auto& v : j.items()) r.push_back(visit_from_json(v));
  return r;
}
Routes routes_from_json(const Json& j) {
  Routes r;
  for (const auto& x : j.items()) r.push_back(route_from_json(x));
  return r;
}
std::shared_ptr<const CandidateImpact> candidate_impact_from_json(const Json& j) {
  if (j.is_null()) return nullptr;
  auto c = std::make_shared<CandidateImpact>();
  for (const auto& e : j.at("edits").items()) c->edits.push_back(edit_from_json(e));
  return c;
}
std::shared_ptr<const CommunicationResult> communication_from_json(const Json& j) {
  if (j.is_null()) return nullptr;
  auto c = std::make_shared<CommunicationResult>();
  c->peak_staleness = getd(j, "peak_staleness");
  for (const auto& r : j.at("contacts").items()) {
    ContactRecord rec;
    rec.agents = get_ipair(r.at("agents"));
    rec.raw = get_dpairs(r.at("raw"));
    rec.effective = get_dpairs(r.at("effective"));
    c->contacts.push_back(std::move(rec));
  }
  for (const auto& h : j.at("history").items())
    c->history.emplace_back(h[0].as_double(), h[1].as_double(), h[2].as_double());
  c->final_clock = get_dmat(j.at("final_clock"));
  const Json& b = j.at("bottleneck");
  if (!b.is_null()) {
    Bottleneck x;
    x.source = static_cast<int>(b[0].as_int());
    x.receiver = static_cast<int>(b[1].as_int());
    x.time = b[2].as_double();
    x.phase = b[3].as_string();
    c->bottleneck = x;
  }
  c->numerical_status = j.at("numerical_status").as_string();
  c->pair_peaks = get_dmat(j.at("pair_peaks"));
  c->integrated_excess = getd(j, "integrated_excess");
  c->index = index_from_json(j.at("index"));
  for (const auto& k : j.at("checkpoints").items()) {
    ClockCheckpoint cp;
    cp.time = getd(k, "time");
    cp.clock = get_dmat(k.at("clock"));
    cp.active_edges = get_ipairs(k.at("active_edges"));
    c->checkpoints.push_back(std::move(cp));
  }
  c->relay_policy = j.at("relay_policy").as_string();
  for (const auto& u : j.at("indirect_clock_updates").items()) {
    IndirectUpdate x;
    x.time = u[0].as_double();
    x.phase = u[1].as_string();
    x.kind = u[2].as_string();
    x.source = static_cast<int>(u[3].as_int());
    x.receiver = static_cast<int>(u[4].as_int());
    if (!u[5].is_null()) x.hops = static_cast<int>(u[5].as_int());
    c->indirect_clock_updates.push_back(x);
  }
  return c;
}

EvaluationPtr evaluation_from_json(const Json& j) {
  auto e = std::make_shared<Evaluation>();
  e->valid = j.at("valid").as_bool();
  e->objectives = get_dvec(j.at("objectives"));
  e->completion_times = get_dvec(j.at("completion_times"));
  for (const auto& s : j.at("reached_tasks").items()) {
    std::set<std::string> t;
    for (const auto& x : s.items()) t.insert(x.as_string());
    e->reached_tasks.push_back(std::move(t));
  }
  for (const auto& t : j.at("trajectories").items()) e->trajectories.push_back(trajectory_from_json(t));
  e->reason = j.at("reason").as_string();
  const Json& ps = j.at("peak_staleness");
  if (!ps.is_null()) e->peak_staleness = ps.as_double();
  for (const auto& f : j.at("first_visitors").items())
    e->first_visitors.push_back(FirstVisitor{f[0].as_string(), static_cast<int>(f[1].as_int()), f[2].as_double()});
  e->motion_budget_valid = j.at("motion_budget_valid").as_bool();
  e->comm_violation = getd(j, "comm_violation");
  e->communication = communication_from_json(j.at("communication"));
  for (const auto& r : j.at("visit_times").items()) e->visit_times.push_back(get_dpairs(r));
  e->validation_status = j.at("validation_status").as_string();
  for (const auto& t : j.at("timelines").items()) {
    auto tl = std::make_shared<RouteTimeline>();
    tl->connector_durations = get_dvec(t.at("connector_durations"));
    tl->connector_piece_ranges = get_ipairs(t.at("connector_piece_ranges"));
    tl->visit_times = get_dpairs(t.at("visit_times"));
    tl->completion_time = getd(t, "completion_time");
    e->timelines.push_back(std::move(tl));
  }
  for (const auto& t : j.at("timing_impacts").items()) {
    TimingImpact x;
    x.agent = geti(t, "agent");
    x.first_changed_connector = geti(t, "first_changed_connector");
    x.first_changed_time = getd(t, "first_changed_time");
    x.old_completion_time = getd(t, "old_completion_time");
    x.new_completion_time = getd(t, "new_completion_time");
    x.visit_deltas = get_dvec(t.at("visit_deltas"));
    e->timing_impacts.push_back(std::move(x));
  }
  for (const auto& t : j.at("visit_slacks").items())
    e->visit_slacks.push_back(VisitSlack{geti(t, "agent"), getd(t, "budget_slack"), get_dvec(t.at("by_visit"))});
  e->contact_index = index_from_json(j.at("contact_index"));
  for (const auto& t : j.at("contact_witnesses").items())
    e->contact_witnesses.push_back(ContactWitness{geti(t, "contact_id"), getd(t, "time"), getd(t, "distance_margin")});
  for (const auto& t : j.at("contact_slacks").items())
    e->contact_slacks.push_back(
        ContactSlack{geti(t, "contact_id"), getd(t, "allowed_early_shift"), getd(t, "allowed_late_shift")});
  const Json& rc = j.at("repair_context");
  if (!rc.is_null()) {
    auto r = std::make_shared<RepairContext>();
    r->impact = candidate_impact_from_json(rc.at("impact"));
    const Json& fa = rc.at("first_affected_time");
    if (!fa.is_null()) r->first_affected_time = fa.as_double();
    r->at_risk_contact_ids = get_ivec(rc.at("at_risk_contact_ids"));
    for (const auto& w : rc.at("witnesses").items())
      r->witnesses.push_back(
          RepairWitness{geti(w, "contact_id"), get_ipair(w.at("agents")), getd(w, "start"), getd(w, "end")});
    r->remaining_budget_slack = get_dvec(rc.at("remaining_budget_slack"));
    e->repair_context = std::move(r);
  }
  return e;
}

}  // namespace top_icc
