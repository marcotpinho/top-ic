// Compact typed rows for the run histories. They are converted to Json only when the result is written
// (through LazyRows), keeping the exact key order and int/float/null spelling of the former Json rows.
#pragma once
#include <array>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "json.hpp"

namespace topcc {

// JSON spelling of a numeric value: null, the Python int 0 (sum() of no rewards) or a float.
enum class NumKind : std::uint8_t { Null, IntZero, Double };

inline Json num_json(double value, NumKind kind) {
  switch (kind) {
    case NumKind::Null: return Json();
    case NumKind::IntZero: return Json(0LL);
    default: return Json(value);
  }
}

inline Json opt_json(const std::optional<double>& v) { return v ? Json(*v) : Json(); }
inline Json opt_json(const std::optional<long long>& v) { return v ? Json(*v) : Json(); }

template <class Row>
struct VectorRows final : LazyRows {
  explicit VectorRows(std::vector<Row> r) : rows(std::move(r)) {}
  std::size_t size() const override { return rows.size(); }
  Json row(std::size_t i) const override { return rows[i].to_json(); }
  std::vector<Row> rows;
};

template <class Row>
Json rows_json(std::vector<Row> rows) {
  return Json::lazy_array(std::make_shared<const VectorRows<Row>>(std::move(rows)));
}

inline std::string snapshot_label(std::size_t index) {
  char buf[32];
  std::snprintf(buf, sizeof buf, "incumbent-%06zu", index);
  return buf;
}

// evaluation_history (48 B)
struct EvaluationEvent {
  double elapsed_seconds = 0.0;
  long long exact_evaluations = 0;
  long long evaluated_candidates = 0;
  double candidate_reward = 0.0;
  double archive_best_reward = 0.0;
  std::int32_t archive_front_size = 0;
  NumKind candidate_reward_kind = NumKind::Null;
  NumKind archive_best_reward_kind = NumKind::Null;
  bool within_runtime_limit = true;
  bool candidate_feasible = false;

  Json to_json() const {
    Json row = Json::object();
    row.set("elapsed_seconds", Json(elapsed_seconds));
    row.set("within_runtime_limit", Json(within_runtime_limit));
    row.set("exact_evaluations", Json(exact_evaluations));
    row.set("evaluated_candidates", Json(evaluated_candidates));
    row.set("candidate_reward", num_json(candidate_reward, candidate_reward_kind));
    row.set("candidate_feasible", Json(candidate_feasible));
    row.set("archive_front_size", Json(static_cast<long long>(archive_front_size)));
    row.set("archive_best_reward", num_json(archive_best_reward, archive_best_reward_kind));
    return row;
  }
};

// best_feasible_history / first_feasible (56 B); snapshot_index 0 = no snapshot id yet
struct FeasibleRecord {
  double elapsed_seconds = 0.0;
  long long exact_evaluations = 0;
  long long evaluated_candidates = 0;
  double reward = 0.0;
  double mean_completion_time = 0.0;
  double maximum_route_length = 0.0;
  std::uint32_t snapshot_index = 0;
  NumKind reward_kind = NumKind::Double;

  Json to_json() const {
    Json row = Json::object();
    row.set("elapsed_seconds", Json(elapsed_seconds));
    row.set("exact_evaluations", Json(exact_evaluations));
    row.set("evaluated_candidates", Json(evaluated_candidates));
    row.set("reward", num_json(reward, reward_kind));
    row.set("mean_completion_time", Json(mean_completion_time));
    row.set("maximum_route_length", Json(maximum_route_length));
    if (snapshot_index) row.set("route_snapshot_id", Json(snapshot_label(snapshot_index)));
    return row;
  }
};

struct ObjectivePoint {
  double reward_objective = 0.0;
  double second = 0.0;
  bool reward_int_zero = false;
  Json to_json() const {
    Json a = Json::array();
    a.push_back(reward_int_zero ? Json(0LL) : Json(reward_objective));
    a.push_back(Json(second));
    return a;
  }
};

// objective_history
struct ObjectiveRow {
  long long iteration = 0;
  double elapsed_seconds = 0.0;
  long long exact_evaluations = 0;
  double maximum_reward = 0.0;
  double hypervolume = 0.0;
  NumKind maximum_reward_kind = NumKind::Double;
  std::vector<ObjectivePoint> objectives;

  Json to_json() const {
    Json row = Json::object();
    row.set("iteration", Json(iteration));
    row.set("elapsed_seconds", Json(elapsed_seconds));
    row.set("exact_evaluations", Json(exact_evaluations));
    row.set("maximum_reward", num_json(maximum_reward, maximum_reward_kind));
    Json vectors = Json::array();
    for (const ObjectivePoint& p : objectives) vectors.push_back(p.to_json());
    row.set("objectives", std::move(vectors));
    row.set("hypervolume", Json(hypervolume));
    return row;
  }
};

// metrics_history
struct MetricsRow {
  long long iteration = 0;
  double elapsed_seconds = 0.0;
  long long exact_evaluations = 0;
  long long front_size = 0;
  long long pool_size = 0;
  std::optional<double> pool_min_cv, pool_median_cv;
  double pool_mean_age = 0.0;
  long long pool_age_discards = 0, pool_capacity_discards = 0, pool_dominance_discards = 0;
  double pool_base_fraction = 0.0;
  std::optional<double> rho_front, rho_pool;
  std::optional<std::int32_t> nd_front_size, nd_pool_size;
  double cache_hit_rate = 0.0;
  double hypervolume = 0.0;
  double maximum_reward = 0.0;
  NumKind maximum_reward_kind = NumKind::Double;

  Json to_json() const {
    Json row = Json::object();
    row.set("iteration", Json(iteration));
    row.set("elapsed_seconds", Json(elapsed_seconds));
    row.set("exact_evaluations", Json(exact_evaluations));
    row.set("front_size", Json(front_size));
    row.set("pool_size", Json(pool_size));
    row.set("pool_min_cv", opt_json(pool_min_cv));
    row.set("pool_median_cv", opt_json(pool_median_cv));
    row.set("pool_mean_age", Json(pool_mean_age));
    row.set("pool_age_discards", Json(pool_age_discards));
    row.set("pool_capacity_discards", Json(pool_capacity_discards));
    row.set("pool_dominance_discards", Json(pool_dominance_discards));
    row.set("pool_base_fraction", Json(pool_base_fraction));
    row.set("rho_front", opt_json(rho_front));
    row.set("rho_pool", opt_json(rho_pool));
    row.set("nd_front_size", nd_front_size ? Json(static_cast<long long>(*nd_front_size)) : Json());
    row.set("nd_pool_size", nd_pool_size ? Json(static_cast<long long>(*nd_pool_size)) : Json());
    row.set("cache_hit_rate", Json(cache_hit_rate));
    row.set("hypervolume", Json(hypervolume));
    row.set("maximum_reward", num_json(maximum_reward, maximum_reward_kind));
    return row;
  }
};

// initialization_history
struct InitializationRow {
  long long sequence = 0;
  double elapsed_seconds = 0.0;
  std::string family;
  long long exact_evaluations = 0;
  std::string outcome;
  double declared_reward = 0.0;
  double evaluated_reward = 0.0;
  double cv = 0.0;
  std::array<double, 2> objectives{};
  std::string reason;
  NumKind declared_reward_kind = NumKind::Double;
  NumKind evaluated_reward_kind = NumKind::Null;
  NumKind cv_kind = NumKind::Null;
  bool has_objectives = false;
  bool valid = false;

  Json to_json() const {
    Json row = Json::object();
    row.set("sequence", Json(sequence));
    row.set("elapsed_seconds", Json(elapsed_seconds));
    row.set("family", Json(family));
    row.set("exact_evaluations", Json(exact_evaluations));
    row.set("outcome", Json(outcome));
    row.set("valid", Json(valid));
    row.set("declared_reward", num_json(declared_reward, declared_reward_kind));
    row.set("evaluated_reward", num_json(evaluated_reward, evaluated_reward_kind));
    row.set("cv", num_json(cv, cv_kind));
    Json obj;
    if (has_objectives) {
      obj = Json::array();
      for (double v : objectives) obj.push_back(Json(v));
    }
    row.set("objectives", std::move(obj));
    row.set("reason", Json(reason));
    return row;
  }
};

// history (accepted_history)
struct AcceptedRow {
  long long evaluations = 0;
  long long front = 0;
  double reward = 0.0;
  Json to_json() const {
    Json row = Json::object();
    row.set("evaluations", Json(evaluations));
    row.set("front", Json(front));
    row.set("reward", Json(reward));
    return row;
  }
};

// communication_repair_history
struct RepairRow {
  std::int32_t round = 0;
  std::optional<double> before_cv;
  double after_cv = 0.0;
  std::string family;
  std::vector<std::int32_t> at_risk_contact_ids;
  Json to_json() const {
    Json row = Json::object();
    row.set("round", Json(static_cast<long long>(round)));
    row.set("before_cv", opt_json(before_cv));
    row.set("after_cv", Json(after_cv));
    row.set("family", Json(family));
    Json ids = Json::array();
    for (std::int32_t id : at_risk_contact_ids) ids.push_back(Json(static_cast<long long>(id)));
    row.set("at_risk_contact_ids", std::move(ids));
    return row;
  }
};

// budget_repairs
struct BudgetRepairRow {
  std::vector<double> initial_completion_times, final_completion_times;
  std::vector<std::string> tasks_dropped, free_waypoints_dropped;
  double team_reward_lost = 0.0;
  bool within_budgets = false;
  std::string source_family;
  Json to_json() const {
    auto list = [](const std::vector<double>& v) {
      Json a = Json::array();
      for (double x : v) a.push_back(Json(x));
      return a;
    };
    auto strings = [](const std::vector<std::string>& v) {
      Json a = Json::array();
      for (const auto& x : v) a.push_back(Json(x));
      return a;
    };
    Json row = Json::object();
    row.set("free_removal_policy", Json("local_contact_preservation"));
    row.set("initial_completion_times", list(initial_completion_times));
    row.set("final_completion_times", list(final_completion_times));
    row.set("tasks_dropped", strings(tasks_dropped));
    row.set("free_waypoints_dropped", strings(free_waypoints_dropped));
    row.set("team_reward_lost", Json(team_reward_lost));
    row.set("within_budgets", Json(within_budgets));
    row.set("source_family", Json(source_family));
    return row;
  }
};

// neighborhood.executions
struct ExecutionRow {
  long long sequence = 0;
  std::string neighborhood;
  std::string phase;
  std::optional<long long> iteration, pass;
  long long candidates_generated = 0;
  double generation_seconds = 0.0;
  std::optional<long long> candidates_evaluated;
  Json to_json() const {
    Json row = Json::object();
    row.set("sequence", Json(sequence));
    row.set("neighborhood", Json(neighborhood));
    row.set("phase", Json(phase));
    row.set("iteration", opt_json(iteration));
    row.set("pass", opt_json(pass));
    row.set("candidates_generated", Json(candidates_generated));
    row.set("generation_seconds", Json(generation_seconds));
    if (candidates_evaluated) row.set("candidates_evaluated", Json(*candidates_evaluated));
    return row;
  }
};

// selection_history
enum class SelectionSource : std::uint8_t { Elite, Front, Pool };

inline const char* source_name(SelectionSource s) {
  switch (s) {
    case SelectionSource::Elite: return "elite";
    case SelectionSource::Front: return "front";
    default: return "pool";
  }
}

struct ShakeAttemptRow {
  std::int32_t strength = 0;
  bool duplicate = false;
  bool evaluated = false;
};

struct SourceStatsRow {
  long long attempts = 0;
  long long improvements = 0;
  double hypervolume_gain = 0.0;
  long long evaluations = 0;
  Json to_json() const {
    Json o = Json::object();
    o.set("attempts", Json(attempts));
    o.set("improvements", Json(improvements));
    o.set("hypervolume_gain", Json(hypervolume_gain));
    o.set("evaluations", Json(evaluations));
    return o;
  }
};

struct SelectionRecord {
  enum Flag : std::uint8_t {
    HasShake = 1,         // shake_duplicate_retry_limit, shake_attempts, shake_duplicate_outcomes, shake_retry_count
    HasRemoval = 2,       // removal_strength, shake_evaluated
    HasNeighbors = 4,     // repair_neighbors_generated, local_neighbors_generated
    HasExecution = 8,     // exact_evaluations_spent .. pool_improved
    HasExpansion = 16,    // improved, source_stats, elite_failures, elite_cooldown_remaining
    HasStagnation = 32    // stagnation_reset
  };

  double rho_elite = 0.0, rho_front = 0.0, rho_pool = 0.0;
  double base_cv = 0.0, base_reward = 0.0, base_mean_time = 0.0;
  double elapsed_seconds = 0.0, hypervolume_gain = 0.0;
  long long iteration = 0;
  long long exact_evaluations_spent = 0;
  long long repair_neighbors_generated = 0, local_neighbors_generated = 0;
  long long elite_failures = 0, elite_cooldown_remaining = 0;
  SourceStatsRow source_stats;
  std::vector<ShakeAttemptRow> shake_attempts;
  std::array<std::uint8_t, 32> base_fingerprint{};
  std::int32_t nd_front_size = 0, nd_pool_size = 0;
  std::int32_t shake_duplicate_retry_limit = 0, removal_strength = 0;
  SelectionSource source = SelectionSource::Pool;
  std::uint8_t flags = 0;
  bool pool_selection_enabled = false, elite_enabled = false;
  bool shake_evaluated = false, front_changed = false, pool_improved = false, improved = false,
       stagnation_reset = false;

  bool has(Flag f) const { return (flags & f) != 0; }

  static std::array<std::uint8_t, 32> fingerprint_from_hex(const std::string& hex) {
    std::array<std::uint8_t, 32> out{};
    auto nibble = [](char c) { return c >= 'a' ? c - 'a' + 10 : c - '0'; };
    for (std::size_t i = 0; i < 32 && 2 * i + 1 < hex.size(); ++i)
      out[i] = static_cast<std::uint8_t>(nibble(hex[2 * i]) * 16 + nibble(hex[2 * i + 1]));
    return out;
  }

  std::string fingerprint_hex() const {
    static const char digits[] = "0123456789abcdef";
    std::string s;
    for (std::uint8_t b : base_fingerprint) {
      s += digits[b >> 4];
      s += digits[b & 15];
    }
    return s;
  }

  Json to_json() const {
    Json r = Json::object();
    r.set("source", Json(source_name(source)));
    r.set("rho_elite", Json(rho_elite));
    r.set("rho_front", Json(rho_front));
    r.set("rho_pool", Json(rho_pool));
    r.set("nd_front_size", Json(static_cast<long long>(nd_front_size)));
    r.set("nd_pool_size", Json(static_cast<long long>(nd_pool_size)));
    r.set("base_cv", Json(base_cv));
    r.set("pool_selection_enabled", Json(pool_selection_enabled));
    r.set("elite_enabled", Json(elite_enabled));
    r.set("base_fingerprint", Json(fingerprint_hex()));
    r.set("base_reward", Json(base_reward));
    r.set("base_mean_time", Json(base_mean_time));
    r.set("iteration", Json(iteration));
    if (has(HasShake)) {
      r.set("shake_duplicate_retry_limit", Json(static_cast<long long>(shake_duplicate_retry_limit)));
      Json attempts = Json::array();
      Json outcomes = Json::array();
      for (const ShakeAttemptRow& a : shake_attempts) {
        Json item = Json::object();
        item.set("strength", Json(static_cast<long long>(a.strength)));
        item.set("duplicate", Json(a.duplicate));
        item.set("evaluated", Json(a.evaluated));
        attempts.push_back(std::move(item));
        outcomes.push_back(Json(a.duplicate));
      }
      r.set("shake_attempts", std::move(attempts));
      r.set("shake_duplicate_outcomes", std::move(outcomes));
      const long long count = static_cast<long long>(shake_attempts.size());
      r.set("shake_retry_count", Json(count - 1 > 0 ? count - 1 : 0LL));
    }
    if (has(HasRemoval)) {
      r.set("removal_strength", Json(static_cast<long long>(removal_strength)));
      r.set("shake_evaluated", Json(shake_evaluated));
    }
    if (has(HasNeighbors)) {
      r.set("repair_neighbors_generated", Json(repair_neighbors_generated));
      r.set("local_neighbors_generated", Json(local_neighbors_generated));
    }
    if (has(HasExecution)) {
      r.set("exact_evaluations_spent", Json(exact_evaluations_spent));
      r.set("elapsed_seconds", Json(elapsed_seconds));
      r.set("hypervolume_gain", Json(hypervolume_gain));
      r.set("front_changed", Json(front_changed));
      r.set("pool_improved", Json(pool_improved));
    }
    if (has(HasExpansion)) {
      r.set("improved", Json(improved));
      r.set("source_stats", source_stats.to_json());
      r.set("elite_failures", Json(elite_failures));
      r.set("elite_cooldown_remaining", Json(elite_cooldown_remaining));
    }
    if (has(HasStagnation)) r.set("stagnation_reset", Json(stagnation_reset));
    return r;
  }
};

}  // namespace topcc
