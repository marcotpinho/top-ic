// Neighborhood families (mirrors core/neighborhoods/*.py). Each family is a lazy generator in Python; here it calls
// emit(candidate) per yield and returns immediately when emit returns false (Python never resumes an exhausted islice).
#pragma once
#include <functional>
#include <set>
#include <string>
#include <vector>

#include "config.hpp"
#include "problem.hpp"
#include "pyrandom.hpp"
#include "solution.hpp"
#include "types.hpp"

namespace top_icc {

using EmitStop = std::function<bool(Solution)>;

// common.py / impact.py
Solution nb_normalize(Routes routes);
std::string nb_fresh_id(const Solution& solution, const std::string& prefix);
Solution nb_with_impact(const Solution& parent, Solution candidate, const std::vector<int>& agents);
Solution nb_edited(const Solution& solution, int agent, Route route);
bool nb_in_workspace(const Vec2& point, const std::optional<std::array<double, 4>>& workspace);
bool nb_changed_connectors_feasible(const Route& route, int first_changed, int last_changed,
                                    const MotionLimits& limits);
std::set<std::string> nb_reached_task_ids(const Solution& solution);
std::vector<const Task*> nb_unreached_tasks(const Solution& solution, const Problem& problem);
std::optional<RouteEdit> infer_route_edit(const Solution& parent, const Solution& candidate, int agent);
std::shared_ptr<const CandidateImpact> infer_candidate_impact(const Solution& parent, const Solution& candidate,
                                                              const std::vector<int>& agents);

// Reservoir sampling (common.sample_candidates). `produce(push)` enumerates the proposals in Python order.
template <class P, class Produce>
std::vector<P> nb_sample_candidates(Produce&& produce, PyRandom& rng, std::size_t cap) {
  std::vector<P> chosen;
  std::size_t count = 0;
  produce([&](P p) {
    ++count;
    if (chosen.size() < cap) {
      chosen.push_back(std::move(p));
    } else {
      std::size_t index = rng.randrange(count);
      if (index < cap) chosen[index] = std::move(p);
    }
  });
  rng.shuffle(chosen);
  return chosen;
}

void generate_insert(const Solution&, const Problem&, const Config&, PyRandom&, const EmitStop&);
void generate_remove(const Solution&, const Problem&, const Config&, PyRandom&, const EmitStop&);
void generate_two_opt(const Solution&, const Problem&, const Config&, PyRandom&, const EmitStop&);
void generate_assignment(const Solution&, const Problem&, const Config&, PyRandom&, const EmitStop&);
void generate_free_segment(const Solution&, const Problem&, const Config&, PyRandom&, const EmitStop&);
void generate_velocity_change(const Solution&, const Problem&, const Config&, PyRandom&, const EmitStop&);
// registry: false if the name is unknown
bool generate_family(const std::string& name, const Solution&, const Problem&, const Config&, PyRandom&,
                     const EmitStop&);

}  // namespace top_icc
