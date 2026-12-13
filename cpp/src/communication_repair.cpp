#include "communication_repair.hpp"

#include <algorithm>
#include <cmath>
#include <tuple>
#include <unordered_set>

#include "edit_helpers.hpp"
#include "generation_stop.hpp"
#include "selection.hpp"

namespace topcc {

namespace {

struct VisitPair {
  double time_gap, distance;
  int source, source_index, receiver, receiver_index;
  double cutoff_key;
};

std::vector<VisitPair> ranked_visit_pairs(const Solution& solution, std::size_t limit = 8) {
  const Evaluation& ev = *solution.evaluation;
  int source = 0, receiver = 1;
  if (ev.communication && ev.communication->bottleneck) {
    source = ev.communication->bottleneck->source;
    receiver = ev.communication->bottleneck->receiver;
  }
  const auto& source_times = ev.visit_times.at(source);
  const auto& receiver_times = ev.visit_times.at(receiver);
  const Route& source_route = solution.r().at(source);
  const Route& receiver_route = solution.r().at(receiver);
  std::vector<VisitPair> pairs;
  for (int si = 0; si + 1 < static_cast<int>(source_route.size()); ++si)
    for (int ri = 0; ri + 1 < static_cast<int>(receiver_route.size()); ++ri) {
      double time_gap = std::fabs(source_times.at(si).first - receiver_times.at(ri).first);
      double distance = py_hypot(source_route[si].position[0] - receiver_route[ri].position[0],
                                 source_route[si].position[1] - receiver_route[ri].position[1]);
      pairs.push_back(VisitPair{time_gap, distance, source, si, receiver, ri, 0.0});
    }
  const RepairContext* context = ev.repair_context.get();
  std::optional<double> cutoff = context ? context->first_affected_time : std::nullopt;
  if (cutoff) {
    for (auto& p : pairs)
      p.cutoff_key = std::fabs(source_times[p.source_index].first - *cutoff) +
                     std::fabs(receiver_times[p.receiver_index].first - *cutoff);
    std::stable_sort(pairs.begin(), pairs.end(), [](const VisitPair& a, const VisitPair& b) {
      if (a.cutoff_key != b.cutoff_key) return a.cutoff_key < b.cutoff_key;
      if (a.time_gap != b.time_gap) return a.time_gap < b.time_gap;
      return a.distance < b.distance;
    });
  } else {
    std::stable_sort(pairs.begin(), pairs.end(), [](const VisitPair& a, const VisitPair& b) {
      return std::tie(a.time_gap, a.distance, a.source, a.source_index, a.receiver, a.receiver_index) <
             std::tie(b.time_gap, b.distance, b.source, b.source_index, b.receiver, b.receiver_index);
    });
  }
  if (pairs.size() > limit) pairs.resize(limit);
  return pairs;
}

std::vector<Solution> invitation_set(Runner& runner, const Solution& solution) {
  double radius = 0.9 * runner.config.comm_range;
  const double offsets[3] = {-0.25, 0.0, 0.25};
  std::vector<Solution> values;
  std::unordered_set<std::string> keys;
  for (const auto& pair : ranked_visit_pairs(solution)) {
    int host = pair.source, host_index = pair.source_index, guest = pair.receiver, guest_index = pair.receiver_index;
    const Visit& host_visit = solution.r()[host][host_index];
    const Visit& guest_visit = solution.r()[guest][guest_index];
    double angle = std::atan2(guest_visit.position[1] - host_visit.position[1],
                              guest_visit.position[0] - host_visit.position[0]);
    for (double angle_offset : offsets) {
      Vec2 point{host_visit.position[0] + radius * py_cos(angle + angle_offset),
                 host_visit.position[1] + radius * py_sin(angle + angle_offset)};
      if (!port::in_workspace(point, runner.config.waypoint_workspace)) continue;
      Route guest_route = solution.r()[guest];
      std::size_t at = static_cast<std::size_t>(std::max(1, guest_index));
      Visit v;
      v.id = port::fresh_id(solution, "invite");
      v.kind = Kind::Free;
      v.position = vector2(point[0], point[1]);
      v.velocity = guest_route[at - 1].velocity;
      v.validate();
      guest_route.insert(guest_route.begin() + at, std::move(v));
      Routes routes = solution.r();
      routes[guest] = std::move(guest_route);
      Solution candidate(std::move(routes));
      if (keys.insert(candidate.key).second) values.push_back(std::move(candidate));
    }
  }
  runner.rng.shuffle(values);
  std::size_t cap = static_cast<std::size_t>(std::max(0, runner.config.neighborhood_candidates));
  if (values.size() > cap) values.resize(cap);
  return values;
}

std::vector<Solution> repair_candidates(Runner& runner, const Solution& solution, const std::string& family) {
  if (family == "free_invitation") return invitation_set(runner, solution);
  const auto& names = runner.neighborhood.names;
  if (std::find(names.begin(), names.end(), family) == names.end()) return {};
  std::size_t limit = static_cast<std::size_t>(std::max(1, runner.config.neighborhood_candidates / 4));
  std::vector<Solution> out;
  generate_until(runner.neighborhood, family, solution, "communication_repair", std::nullopt, std::nullopt,
                 [&](Solution candidate) {
                   out.push_back(std::move(candidate));
                   return out.size() < limit;
                 });
  return out;
}

std::vector<Solution> score_family(Runner& runner, const Solution& current, const std::string& family) {
  std::vector<Solution> candidates = repair_candidates(runner, current, family);
  std::string label = family == "free_invitation" ? "communication_repair" : "communication_repair_" + family;
  std::vector<Solution> scored;
  for (const auto& candidate : candidates) {
    if (runner.exhausted()) break;
    std::optional<Solution> evaluated = runner.evaluate(candidate, label, &current);
    if (evaluated) scored.push_back(std::move(*evaluated));
  }
  return scored;
}

}  // namespace

Solution repair_communication(Runner& runner, const Solution& solution) {
  if (solution.evaluation->comm_violation <= runner.config.numerical_tolerance) return solution;
  runner.counts.inc("communication_repair_calls");
  double initial_cv = solution.evaluation->comm_violation;
  Solution current = solution;
  bool reduced = false;
  for (int round_index = 0; round_index < runner.config.communication_repair_rounds; ++round_index) {
    std::optional<Solution> best;
    std::string selected_family;
    std::vector<std::string> families{"assignment", "two_opt"};
    if (!runner.config.structural_decoder && runner.config.optimize_velocities) families.push_back("velocity_change");
    if (runner.config.free_moves_enabled) families.push_back("free_invitation");
    for (const auto& family : families) {
      std::vector<Solution> scored = score_family(runner, current, family);
      if (scored.empty()) continue;
      std::size_t pick = 0;
      for (std::size_t i = 1; i < scored.size(); ++i) {
        const Evaluation& a = *scored[i].evaluation;
        const Evaluation& b = *scored[pick].evaluation;
        bool less;
        double ra = -a.reward(), rb = -b.reward();
        if (a.comm_violation != b.comm_violation) less = a.comm_violation < b.comm_violation;
        else if (ra != rb) less = ra < rb;
        else if (a.objectives[1] != b.objectives[1]) less = a.objectives[1] < b.objectives[1];
        else less = repr_key(scored[i]) < repr_key(scored[pick]);
        if (less) pick = i;
      }
      const Solution& candidate = scored[pick];
      if (candidate.evaluation->comm_violation < current.evaluation->comm_violation) {
        best = candidate;
        selected_family = family;
        break;
      }
    }
    if (!best) break;
    reduced = true;
    current = *best;
    Json row = Json::object();
    row.set("round", static_cast<long long>(round_index + 1));
    row.set("before_cv", round_index == 0 ? Json(initial_cv) : Json());
    row.set("after_cv", current.evaluation->comm_violation);
    row.set("family", selected_family);
    Json ids = Json::array();
    if (current.evaluation->repair_context)
      for (int id : current.evaluation->repair_context->at_risk_contact_ids) ids.push_back(static_cast<long long>(id));
    row.set("at_risk_contact_ids", std::move(ids));
    runner.repair_history.push_back(std::move(row));
    if (current.evaluation->comm_violation <= runner.config.numerical_tolerance) {
      runner.counts.inc("communication_repair_zeroed");
      break;
    }
  }
  if (reduced) runner.counts.inc("communication_repair_reduced");
  return current;
}

}  // namespace topcc
