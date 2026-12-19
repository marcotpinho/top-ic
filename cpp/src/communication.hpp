// Port of src/core/evaluation/communication.py (vector-clock sweep, numpy semantics).
#pragma once
#include <optional>
#include <set>
#include <string>
#include <vector>

#include "counter.hpp"
#include "solution.hpp"
#include "types.hpp"

namespace top_icc {

// numpy float64 np.sum over a contiguous 1-D array (identity 0.0 + pairwise blocks).
double np_sum(const double* a, std::size_t n);

std::vector<std::vector<int>> components(int num_agents, const std::vector<std::pair<int, int>>& edges);

// clock is a row-major num_agents x num_agents matrix.
void propagate(std::vector<double>& clock, int num_agents, double time,
               const std::vector<std::pair<int, int>>& edges);
void update_information(std::vector<double>& clock, int num_agents, double time,
                        const std::vector<std::pair<int, int>>& edges,
                        const std::string& relay_policy);

CommunicationResult sweep(int num_agents, double horizon, const std::vector<ContactRecord>& records,
                          std::optional<double> recurrence_bound = std::nullopt,
                          const std::string& relay_policy = "full",
                          bool track_indirect_updates = false);

CommunicationResult evaluate_communication(
    const std::vector<TrajectoryPtr>& trajectories, double rssi_threshold,
    std::optional<double> recurrence_bound = std::nullopt, const std::string& relay_policy = "full",
    const CommunicationResult* parent_communication = nullptr,
    const std::set<int>* reusable_agents = nullptr, std::optional<double> parent_horizon = std::nullopt,
    Counter* metrics = nullptr, const std::vector<TimingImpact>& timing_impacts = {});

}  // namespace top_icc
