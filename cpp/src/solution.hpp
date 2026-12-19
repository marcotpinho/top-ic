// Solutions and evaluation records (mirrors entities/routing, entities/evaluation, entities/repair).
#pragma once
#include <cstdint>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <tuple>
#include <vector>

#include "types.hpp"

namespace top_icc {

struct RouteEdit {
  int agent = 0;
  int first_changed_visit = 0;
  int last_changed_visit = 0;
  int first_changed_connector = 0;
  int old_suffix_start = 0;
  int new_suffix_start = 0;
};

struct CandidateImpact {
  std::vector<RouteEdit> edits;
  const RouteEdit* for_agent(int agent) const {
    for (const auto& e : edits) if (e.agent == agent) return &e;
    return nullptr;
  }
  std::vector<int> agents() const {
    std::vector<int> out;
    for (const auto& e : edits) out.push_back(e.agent);
    return out;
  }
};

struct RouteTimeline {
  std::vector<double> connector_durations;
  std::vector<std::pair<int, int>> connector_piece_ranges;
  std::vector<std::pair<double, double>> visit_times;
  double completion_time = 0.0;
};

struct TimingImpact {
  int agent = 0;
  int first_changed_connector = 0;
  double first_changed_time = 0.0;
  double old_completion_time = 0.0;
  double new_completion_time = 0.0;
  std::vector<double> visit_deltas;
  double completion_delta() const { return new_completion_time - old_completion_time; }
};

struct VisitSlack {
  int agent = 0;
  double budget_slack = 0.0;
  std::vector<double> by_visit;
};

struct ContactInterval {
  int id = 0;
  std::pair<int, int> agents{0, 0};
  double start = 0.0;
  double end = 0.0;
};
struct ContactRecord {
  std::pair<int, int> agents{0, 0};
  std::vector<std::pair<double, double>> raw;
  std::vector<std::pair<double, double>> effective;
};
struct PairContactIndex {
  std::vector<ContactInterval> intervals;
  std::vector<std::vector<int>> by_pair;
  std::vector<std::vector<int>> by_agent;
};
struct ContactWitness {
  int contact_id = 0;
  double time = 0.0;
  double distance_margin = 0.0;
};
struct ContactSlack {
  int contact_id = 0;
  double allowed_early_shift = 0.0;
  double allowed_late_shift = 0.0;
};
struct ClockCheckpoint {
  double time = 0.0;
  std::vector<std::vector<double>> clock;
  std::vector<std::pair<int, int>> active_edges;
};

struct Bottleneck {
  int source = 0;
  int receiver = 0;
  double time = 0.0;
  std::string phase;
};
struct IndirectUpdate {
  double time = 0.0;
  std::string phase;
  std::string kind;
  int source = 0;
  int receiver = 0;
  std::optional<int> hops;
};

struct CommunicationResult {
  double peak_staleness = 0.0;
  std::vector<ContactRecord> contacts;
  std::vector<std::tuple<double, double, double>> history;
  std::vector<std::vector<double>> final_clock;
  std::optional<Bottleneck> bottleneck;
  std::string numerical_status = "resolved";
  std::vector<std::vector<double>> pair_peaks;
  double integrated_excess = 0.0;
  std::shared_ptr<const PairContactIndex> index;
  std::vector<ClockCheckpoint> checkpoints;
  std::string relay_policy = "full";
  std::vector<IndirectUpdate> indirect_clock_updates;
};

struct RepairWitness {
  int contact_id = 0;
  std::pair<int, int> agents{0, 0};
  double start = 0.0;
  double end = 0.0;
};
struct RepairContext {
  std::shared_ptr<const CandidateImpact> impact;
  std::optional<double> first_affected_time;
  std::vector<int> at_risk_contact_ids;
  std::vector<RepairWitness> witnesses;
  std::vector<double> remaining_budget_slack;
};

struct FirstVisitor {
  std::string task;
  int agent = 0;
  double time = 0.0;
};

struct Evaluation {
  bool valid = false;
  std::vector<double> objectives;  // 2 entries
  std::vector<double> completion_times;
  std::vector<std::set<std::string>> reached_tasks;
  std::vector<TrajectoryPtr> trajectories;
  std::string reason;
  std::optional<double> peak_staleness;
  std::vector<FirstVisitor> first_visitors;
  bool motion_budget_valid = false;
  double comm_violation = 0.0;
  std::shared_ptr<const CommunicationResult> communication;
  std::vector<std::vector<std::pair<double, double>>> visit_times;
  std::string validation_status = "valid";
  std::vector<std::shared_ptr<const RouteTimeline>> timelines;
  std::vector<TimingImpact> timing_impacts;
  std::vector<VisitSlack> visit_slacks;
  std::shared_ptr<const PairContactIndex> contact_index;
  std::vector<ContactWitness> contact_witnesses;
  std::vector<ContactSlack> contact_slacks;
  std::shared_ptr<const RepairContext> repair_context;

  double reward() const { return -objectives[0]; }
};
using EvaluationPtr = std::shared_ptr<const Evaluation>;

// Immutable candidate. Copies are cheap (shared routes). key is a canonical byte string of
// (kind, position, velocity, task_id) per visit; visit ids are excluded, -0.0 equals 0.0.
struct Solution {
  std::shared_ptr<const Routes> routes;
  EvaluationPtr evaluation;
  std::shared_ptr<const CandidateImpact> impact;
  std::string key;

  Solution() = default;
  explicit Solution(Routes r);  // validates visits? no: callers validate; computes key
  Solution with_evaluation(EvaluationPtr e) const { Solution s = *this; s.evaluation = std::move(e); return s; }
  Solution with_impact(std::shared_ptr<const CandidateImpact> i) const { Solution s = *this; s.impact = std::move(i); return s; }
  const Routes& r() const { return *routes; }
  const std::vector<double>* objectives() const { return evaluation ? &evaluation->objectives : nullptr; }
  bool dominates(const Solution& other) const;
};

std::string solution_key(const Routes& routes);

// 64-bit digest of a solution key (FNV-1a with a final avalanche), used where only duplicate detection is needed.
inline std::uint64_t key_hash64(const std::string& key) {
  std::uint64_t h = 0xcbf29ce484222325ULL;
  for (unsigned char c : key) { h ^= c; h *= 0x100000001b3ULL; }
  h ^= h >> 33; h *= 0xff51afd7ed558ccdULL; h ^= h >> 33; h *= 0xc4ceb9fe1a85ec53ULL; h ^= h >> 33;
  return h;
}

}  // namespace top_icc
