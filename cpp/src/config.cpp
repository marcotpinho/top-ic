#include "config.hpp"

#include <algorithm>
#include <cmath>
#include <set>

#include "rssi.hpp"

namespace topcc {

namespace {
// Conditions Python checks at validation time that the typed C++ struct cannot represent.
thread_local bool g_workspace_bad_length = false;
thread_local bool g_segment_not_int = false;

bool finite(double x) { return std::isfinite(x); }
}  // namespace

double Config::communication_rssi_threshold() const {
  return rssi_threshold.has_value()
             ? *rssi_threshold
             : rssi(comm_range, rssi_tx_power, rssi_path_loss_exponent, rssi_min_distance);
}

double Config::contact_rssi_threshold() const { return rssi(comm_range); }

void Config::finalize() {
  if (shake_duplicate_retries < 0 || shake_duplicate_retries > 2)
    throw ValueError("Duplicate shake retries must be between zero and two");
  if (max_neighbors_per_iteration.has_value() && *max_neighbors_per_iteration < 1)
    throw ValueError("The per-iteration neighbor limit must be positive");
  if (reconstruction_policy != "legacy" && reconstruction_policy != "expanded")
    throw ValueError("Unknown reconstruction policy");
  if (max_cpu_seconds.has_value() && (!finite(*max_cpu_seconds) || *max_cpu_seconds <= 0))
    throw ValueError("CPU time limit must be positive and finite");
  if (route_only) {
    free_moves_enabled = false;
    optimize_velocities = false;
    structural_decoder = true;
  }
  if (objective_mode != "reward_time" && objective_mode != "reward_length" && objective_mode != "reward_only")
    throw ValueError("Unsupported objective mode");
  if (contact_kernel != "python" && contact_kernel != "numba")
    throw ValueError("Contact kernel must be python or numba");
  if (relay_policy != "direct" && relay_policy != "simultaneous" && relay_policy != "full")
    throw ValueError("Relay policy must be direct, simultaneous, or full");
  if (!finite(max_seconds) || !(0 < max_seconds && max_seconds <= 3600))
    throw ValueError("Runtime limit must be in (0,3600] seconds");
  long long smallest = std::min<long long>(
      {max_evaluations, evaluation_cache_size, route_cache_size, max_iterations, neighborhood_max_passes,
       kinematic_refinement_interval, archive_size, dominated_archive_size, headings, neighborhood_candidates,
       recreate_sample_slots});
  if (smallest <= 0) throw ValueError("Search counts must be positive");
  if (pool_max_age < 0 || communication_repair_rounds < 0)
    throw ValueError("Pool age and repair rounds must be nonnegative");
  if (!finite(elite_selection_probability) || !finite(pool_selection_probability) ||
      elite_selection_probability < 0 || pool_selection_probability < 0 ||
      elite_selection_probability + pool_selection_probability > 1)
    throw ValueError("Elite and pool probabilities must be nonnegative and sum to at most 1");
  if (elite_cooldown_after < 1 || elite_cooldown_iterations < 0)
    throw ValueError("Elite cooldown parameters must be nonnegative");
  if (!finite(neighborhood_hv_tau) || neighborhood_hv_tau < 0)
    throw ValueError("Neighborhood hypervolume threshold must be nonnegative");
  if (!finite(initialization_budget_fraction) || !(0 < initialization_budget_fraction && initialization_budget_fraction < 1))
    throw ValueError("Initialization budget fraction must be in (0,1)");
  if (!finite(recreate_noise_scale) || recreate_noise_scale < 0)
    throw ValueError("Recreate noise scale must be finite and nonnegative");
  if (free_segment_radius.has_value() && (!finite(*free_segment_radius) || *free_segment_radius <= 0))
    throw ValueError("Free segment radius must be positive and finite");
  if (shake_candidate_prefix <= 0) throw ValueError("Neighborhood limits must be positive");
  for (double fraction : relay_radius_fractions)
    if (!finite(fraction) || fraction <= 0) throw ValueError("Relay radius fractions must be positive and finite");
  for (double value : {geometry_tolerance, contact_tolerance, numerical_tolerance, budget_tolerance})
    if (value <= 0 || !finite(value)) throw ValueError("Tolerances must be positive and finite");
  if (!(finite(eps_reward) && eps_reward > 0) || !(finite(eps_time) && eps_time > 0))
    throw ValueError("Epsilon widths must be positive and finite");
  if (!finite(comm_range) || comm_range <= 0 || recurrence_bound < 0 || recurrence_bound != recurrence_bound)
    throw ValueError("Communication range must be positive and window nonnegative");
  if (rssi_threshold.has_value() && !finite(*rssi_threshold)) throw ValueError("RSSI threshold must be finite");
  for (double value : {rssi_path_loss_exponent, rssi_min_distance})
    if (!finite(value) || value <= 0) throw ValueError("RSSI parameters must be positive and finite");
  if (!finite(rssi_tx_power)) throw ValueError("RSSI transmit power must be finite");
  if (rssi_threshold.has_value()) {
    double maximum = rssi(0, rssi_tx_power, rssi_path_loss_exponent, rssi_min_distance);
    if (*rssi_threshold > maximum) throw ValueError("RSSI threshold exceeds the model's maximum received signal");
    comm_range = distance_at_rssi(*rssi_threshold, rssi_tx_power, rssi_path_loss_exponent, rssi_min_distance);
  }
  for (double s : waypoint_steps)
    if (!(finite(s) && s > 0)) throw ValueError("Neighborhood step sizes must be positive");
  if (g_workspace_bad_length ||
      (waypoint_workspace.has_value() &&
       (!std::all_of(waypoint_workspace->begin(), waypoint_workspace->end(), [](double x) { return finite(x); }) ||
        !((*waypoint_workspace)[0] < (*waypoint_workspace)[1] && (*waypoint_workspace)[2] < (*waypoint_workspace)[3]))))
    throw ValueError("Workspace must be xmin,xmax,ymin,ymax");
  bool speed_bad = speed_fractions.empty();
  for (double f : speed_fractions)
    if (!finite(f) || !(0.1 <= f && f <= 1)) speed_bad = true;
  if (speed_bad) throw ValueError("Speed fractions must be in [0.1,1]");
  bool seg_bad = velocity_segment_lengths.empty() || g_segment_not_int;
  for (int length : velocity_segment_lengths)
    if (length < 2) seg_bad = true;
  if (!seg_bad) {
    std::set<int> distinct(velocity_segment_lengths.begin(), velocity_segment_lengths.end());
    if (distinct.size() != velocity_segment_lengths.size()) seg_bad = true;
  }
  if (seg_bad) throw ValueError("Velocity segment lengths must be distinct integers >= 2");
}

namespace {

long long jint(const Json& v) {
  if (v.type() == Json::Type::Bool) return v.as_bool() ? 1 : 0;
  return v.as_int();
}
double jdouble(const Json& v) {
  if (v.type() == Json::Type::Bool) return v.as_bool() ? 1.0 : 0.0;
  return v.as_double();
}
bool jbool(const Json& v) {
  if (v.type() == Json::Type::Bool) return v.as_bool();
  return v.as_double() != 0.0;
}

Json dvec(const std::vector<double>& v) {
  Json a = Json::array();
  for (double x : v) a.push_back(Json(x));
  return a;
}

}  // namespace

Config Config::from_json(const Json& d) {
  Config c;
  g_workspace_bad_length = false;
  g_segment_not_int = false;
  auto num = [&](const char* key, auto& field) {
    if (const Json* v = d.find(key)) {
      using T = std::decay_t<decltype(field)>;
      if constexpr (std::is_same_v<T, bool>) field = jbool(*v);
      else if constexpr (std::is_same_v<T, double>) field = jdouble(*v);
      else field = static_cast<T>(jint(*v));
    }
  };
  auto str = [&](const char* key, std::string& field) {
    if (const Json* v = d.find(key)) field = v->as_string();
  };
  auto optd = [&](const char* key, std::optional<double>& field) {
    if (const Json* v = d.find(key)) field = v->is_null() ? std::nullopt : std::optional<double>(jdouble(*v));
  };
  auto dvecf = [&](const char* key, std::vector<double>& field) {
    if (const Json* v = d.find(key)) {
      field.clear();
      for (const Json& x : v->items()) field.push_back(jdouble(x));
    }
  };
  num("seed", c.seed);
  num("evaluation_cache_size", c.evaluation_cache_size);
  num("route_cache_size", c.route_cache_size);
  num("incremental_evaluation", c.incremental_evaluation);
  num("verify_incremental", c.verify_incremental);
  num("max_seconds", c.max_seconds);
  num("max_evaluations", c.max_evaluations);
  num("max_iterations", c.max_iterations);
  num("initialization_budget_fraction", c.initialization_budget_fraction);
  num("neighborhood_hv_tau", c.neighborhood_hv_tau);
  num("neighborhood_max_passes", c.neighborhood_max_passes);
  num("kinematic_refinement_interval", c.kinematic_refinement_interval);
  num("archive_size", c.archive_size);
  num("headings", c.headings);
  num("eps_reward", c.eps_reward);
  num("eps_time", c.eps_time);
  dvecf("speed_fractions", c.speed_fractions);
  if (const Json* v = d.find("velocity_segment_lengths")) {
    c.velocity_segment_lengths.clear();
    for (const Json& x : v->items()) {
      if (x.type() == Json::Type::Double) g_segment_not_int = true;
      c.velocity_segment_lengths.push_back(static_cast<int>(jint(x)));
    }
  }
  if (const Json* v = d.find("disabled")) {
    c.disabled.clear();
    for (const Json& x : v->items()) c.disabled.push_back(x.as_string());
  }
  num("comm_range", c.comm_range);
  optd("rssi_threshold", c.rssi_threshold);
  num("rssi_tx_power", c.rssi_tx_power);
  num("rssi_path_loss_exponent", c.rssi_path_loss_exponent);
  num("rssi_min_distance", c.rssi_min_distance);
  num("recurrence_bound", c.recurrence_bound);
  str("relay_policy", c.relay_policy);
  num("free_moves_enabled", c.free_moves_enabled);
  num("optimize_velocities", c.optimize_velocities);
  num("dominated_archive_size", c.dominated_archive_size);
  num("pool_max_age", c.pool_max_age);
  num("communication_repair_rounds", c.communication_repair_rounds);
  num("communication_repair_enabled", c.communication_repair_enabled);
  num("pool_enabled", c.pool_enabled);
  num("elite_selection_probability", c.elite_selection_probability);
  num("pool_selection_probability", c.pool_selection_probability);
  num("elite_cooldown_after", c.elite_cooldown_after);
  num("elite_cooldown_iterations", c.elite_cooldown_iterations);
  if (const Json* v = d.find("waypoint_workspace")) {
    if (v->is_null()) {
      c.waypoint_workspace = std::nullopt;
    } else {
      std::array<double, 4> w{0, 0, 0, 0};
      if (v->size() != 4) g_workspace_bad_length = true;
      for (std::size_t i = 0; i < 4 && i < v->size(); ++i) w[i] = jdouble((*v)[i]);
      c.waypoint_workspace = w;
    }
  }
  dvecf("waypoint_steps", c.waypoint_steps);
  num("neighborhood_candidates", c.neighborhood_candidates);
  optd("free_segment_radius", c.free_segment_radius);
  num("recreate_sample_slots", c.recreate_sample_slots);
  num("recreate_noise_scale", c.recreate_noise_scale);
  num("shake_candidate_prefix", c.shake_candidate_prefix);
  dvecf("relay_radius_fractions", c.relay_radius_fractions);
  num("geometry_tolerance", c.geometry_tolerance);
  num("contact_tolerance", c.contact_tolerance);
  num("numerical_tolerance", c.numerical_tolerance);
  num("budget_tolerance", c.budget_tolerance);
  num("ruin_recreate_enabled", c.ruin_recreate_enabled);
  num("structural_decoder", c.structural_decoder);
  str("objective_mode", c.objective_mode);
  num("route_only", c.route_only);
  str("contact_kernel", c.contact_kernel);
  str("reconstruction_policy", c.reconstruction_policy);
  num("elite_reward_stagnation", c.elite_reward_stagnation);
  optd("max_cpu_seconds", c.max_cpu_seconds);
  num("shake_duplicate_retries", c.shake_duplicate_retries);
  if (const Json* v = d.find("max_neighbors_per_iteration"))
    c.max_neighbors_per_iteration = v->is_null() ? std::nullopt : std::optional<int>(static_cast<int>(jint(*v)));
  try {
    c.finalize();
  } catch (...) {
    g_workspace_bad_length = g_segment_not_int = false;
    throw;
  }
  g_workspace_bad_length = g_segment_not_int = false;
  return c;
}

Json Config::to_json() const {
  Json o = Json::object();
  auto I = [&](const char* k, long long v) { o.set(k, Json(v)); };
  auto D = [&](const char* k, double v) { o.set(k, Json(v)); };
  auto B = [&](const char* k, bool v) { o.set(k, Json(v)); };
  auto S = [&](const char* k, const std::string& v) { o.set(k, Json(v)); };
  auto OD = [&](const char* k, const std::optional<double>& v) { o.set(k, v ? Json(*v) : Json()); };
  I("seed", seed);
  I("evaluation_cache_size", evaluation_cache_size);
  I("route_cache_size", route_cache_size);
  B("incremental_evaluation", incremental_evaluation);
  B("verify_incremental", verify_incremental);
  D("max_seconds", max_seconds);
  I("max_evaluations", max_evaluations);
  I("max_iterations", max_iterations);
  D("initialization_budget_fraction", initialization_budget_fraction);
  D("neighborhood_hv_tau", neighborhood_hv_tau);
  I("neighborhood_max_passes", neighborhood_max_passes);
  I("kinematic_refinement_interval", kinematic_refinement_interval);
  I("archive_size", archive_size);
  I("headings", headings);
  D("eps_reward", eps_reward);
  D("eps_time", eps_time);
  o.set("speed_fractions", dvec(speed_fractions));
  {
    Json a = Json::array();
    for (int x : velocity_segment_lengths) a.push_back(Json(static_cast<long long>(x)));
    o.set("velocity_segment_lengths", a);
  }
  {
    Json a = Json::array();
    for (const auto& x : disabled) a.push_back(Json(x));
    o.set("disabled", a);
  }
  D("comm_range", comm_range);
  OD("rssi_threshold", rssi_threshold);
  D("rssi_tx_power", rssi_tx_power);
  D("rssi_path_loss_exponent", rssi_path_loss_exponent);
  D("rssi_min_distance", rssi_min_distance);
  D("recurrence_bound", recurrence_bound);
  S("relay_policy", relay_policy);
  B("free_moves_enabled", free_moves_enabled);
  B("optimize_velocities", optimize_velocities);
  I("dominated_archive_size", dominated_archive_size);
  I("pool_max_age", pool_max_age);
  I("communication_repair_rounds", communication_repair_rounds);
  B("communication_repair_enabled", communication_repair_enabled);
  B("pool_enabled", pool_enabled);
  D("elite_selection_probability", elite_selection_probability);
  D("pool_selection_probability", pool_selection_probability);
  I("elite_cooldown_after", elite_cooldown_after);
  I("elite_cooldown_iterations", elite_cooldown_iterations);
  if (waypoint_workspace) o.set("waypoint_workspace", dvec(std::vector<double>(waypoint_workspace->begin(), waypoint_workspace->end())));
  else o.set("waypoint_workspace", Json());
  o.set("waypoint_steps", dvec(waypoint_steps));
  I("neighborhood_candidates", neighborhood_candidates);
  OD("free_segment_radius", free_segment_radius);
  I("recreate_sample_slots", recreate_sample_slots);
  D("recreate_noise_scale", recreate_noise_scale);
  I("shake_candidate_prefix", shake_candidate_prefix);
  o.set("relay_radius_fractions", dvec(relay_radius_fractions));
  D("geometry_tolerance", geometry_tolerance);
  D("contact_tolerance", contact_tolerance);
  D("numerical_tolerance", numerical_tolerance);
  D("budget_tolerance", budget_tolerance);
  B("ruin_recreate_enabled", ruin_recreate_enabled);
  B("structural_decoder", structural_decoder);
  S("objective_mode", objective_mode);
  B("route_only", route_only);
  S("contact_kernel", contact_kernel);
  S("reconstruction_policy", reconstruction_policy);
  B("elite_reward_stagnation", elite_reward_stagnation);
  OD("max_cpu_seconds", max_cpu_seconds);
  I("shake_duplicate_retries", shake_duplicate_retries);
  if (max_neighbors_per_iteration) I("max_neighbors_per_iteration", *max_neighbors_per_iteration);
  else o.set("max_neighbors_per_iteration", Json());
  return o;
}

}  // namespace topcc
