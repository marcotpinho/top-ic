// Port of src/core/evaluation/contact_index.py.
#pragma once
#include <memory>
#include <utility>
#include <vector>

#include "solution.hpp"
#include "types.hpp"

namespace top_icc {

std::shared_ptr<const PairContactIndex> build_contact_index(const std::vector<ContactRecord>& records,
                                                            int num_agents);

std::vector<int> contacts_at_risk(const PairContactIndex& index, const std::vector<int>& agents,
                                  double cutoff);

std::pair<std::vector<ContactWitness>, std::vector<ContactSlack>> build_contact_certificates(
    const PairContactIndex& index, const std::vector<TrajectoryPtr>& trajectories,
    const std::vector<MotionLimits>& limits, double radius);

}  // namespace top_icc
