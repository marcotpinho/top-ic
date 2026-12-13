#include "shaking.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <optional>
#include <string>
#include <tuple>
#include <unordered_set>

#include "neighborhoods.hpp"

namespace topcc {

namespace {

using Item = std::pair<int, int>;  // (agent, visit_index)

std::vector<Item> task_positions(const Solution& solution) {
  std::vector<Item> out;
  const Routes& routes = solution.r();
  for (int agent = 0; agent < static_cast<int>(routes.size()); ++agent)
    for (int vi = 1; vi < static_cast<int>(routes[agent].size()) - 1; ++vi)
      if (routes[agent][vi].kind == Kind::Task) out.emplace_back(agent, vi);
  return out;
}

long long removal_count(long long total, PyRandom& rng, int strength) {
  static const double bounds[3][2] = {{0.1, 0.15}, {0.2, 0.3}, {0.3, 0.4}};
  const double* b = bounds[std::min(3, std::max(1, strength)) - 1];
  double fraction = rng.uniform(b[0], b[1]);
  long long ceiled = static_cast<long long>(std::ceil(static_cast<double>(total) * fraction));
  return std::min(total, std::max(1LL, ceiled));
}

double visit_time(const Solution& solution, const Item& item) {
  if (!solution.evaluation || solution.evaluation->visit_times.empty()) return static_cast<double>(item.second);
  return solution.evaluation->visit_times.at(item.first).at(item.second).first;
}

const Visit& visit_at(const Solution& solution, const Item& item) { return solution.r()[item.first][item.second]; }

double dist_to(const Solution& solution, const Item& item, const Vec2& point) {
  const Vec2& p = visit_at(solution, item).position;
  return py_hypot(p[0] - point[0], p[1] - point[1]);
}

// sorted(items, key=...) with precomputed keys; stable.
template <class Key>
std::vector<Item> stable_sorted(const std::vector<Item>& items, const std::vector<Key>& keys) {
  std::vector<std::size_t> order(items.size());
  for (std::size_t i = 0; i < order.size(); ++i) order[i] = i;
  std::stable_sort(order.begin(), order.end(), [&](std::size_t a, std::size_t b) { return keys[a] < keys[b]; });
  std::vector<Item> out;
  out.reserve(items.size());
  for (auto i : order) out.push_back(items[i]);
  return out;
}

std::vector<Item> take(std::vector<Item> v, long long count) {
  if (static_cast<long long>(v.size()) > count) v.resize(static_cast<std::size_t>(count));
  return v;
}

std::vector<Item> route_positions(const Solution&, const std::vector<Item>& occupied, long long count,
                                  PyRandom& rng) {
  std::vector<int> agents;
  for (const auto& it : occupied) agents.push_back(it.first);
  std::sort(agents.begin(), agents.end());
  agents.erase(std::unique(agents.begin(), agents.end()), agents.end());
  int agent = rng.choice(agents);
  std::vector<Item> candidates;
  for (const auto& it : occupied)
    if (it.first == agent) candidates.push_back(it);
  rng.shuffle(candidates);
  if (static_cast<long long>(candidates.size()) < count) {
    std::vector<Item> remainder;
    for (const auto& it : occupied)
      if (it.first != agent) remainder.push_back(it);
    rng.shuffle(remainder);
    candidates.insert(candidates.end(), remainder.begin(), remainder.end());
  }
  return take(std::move(candidates), count);
}

std::vector<Item> region_sequences(const Solution& solution, const std::vector<Item>& occupied, long long count,
                                   PyRandom& rng) {
  Item anchor = rng.choice(occupied);
  Vec2 point = visit_at(solution, anchor).position;
  std::vector<Item> selected;
  for (int agent = 0; agent < static_cast<int>(solution.r().size()); ++agent) {
    std::vector<Item> route_items;
    for (const auto& it : occupied)
      if (it.first == agent) route_items.push_back(it);
    std::vector<double> keys;
    for (const auto& it : route_items) keys.push_back(dist_to(solution, it, point));
    route_items = stable_sorted(route_items, keys);
    if (!route_items.empty()) {
      int center = route_items[0].second;
      std::vector<int> k2;
      for (const auto& it : route_items) k2.push_back(std::abs(it.second - center));
      auto by_center = take(stable_sorted(route_items, k2), 2);
      selected.insert(selected.end(), by_center.begin(), by_center.end());
    }
  }
  std::vector<std::pair<long long, long long>> raw;
  for (const auto& it : selected) raw.emplace_back(it.first, it.second);
  std::vector<Item> uniq;
  for (const auto& [a, b] : py_set_order(raw)) uniq.emplace_back(static_cast<int>(a), static_cast<int>(b));
  std::vector<double> keys;
  for (const auto& it : uniq) keys.push_back(dist_to(solution, it, point));
  return take(stable_sorted(uniq, keys), count);
}

std::vector<Item> related_positions(const Solution& solution, const std::vector<Item>& occupied, long long count,
                                    PyRandom& rng) {
  Item anchor = rng.choice(occupied);
  const Visit& anchor_visit = visit_at(solution, anchor);
  double anchor_time = visit_time(solution, anchor);
  double spatial = 0.0;
  bool first = true;
  for (const auto& it : occupied) {
    double d = dist_to(solution, it, anchor_visit.position);
    if (first || d > spatial) spatial = d;
    first = false;
  }
  if (spatial == 0.0) spatial = 1.0;
  double tscale = 0.0;
  first = true;
  for (const auto& it : occupied) {
    double d = std::fabs(visit_time(solution, it) - anchor_time);
    if (first || d > tscale) tscale = d;
    first = false;
  }
  if (tscale == 0.0) tscale = 1.0;
  std::vector<double> keys;
  for (const auto& it : occupied)
    keys.push_back(dist_to(solution, it, anchor_visit.position) / spatial +
                   std::fabs(visit_time(solution, it) - anchor_time) / tscale);
  return take(stable_sorted(occupied, keys), count);
}

std::pair<Solution, std::vector<Visit>> ruin(const Solution& solution, PyRandom& rng, int strength) {
  auto occupied = task_positions(solution);
  if (occupied.empty()) return {solution, {}};
  long long count = removal_count(static_cast<long long>(occupied.size()), rng, strength);
  std::size_t mode = rng.randrange(3);  // rng.choice(RUIN_MODES)
  std::vector<Item> selected;
  if (mode == 0) selected = route_positions(solution, occupied, count, rng);
  else if (mode == 1) selected = region_sequences(solution, occupied, count, rng);
  else selected = related_positions(solution, occupied, count, rng);
  Routes routes = solution.r();
  std::vector<Visit> removed;
  for (const auto& it : selected) removed.push_back(routes[it.first][it.second]);
  std::vector<Item> order = selected;
  std::sort(order.begin(), order.end(), std::greater<Item>());
  for (const auto& it : order) routes[it.first].erase(routes[it.first].begin() + it.second);
  return {nb_normalize(std::move(routes)), std::move(removed)};
}

double detour(const Route& route, int index, const Vec2& point) {
  const Vec2& before = route[index - 1].position;
  const Vec2& after = route[index].position;
  return py_hypot(before[0] - point[0], before[1] - point[1]) + py_hypot(point[0] - after[0], point[1] - after[1]) -
         py_hypot(before[0] - after[0], before[1] - after[1]);
}

struct Option {
  double cost;
  int agent, index;
  bool operator<(const Option& o) const { return std::tie(cost, agent, index) < std::tie(o.cost, o.agent, o.index); }
};

Solution recreate(const Solution& solution, const std::vector<Visit>& removed, const Config& config, PyRandom& rng) {
  Solution rebuilt = solution;
  // dict {task_id: visit}: insertion order of first occurrence, value of last.
  std::vector<std::pair<std::string, Visit>> unique;
  for (const auto& v : removed) {
    auto it = std::find_if(unique.begin(), unique.end(), [&](const auto& kv) { return kv.first == v.task_id; });
    if (it == unique.end()) unique.emplace_back(v.task_id, v);
    else it->second = v;
  }
  while (!unique.empty()) {
    std::unordered_set<std::string> present;
    for (const auto& route : rebuilt.r())
      for (const auto& v : route)
        if (v.kind == Kind::Task) present.insert(v.task_id);
    std::vector<std::pair<std::size_t, std::vector<Option>>> options_by_task;  // index into `unique`
    for (std::size_t u = 0; u < unique.size(); ++u) {
      if (present.count(unique[u].first)) continue;
      const Vec2& position = unique[u].second.position;
      std::vector<Option> options;
      for (int agent = 0; agent < static_cast<int>(rebuilt.r().size()); ++agent) {
        const Route& route = rebuilt.r()[agent];
        for (int index = 1; index < static_cast<int>(route.size()); ++index) {
          double cost = detour(route, index, position);
          cost += rng.random() * config.recreate_noise_scale;
          options.push_back({cost, agent, index});
        }
      }
      std::sort(options.begin(), options.end());
      options_by_task.emplace_back(u, std::move(options));
    }
    if (options_by_task.empty()) break;
    std::size_t best = 0;
    double best_key = 0.0;
    for (std::size_t k = 0; k < options_by_task.size(); ++k) {
      const auto& opts = options_by_task[k].second;
      double key = opts.size() > 1 ? opts.at(1).cost - opts.at(0).cost : std::numeric_limits<double>::infinity();
      if (k == 0 || key > best_key) {
        best = k;
        best_key = key;
      }
    }
    const Option& chosen = options_by_task[best].second.at(0);
    std::size_t u = options_by_task[best].first;
    Visit visit = unique[u].second;
    unique.erase(unique.begin() + static_cast<std::ptrdiff_t>(u));
    Routes routes = rebuilt.r();
    visit.id = nb_fresh_id(rebuilt, "recreate");
    visit.velocity = routes[chosen.agent][0].velocity;
    visit.validate();
    routes[chosen.agent].insert(routes[chosen.agent].begin() + chosen.index, std::move(visit));
    rebuilt = nb_normalize(std::move(routes));
  }
  return rebuilt;
}

// CPython 3.12 hash((a, b)) for non-negative ints.
std::uint64_t tuple_hash2(long long a, long long b) {
  constexpr std::uint64_t P1 = 11400714785074694791ULL, P2 = 14029467366897019727ULL, P5 = 2870177450012600261ULL;
  std::uint64_t acc = P5;
  for (std::uint64_t lane : {static_cast<std::uint64_t>(a), static_cast<std::uint64_t>(b)}) {
    acc += lane * P2;
    acc = (acc << 31) | (acc >> 33);
    acc *= P1;
  }
  acc += 2ULL ^ (P5 ^ 3527539ULL);
  if (acc == static_cast<std::uint64_t>(-1)) return 1546275796ULL;
  return acc;
}

struct SlotOption {
  double detour;
  int agent, index;
  double left, right;
};

bool key_less(double d1, int a1, int i1, double d2, int a2, int i2) {
  if (d1 != d2) return d1 < d2;
  if (a1 != a2) return a1 < a2;
  return i1 < i2;
}

bool slot_less(const SlotOption& a, const SlotOption& b) {
  return key_less(a.detour, a.agent, a.index, b.detour, b.agent, b.index);
}

Solution recreate_problem(const Solution& solution, const Problem& problem, const Config& config, PyRandom& rng,
                          const std::unordered_set<std::string>& eligible) {
  static const std::vector<int> POLICIES = {0, 1, 2};  // shuffle, reward, regret2
  const int policy = POLICIES[rng.randrange(3)];
  Routes routes = solution.r();
  std::unordered_set<std::string> present;
  for (const auto& route : routes)
    for (const auto& v : route)
      if (v.kind == Kind::Task) present.insert(v.task_id);
  std::vector<const Task*> missing;
  for (const Task& task : problem.tasks)
    if (!present.count(task.id) && eligible.count(task.id)) missing.push_back(&task);
  if (policy == 0) {
    rng.shuffle(missing);
  } else if (policy == 1) {
    rng.shuffle(missing);
    std::stable_sort(missing.begin(), missing.end(),
                     [](const Task* a, const Task* b) { return a->reward > b->reward; });
  }

  FixedPointDistances& distances = problem.distances();
  std::map<std::pair<Vec2, Vec2>, double> dynamic_distances;

  auto edge_distance = [&](const Vec2& first, std::optional<int> first_index, const Vec2& second,
                           std::optional<int> second_index) {
    if (first_index && second_index) return distances.between(*first_index, *second_index);
    auto key = std::make_pair(first, second);
    auto it = dynamic_distances.find(key);
    if (it != dynamic_distances.end()) return it->second;
    double d = py_hypot(second[0] - first[0], second[1] - first[1]);
    dynamic_distances.emplace(key, d);
    return d;
  };

  std::vector<std::vector<std::optional<int>>> route_indices;
  for (const auto& route : routes) {
    route_indices.emplace_back();
    for (const auto& v : route) route_indices.back().push_back(distances.point_index(v));
  }
  std::vector<std::vector<double>> lengths;
  for (std::size_t a = 0; a < routes.size(); ++a) {
    lengths.emplace_back();
    for (std::size_t i = 0; i + 1 < routes[a].size(); ++i)
      lengths.back().push_back(
          edge_distance(routes[a][i].position, route_indices[a][i], routes[a][i + 1].position, route_indices[a][i + 1]));
  }
  std::vector<double> route_lengths;
  for (const auto& row : lengths) route_lengths.push_back(py_sum(row));
  std::unordered_set<std::string> used_ids;
  for (const auto& route : routes)
    for (const auto& v : route) used_ids.insert(v.id);
  long long next_id = 0;
  const double tolerance = config.budget_tolerance;
  const bool distance_budget = problem.budget_unit == "distance";
  const std::vector<double>& limits = problem.budget_limits();

  auto best_options = [&](const Task& task, std::size_t limit) {
    std::vector<SlotOption> best;
    const int task_index = distances.task_indices.at(task.id);
    const std::vector<double>* task_row = distances.row(task_index);
    std::vector<std::vector<double>> route_distances;
    for (std::size_t a = 0; a < routes.size(); ++a) {
      std::vector<double> vd;
      vd.reserve(routes[a].size());
      for (std::size_t k = 0; k < routes[a].size(); ++k) {
        if (task_row != nullptr && route_indices[a][k])
          vd.push_back((*task_row)[static_cast<std::size_t>(*route_indices[a][k])]);
        else
          vd.push_back(py_hypot(task.position[0] - routes[a][k].position[0],
                                task.position[1] - routes[a][k].position[1]));
      }
      route_distances.push_back(std::move(vd));
    }
    for (std::size_t a = 0; a < routes.size(); ++a) {
      const auto& vd = route_distances[a];
      const auto& edge_lengths = lengths[a];
      for (std::size_t index = 1; index < routes[a].size(); ++index) {
        double left = vd[index - 1];
        double right = vd[index];
        double detour = left + right - edge_lengths[index - 1];
        if (distance_budget && route_lengths[a] + detour > limits.at(a) + tolerance) continue;
        if (rng.random() < 0.01) continue;
        SlotOption option{detour, static_cast<int>(a), static_cast<int>(index), left, right};
        if (best.size() < limit) {
          best.push_back(option);
          std::stable_sort(best.begin(), best.end(), slot_less);
        } else if (key_less(detour, option.agent, option.index, best.back().detour, best.back().agent,
                            best.back().index)) {
          best.back() = option;
          std::stable_sort(best.begin(), best.end(), slot_less);
        }
      }
    }
    return best;
  };

  auto insert = [&](const Task& task, const SlotOption& option) {
    Route& route = routes[static_cast<std::size_t>(option.agent)];
    while (used_ids.count("recreate:" + std::to_string(next_id))) ++next_id;
    std::string visit_id = "recreate:" + std::to_string(next_id);
    used_ids.insert(visit_id);
    ++next_id;
    Visit visit;
    visit.id = visit_id;
    visit.kind = Kind::Task;
    visit.position = task.position;
    visit.velocity = route[static_cast<std::size_t>(option.index) - 1].velocity;
    visit.task_id = task.id;
    visit.has_task_id = true;
    visit.validate();
    const auto a = static_cast<std::size_t>(option.agent);
    const auto index = static_cast<std::size_t>(option.index);
    route.insert(route.begin() + static_cast<std::ptrdiff_t>(index), std::move(visit));
    route_indices[a].insert(route_indices[a].begin() + static_cast<std::ptrdiff_t>(index),
                            distances.task_indices.at(task.id));
    auto& row = lengths[a];
    row[index - 1] = option.left;
    row.insert(row.begin() + static_cast<std::ptrdiff_t>(index), option.right);
    route_lengths[a] += option.detour;
  };

  if (policy != 2) {
    for (const Task* task : missing) {
      auto options = best_options(*task, 1);
      if (!options.empty()) insert(*task, options[0]);
    }
  } else {
    struct Ranked {
      const Task* task;
      SlotOption option;
      bool has_regret;
      double regret;
    };
    while (!missing.empty()) {
      std::vector<Ranked> ranked;
      double fallback_regret = 0.0;
      for (const Task* task : missing) {
        auto options = best_options(*task, 2);
        if (options.empty()) continue;
        if (options.size() == 2) fallback_regret = std::max(fallback_regret, options[1].detour - options[0].detour);
        bool has = options.size() == 2;
        ranked.push_back({task, options[0], has, has ? options[1].detour - options[0].detour : 0.0});
      }
      if (ranked.empty()) break;
      std::size_t chosen = 0;
      double best1 = 0.0, best2 = 0.0;
      for (std::size_t k = 0; k < ranked.size(); ++k) {
        double k1 = ranked[k].has_regret ? ranked[k].regret : fallback_regret;
        double k2 = ranked[k].task->reward;
        if (k == 0 || k1 > best1 || (k1 == best1 && k2 > best2)) {
          chosen = k;
          best1 = k1;
          best2 = k2;
        }
      }
      const Task* task = ranked[chosen].task;
      SlotOption option = ranked[chosen].option;
      insert(*task, option);
      missing.erase(std::remove_if(missing.begin(), missing.end(), [&](const Task* t) { return t->id == task->id; }),
                    missing.end());
    }
  }
  return nb_normalize(std::move(routes));
}

}  // namespace

std::vector<std::pair<long long, long long>> py_set_order(const std::vector<std::pair<long long, long long>>& items) {
  struct Entry {
    bool used = false;
    std::uint64_t hash = 0;
    std::pair<long long, long long> key;
  };
  constexpr std::size_t LINEAR = 9;
  std::vector<Entry> table(8);
  std::size_t fill = 0;

  auto insert_clean = [](std::vector<Entry>& t, std::size_t mask, const Entry& e) {
    std::size_t perturb = static_cast<std::size_t>(e.hash);
    std::size_t i = static_cast<std::size_t>(e.hash) & mask;
    while (true) {
      std::size_t k = i;
      if (!t[k].used) { t[k] = e; return; }
      if (i + LINEAR <= mask) {
        for (std::size_t j = 0; j < LINEAR; ++j) {
          ++k;
          if (!t[k].used) { t[k] = e; return; }
        }
      }
      perturb >>= 5;
      i = (i * 5 + 1 + perturb) & mask;
    }
  };

  for (const auto& key : items) {
    std::uint64_t hash = tuple_hash2(key.first, key.second);
    std::size_t mask = table.size() - 1;
    std::size_t perturb = static_cast<std::size_t>(hash);
    std::size_t i = static_cast<std::size_t>(hash) & mask;
    bool done = false, present = false;
    while (!done) {
      std::size_t k = i;
      std::size_t probes = (i + LINEAR <= mask) ? LINEAR : 0;
      while (true) {
        if (!table[k].used) { done = true; break; }
        if (table[k].hash == hash && table[k].key == key) { present = true; done = true; break; }
        if (probes-- == 0) break;
        ++k;
      }
      if (done) { i = k; break; }
      perturb >>= 5;
      i = (i * 5 + 1 + perturb) & mask;
    }
    if (present) continue;
    table[i] = Entry{true, hash, key};
    ++fill;
    if (fill * 5 < mask * 3) continue;
    std::size_t newsize = 8;
    while (newsize <= fill * 4) newsize <<= 1;  // used == fill (no deletions); used > 50000 never occurs here
    std::vector<Entry> bigger(newsize);
    for (const auto& e : table)
      if (e.used) insert_clean(bigger, newsize - 1, e);
    table = std::move(bigger);
  }
  std::vector<std::pair<long long, long long>> out;
  for (const auto& e : table)
    if (e.used) out.push_back(e.key);
  return out;
}

Solution ruin_recreate(const Solution& solution, const Config& config, PyRandom& rng, int strength,
                       const Problem* problem) {
  auto [ruined, removed] = ruin(solution, rng, strength);
  if (problem != nullptr) {
    std::unordered_set<std::string> original;
    for (const auto& route : solution.r())
      for (const auto& v : route)
        if (v.kind == Kind::Task) original.insert(v.task_id);
    FixedPointDistances& distances = problem->distances();
    std::unordered_set<std::string> eligible = original;
    for (const auto& task_id : original)
      for (const auto& id : distances.neighbors(task_id, config.comm_range)) eligible.insert(id);
    return recreate_problem(ruined, *problem, config, rng, eligible);
  }
  return recreate(ruined, removed, config, rng);
}

}  // namespace topcc
