#include "archive.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <unordered_map>
#include <unordered_set>

#include "pymath.hpp"
#include "types.hpp"

namespace top_icc {

namespace {
inline double py_max2(double a, double b) { return b > a ? b : a; }

std::string repr_float_tuple(const double* v, std::size_t n) {
  std::string out = "(";
  for (std::size_t i = 0; i < n; ++i) {
    if (i) out += ", ";
    out += format_double(v[i]);
  }
  if (n == 1) out += ",";
  out += ")";
  return out;
}

bool same_objectives(const Solution& a, const Solution& b) {
  return a.evaluation->objectives == b.evaluation->objectives;
}
bool has_key(const std::vector<Solution>& list, const std::string& key) {
  for (const auto& s : list)
    if (s.key == key) return true;
  return false;
}
}  // namespace

// ------------------------------------------------------------- epsilon::Archive
namespace epsilon {

Archive::Archive(int max_size_, double eps_reward, double eps_time)
    : max_size(max_size_), epsilon{eps_reward, eps_time} {
  if (max_size_ < 1 || !(std::isfinite(eps_reward) && eps_reward > 0) ||
      !(std::isfinite(eps_time) && eps_time > 0))
    throw ValueError("Archive capacity and epsilon widths must be positive");
}

std::array<double, 2> Archive::box(const Solution& solution) const {
  const auto& o = solution.evaluation->objectives;
  if (o.size() != epsilon.size()) throw ValueError("Objective dimension does not match archive epsilon");
  return {std::floor(o[0] / epsilon[0]), std::floor(o[1] / epsilon[1])};
}

bool Archive::box_dominates(const std::array<double, 2>& a, const std::array<double, 2>& b) {
  return vector_dominates(a, b);
}

std::vector<Solution> Archive::filter(const std::vector<Solution>& solutions) const {
  auto rep_less = [&](const Solution& s, const std::array<double, 2>& bs, const Solution& t,
                      const std::array<double, 2>& bt) {
    auto dist = [&](const Solution& x, const std::array<double, 2>& b) {
      const auto& o = x.evaluation->objectives;
      double terms[2];
      for (int i = 0; i < 2; ++i) terms[i] = py_pow(o[i] / epsilon[i] - b[i], 2.0);
      return py_sum(terms, 2);
    };
    double ds = dist(s, bs), dt = dist(t, bt);
    if (ds != dt) return ds < dt;
    const auto& os = s.evaluation->objectives;
    const auto& ot = t.evaluation->objectives;
    for (std::size_t i = 0; i < os.size() && i < ot.size(); ++i)
      if (os[i] != ot[i]) return os[i] < ot[i];
    if (os.size() != ot.size()) return os.size() < ot.size();
    return repr_key(s) < repr_key(t);
  };
  std::map<std::array<double, 2>, std::size_t> where;
  std::vector<std::array<double, 2>> boxes;
  std::vector<const Solution*> reps;
  for (const auto& s : solutions) {
    auto b = box(s);
    auto it = where.find(b);
    if (it == where.end()) {
      where.emplace(b, boxes.size());
      boxes.push_back(b);
      reps.push_back(&s);
    } else if (rep_less(s, b, *reps[it->second], b)) {
      reps[it->second] = &s;
    }
  }
  std::vector<const Solution*> kept;
  for (std::size_t i = 0; i < boxes.size(); ++i) {
    bool dominated = false;
    for (std::size_t j = 0; j < boxes.size() && !dominated; ++j)
      if (box_dominates(boxes[j], boxes[i])) dominated = true;
    if (!dominated) kept.push_back(reps[i]);
  }
  std::stable_sort(kept.begin(), kept.end(), [](const Solution* a, const Solution* b) {
    const auto& x = a->evaluation->objectives;
    const auto& y = b->evaluation->objectives;
    for (std::size_t i = 0; i < x.size() && i < y.size(); ++i)
      if (x[i] != y[i]) return x[i] < y[i];
    return x.size() < y.size();
  });
  std::vector<Solution> out;
  out.reserve(kept.size());
  for (auto* p : kept) out.push_back(*p);
  return out;
}

bool Archive::add(const Solution& solution) {
  if (!solution.evaluation || !solution.evaluation->valid) return false;
  if (has_key(front, solution.key) || has_key(alternatives, solution.key)) return false;
  std::vector<Solution> old = front;
  std::vector<Solution> merged = old;
  merged.push_back(solution);
  front = filter(merged);
  while (static_cast<int>(front.size()) > max_size) {
    epsilon = {epsilon[0] * 2, epsilon[1] * 2};
    ++coarsenings;
    front = filter(front);
  }
  bool retained = has_key(front, solution.key);
  auto consider = [&](const Solution& s) {
    if (!has_key(front, s.key)) {
      bool eq = false;
      for (const auto& f : front)
        if (same_objectives(f, s)) { eq = true; break; }
      if (eq && !has_key(alternatives, s.key)) alternatives.push_back(s);
    }
  };
  for (const auto& s : old) consider(s);
  consider(solution);
  std::vector<Solution> kept;
  for (const auto& s : alternatives) {
    for (const auto& f : front)
      if (same_objectives(f, s)) { kept.push_back(s); break; }
  }
  if (static_cast<int>(kept.size()) > max_size) kept.erase(kept.begin(), kept.end() - max_size);
  alternatives = std::move(kept);
  return retained;
}

}  // namespace epsilon

// ------------------------------------------------------------- ParetoPool
ParetoPool::ParetoPool(int capacity_, int max_age_, SearchProfile* profile_, std::string mode)
    : profile(profile_ ? profile_ : &own_profile_),
      capacity(capacity_),
      max_age(max_age_),
      objective_mode(std::move(mode)) {}

void ParetoPool::sync() {
  solutions_.clear();
  solutions_.reserve(members.size());
  for (const auto& m : members) solutions_.push_back(m.solution);
}

void ParetoPool::update(const std::vector<Solution>& candidates, const std::vector<Solution>& front) {
  std::unordered_set<std::string> front_keys;
  std::unordered_map<std::string, std::size_t> existing;
  std::vector<PoolMember> merged;
  std::unordered_map<std::string, std::size_t> merged_index;
  std::vector<std::size_t> eligible;
  long long aged_out;
  {
    ScopedTimer t(profile->pool_merge_seconds);
    for (const auto& s : front) front_keys.insert(s.key);
    for (std::size_t i = 0; i < members.size(); ++i) existing[members[i].solution.key] = i;
    auto consider = [&](const Solution& s) {
      if (!front_keys.count(s.key) && !merged_index.count(s.key)) {
        merged_index.emplace(s.key, merged.size());
        auto it = existing.find(s.key);
        merged.push_back(it != existing.end() ? members[it->second] : PoolMember{s, 0});
      }
    };
    for (const auto& m : members) consider(m.solution);
    for (const auto& s : candidates) consider(s);
    for (std::size_t i = 0; i < merged.size(); ++i)
      if (merged[i].age <= max_age) eligible.push_back(i);
    aged_out = static_cast<long long>(merged.size() - eligible.size());
  }
  std::vector<std::size_t> survivors;
  std::vector<PoolVector> points;
  long long dominance_discards;
  {
    ScopedTimer t(profile->pool_dominance_seconds);
    for (auto i : eligible)
      if (existing.count(merged[i].solution.key)) {
        survivors.push_back(i);
        points.push_back(pool_vector(merged[i].solution, objective_mode));
      }
    for (auto i : eligible) {
      const Solution& candidate = merged[i].solution;
      if (existing.count(candidate.key)) continue;
      PoolVector point = pool_vector(candidate, objective_mode);
      bool dominated = false;
      for (const auto& other : points)
        if (vector_dominates(other, point)) { dominated = true; break; }
      if (dominated) continue;
      std::size_t w = 0;
      for (std::size_t k = 0; k < survivors.size(); ++k) {
        if (!vector_dominates(point, points[k])) {
          survivors[w] = survivors[k];
          points[w] = points[k];
          ++w;
        }
      }
      survivors.resize(w);
      points.resize(w);
      survivors.push_back(i);
      points.push_back(point);
    }
    dominance_discards = static_cast<long long>(eligible.size() - survivors.size());
  }
  long long capacity_discards;
  {
    ScopedTimer t(profile->pool_crowding_seconds);
    capacity_discards = std::max<long long>(0, static_cast<long long>(survivors.size()) - capacity);
    if (capacity_discards) {
      std::vector<Solution> sols;
      sols.reserve(survivors.size());
      for (auto i : survivors) sols.push_back(merged[i].solution);
      std::vector<double> crowding = crowding_distances_pool(sols, objective_mode);
      std::vector<std::size_t> order(survivors.size());
      for (std::size_t k = 0; k < order.size(); ++k) order[k] = k;
      std::stable_sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) {
        double ca = -crowding[a], cb = -crowding[b];
        if (ca != cb) return ca < cb;
        return repr_key(sols[a]) < repr_key(sols[b]);
      });
      std::vector<std::size_t> top;
      for (int k = 0; k < capacity; ++k) top.push_back(survivors[order[k]]);
      survivors = std::move(top);
    }
  }
  {
    ScopedTimer t(profile->pool_bookkeeping_seconds);
    for (auto i : survivors)
      if (!existing.count(merged[i].solution.key)) ++entries;
    age_discards += aged_out;
    this->dominance_discards += dominance_discards;
    this->capacity_discards += capacity_discards;
    for (const auto& kv : existing)
      if (front_keys.count(kv.first)) ++front_transfers;
    discards += aged_out + dominance_discards + capacity_discards;
    std::vector<PoolMember> next;
    next.reserve(survivors.size());
    for (auto i : survivors) next.push_back(merged[i]);
    members = std::move(next);
    sync();
  }
}

void ParetoPool::set_expansion_result(const Solution& solution, bool improved) {
  for (auto& m : members)
    if (m.solution.key == solution.key) {
      m.age = improved ? 0 : m.age + 1;
      break;
    }
  std::size_t before = members.size();
  members.erase(std::remove_if(members.begin(), members.end(),
                               [&](const PoolMember& m) { return !(m.age <= max_age); }),
                members.end());
  long long removed = static_cast<long long>(before - members.size());
  age_discards += removed;
  discards += removed;
  sync();
}

PoolDiagnostics ParetoPool::diagnostics() const {
  PoolDiagnostics d;
  std::string text = "(";
  for (std::size_t i = 0; i < members.size(); ++i) {
    if (i) text += ", ";
    PoolVector v = pool_vector(members[i].solution, objective_mode);
    text += "(" + repr_key(members[i].solution) + ", " + repr_float_tuple(v.data(), 3) + ", " +
            std::to_string(members[i].age) + ")";
    d.objective_vectors.push_back(v);
    d.ages.push_back(members[i].age);
  }
  if (members.size() == 1) text += ",";
  text += ")";
  d.size = static_cast<long long>(members.size());
  d.fingerprint = sha256_hex(text);
  d.entries = entries;
  d.discards = discards;
  d.age_discards = age_discards;
  d.dominance_discards = dominance_discards;
  d.capacity_discards = capacity_discards;
  d.front_transfers = front_transfers;
  return d;
}

Json PoolDiagnostics::to_json() const {
  Json o = Json::object();
  o.set("size", size);
  o.set("fingerprint", fingerprint);
  Json vs = Json::array();
  for (const auto& v : objective_vectors) {
    Json t = Json::array();
    for (double x : v) t.push_back(x);
    vs.push_back(std::move(t));
  }
  o.set("objective_vectors", std::move(vs));
  o.set("entries", entries);
  o.set("discards", discards);
  o.set("age_discards", age_discards);
  o.set("dominance_discards", dominance_discards);
  o.set("capacity_discards", capacity_discards);
  o.set("front_transfers", front_transfers);
  Json ag = Json::array();
  for (auto a : ages) ag.push_back(a);
  o.set("ages", std::move(ag));
  return o;
}

Json SourceStats::to_json() const {
  Json o = Json::object();
  o.set("attempts", attempts);
  o.set("improvements", improvements);
  o.set("hypervolume_gain", hypervolume_gain);
  o.set("evaluations", evaluations);
  return o;
}

// ------------------------------------------------------------- Archive
Archive::Archive(const Config& config, PyRandom& rng_, SearchProfile* profile_)
    : profile(profile_ ? profile_ : &own_profile_),
      rng(&rng_),
      pool_enabled(config.pool_enabled),
      pool_selection_enabled(config.pool_enabled),
      elite_selection_probability(config.elite_selection_probability),
      pool_selection_probability(config.pool_selection_probability),
      elite_cooldown_after(config.elite_cooldown_after),
      elite_cooldown_iterations(config.elite_cooldown_iterations),
      tolerance(config.numerical_tolerance),
      epsilon(config.archive_size, config.eps_reward, config.eps_time),
      pareto_pool(config.dominated_archive_size, config.pool_max_age, profile, config.objective_mode) {
  selection_source_stats = {std::make_pair(std::string("elite"), SourceStats{}),
                            std::make_pair(std::string("front"), SourceStats{}),
                            std::make_pair(std::string("pool"), SourceStats{})};
}

SourceStats& Archive::stats(const std::string& source) {
  for (auto& kv : selection_source_stats)
    if (kv.first == source) return kv.second;
  throw std::out_of_range("KeyError: " + source);
}

bool Archive::add(const Solution& solution) {
  repr_cache_trim();
  last_addition = LastAddition{};
  if (!solution.evaluation || !solution.evaluation->valid) return false;
  bool retained = false;
  std::vector<Solution> displaced;
  {
    ScopedTimer t(profile->front_update_seconds);
    std::vector<Solution> previous_front = front();
    bool dominated = false;
    if (communication_feasible(solution)) {
      for (const auto& inc : previous_front)
        if (inc.dominates(solution)) { dominated = true; break; }
    }
    if (communication_feasible(solution) && !dominated) {
      std::vector<Solution> survivors;
      for (const auto& inc : previous_front)
        if (!solution.dominates(inc)) survivors.push_back(inc);
      epsilon.front = std::move(survivors);
      epsilon.alternatives.clear();
      retained = epsilon.add(solution);
      std::unordered_set<std::string> front_keys;
      for (const auto& it : epsilon.front) front_keys.insert(it.key);
      for (const auto& it : previous_front)
        if (!front_keys.count(it.key)) displaced.push_back(it);
    }
  }
  {
    ScopedTimer t(profile->pool_update_seconds);
    std::vector<Solution> pool_candidates = displaced;
    if (!retained) pool_candidates.push_back(solution);
    std::unordered_set<std::string> before_pool;
    for (const auto& m : pareto_pool.members) before_pool.insert(m.solution.key);
    if (pool_enabled) pareto_pool.update(pool_candidates, front());
    bool in_after = false;
    for (const auto& m : pareto_pool.members)
      if (m.solution.key == solution.key) { in_after = true; break; }
    last_addition.front = retained;
    last_addition.pool = in_after && !before_pool.count(solution.key);
    last_addition.displaced = static_cast<long long>(displaced.size());
  }
  return retained;
}

Solution Archive::select(long long iteration) {
  repr_cache_trim();
  bool elite_enabled = elite_cooldown_remaining == 0;
  if (elite_cooldown_remaining) --elite_cooldown_remaining;
  Probabilities probabilities = adaptive_probabilities(elite_enabled);
  std::pair<Solution, SelectionRecord> chosen;
  {
    ScopedTimer t(profile->base_selection_seconds);
    chosen = select_base(front(), pool(), *rng, pool_selection_enabled, probabilities.elite,
                         probabilities.pool, elite_enabled, pareto_pool.objective_mode);
  }
  {
    ScopedTimer t(profile->recording_seconds);
    chosen.second.iteration = iteration + 1;
    if (!keep_selection_history) selection_history.clear();
    selection_history.push_back(std::move(chosen.second));
  }
  return std::move(chosen.first);
}

Archive::Probabilities Archive::adaptive_probabilities(bool elite_enabled) {
  double c_elite = (elite_enabled && !front().empty()) ? elite_selection_probability : 0.0;
  double c_pool = (pool_selection_enabled && !pool().empty()) ? pool_selection_probability : 0.0;
  double c_front = py_max2(0.0, 1.0 - c_elite - c_pool);
  const char* names[3] = {"elite", "pool", "front"};
  double configured[3] = {c_elite, c_pool, c_front};
  double weights[3];
  for (int i = 0; i < 3; ++i) {
    SourceStats& st = stats(names[i]);
    double success = static_cast<double>(st.improvements + 1) / static_cast<double>(st.attempts + 2);
    weights[i] = configured[i] * (0.25 + success);
  }
  double total = py_sum(weights, 3);
  double out[3];
  for (int i = 0; i < 3; ++i) out[i] = total != 0.0 ? weights[i] / total : configured[i];
  return {out[0], out[1], out[2]};
}

void Archive::mark_expansion(const Solution& solution, bool improved) {
  ScopedTimer t(profile->pool_maintenance_seconds);
  pareto_pool.set_expansion_result(solution, improved);
  if (selection_history.empty()) return;
  SelectionRecord& record = selection_history.back();
  record.improved = improved;
  const std::string source = source_name(record.source);
  SourceStats& st = stats(source);
  st.attempts += 1;
  st.improvements += improved ? 1 : 0;
  st.hypervolume_gain += record.has(SelectionRecord::HasExecution) ? record.hypervolume_gain : 0.0;
  st.evaluations += record.has(SelectionRecord::HasExecution) ? record.exact_evaluations_spent : 0;
  record.source_stats = SourceStatsRow{st.attempts, st.improvements, st.hypervolume_gain, st.evaluations};
  if (source == "elite") {
    elite_failures = improved ? 0 : elite_failures + 1;
    if (elite_failures >= elite_cooldown_after) {
      elite_failures = 0;
      elite_cooldown_remaining = elite_cooldown_iterations;
    }
  }
  record.elite_failures = elite_failures;
  record.elite_cooldown_remaining = elite_cooldown_remaining;
  record.flags |= SelectionRecord::HasExpansion;
}

}  // namespace top_icc
