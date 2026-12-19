#include "contact_index.hpp"

#include <algorithm>

namespace top_icc {

std::shared_ptr<const PairContactIndex> build_contact_index(const std::vector<ContactRecord>& records,
                                                            int num_agents) {
  auto index = std::make_shared<PairContactIndex>();
  index->by_agent.assign(static_cast<std::size_t>(num_agents), {});
  for (const auto& record : records) {
    std::vector<int> ids;
    for (const auto& [start, end] : record.effective) {
      int identifier = static_cast<int>(index->intervals.size());
      index->intervals.push_back(ContactInterval{identifier, record.agents, start, end});
      ids.push_back(identifier);
      index->by_agent.at(static_cast<std::size_t>(record.agents.first)).push_back(identifier);
      index->by_agent.at(static_cast<std::size_t>(record.agents.second)).push_back(identifier);
    }
    index->by_pair.push_back(std::move(ids));
  }
  return index;
}

std::vector<int> contacts_at_risk(const PairContactIndex& index, const std::vector<int>& agents,
                                  double cutoff) {
  std::vector<int> selected;
  for (int agent : agents) {
    const auto& ids = index.by_agent.at(static_cast<std::size_t>(agent));
    selected.insert(selected.end(), ids.begin(), ids.end());
  }
  std::sort(selected.begin(), selected.end());
  selected.erase(std::unique(selected.begin(), selected.end()), selected.end());
  std::vector<int> out;
  for (int id : selected)
    if (index.intervals[static_cast<std::size_t>(id)].end >= cutoff) out.push_back(id);
  return out;
}

std::pair<std::vector<ContactWitness>, std::vector<ContactSlack>> build_contact_certificates(
    const PairContactIndex& index, const std::vector<TrajectoryPtr>& trajectories,
    const std::vector<MotionLimits>& limits, double radius) {
  std::vector<ContactWitness> witnesses;
  std::vector<ContactSlack> slacks;
  for (const auto& interval : index.intervals) {
    double time = (interval.start + interval.end) / 2;
    auto first = static_cast<std::size_t>(interval.agents.first);
    auto second = static_cast<std::size_t>(interval.agents.second);
    Vec2 a = trajectories[first]->state(time).position;
    Vec2 b = trajectories[second]->state(time).position;
    double distance = py_hypot(a[0] - b[0], a[1] - b[1]);
    double speed_bound = py_hypot(limits[first].velocity[0], limits[first].velocity[1]) +
                         py_hypot(limits[second].velocity[0], limits[second].velocity[1]);
    double t1 = time - interval.start, t2 = interval.end - time;
    double temporal = t2 < t1 ? t2 : t1;
    double d = radius - distance;
    double margin = d > 0.0 ? d : 0.0;
    double certified;
    if (speed_bound <= 0) {
      certified = temporal;
    } else {
      double m2 = margin / speed_bound;
      certified = m2 < temporal ? m2 : temporal;
    }
    witnesses.push_back(ContactWitness{interval.id, time, margin});
    slacks.push_back(ContactSlack{interval.id, certified, certified});
  }
  return {std::move(witnesses), std::move(slacks)};
}

}  // namespace top_icc
