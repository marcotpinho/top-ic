// Search/physical configuration (mirrors entities/problem/Config.py field for field).
#pragma once
#include <optional>
#include <string>
#include <vector>

#include "json.hpp"
#include "types.hpp"

namespace topcc {

struct Config {
  long long seed = 42;
  int evaluation_cache_size = 4096;
  int route_cache_size = 4096;
  bool incremental_evaluation = true;
  bool verify_incremental = false;
  double max_seconds = 30.0;
  long long max_evaluations = 2000;
  long long max_iterations = 100;
  double initialization_budget_fraction = 0.2;
  double neighborhood_hv_tau = 0.0;
  int neighborhood_max_passes = 3;
  int kinematic_refinement_interval = 3;
  int archive_size = 100;
  int headings = 8;
  double eps_reward = 1.0;
  double eps_time = 0.1;
  std::vector<double> speed_fractions{0.1, 0.25, 0.5, 0.75, 1.0};
  std::vector<int> velocity_segment_lengths{2, 3};
  std::vector<std::string> disabled;
  double comm_range = 2.0;
  std::optional<double> rssi_threshold;
  double rssi_tx_power = -30.0;
  double rssi_path_loss_exponent = 2.0;
  double rssi_min_distance = 0.1;
  double recurrence_bound = 5.0;
  std::string relay_policy = "full";
  bool free_moves_enabled = true;
  bool optimize_velocities = true;
  int dominated_archive_size = 100;
  int pool_max_age = 5;
  int communication_repair_rounds = 3;
  bool communication_repair_enabled = true;
  bool pool_enabled = true;
  double elite_selection_probability = 0.3;
  double pool_selection_probability = 0.3;
  int elite_cooldown_after = 3;
  int elite_cooldown_iterations = 3;
  std::optional<std::array<double, 4>> waypoint_workspace;
  std::vector<double> waypoint_steps{1.0, 0.25};
  int neighborhood_candidates = 120;
  std::optional<double> free_segment_radius;
  int recreate_sample_slots = 8;
  double recreate_noise_scale = 1.0;
  int shake_candidate_prefix = 200;
  std::vector<double> relay_radius_fractions{0.5, 1.0, 1.5, 2.0};
  double geometry_tolerance = 1e-9;
  double contact_tolerance = 2e-7;
  double numerical_tolerance = 1e-13;
  double budget_tolerance = 1e-7;
  bool ruin_recreate_enabled = true;
  bool structural_decoder = false;
  std::string objective_mode = "reward_time";
  bool route_only = false;
  std::string contact_kernel = "python";  // accepted for schema compatibility; unused
  // Variant "cached insertion distances" (appended after contact_kernel, same order as the Python dataclass)
  std::string reconstruction_policy = "legacy";  // "legacy" | "expanded"
  bool elite_reward_stagnation = false;
  std::optional<double> max_cpu_seconds;
  int shake_duplicate_retries = 0;  // 0, 1 or 2
  std::optional<int> max_neighbors_per_iteration;

  // Implemented in config.cpp
  void finalize();  // __post_init__: route_only overrides, validation, rssi -> comm_range
  double communication_rssi_threshold() const;
  double contact_rssi_threshold() const;
  static Config from_json(const Json& config_dict);  // keys as in result["config"]
  Json to_json() const;                              // asdict(config) order and values
};

}  // namespace topcc
