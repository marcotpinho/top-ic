#include "communication.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <map>
#include <tuple>

#include "contact_index.hpp"
#include "contacts.hpp"

namespace top_icc {
namespace {

double pairwise_sum(const double* a, std::size_t n) {
  if (n < 8) {
    double res = 0.0;
    for (std::size_t i = 0; i < n; ++i) res += a[i];
    return res;
  }
  if (n <= 128) {
    double r[8];
    for (int j = 0; j < 8; ++j) r[j] = a[j];
    std::size_t i;
    for (i = 8; i < n - (n % 8); i += 8)
      for (int j = 0; j < 8; ++j) r[j] += a[i + j];
    double res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
    for (; i < n; ++i) res += a[i];
    return res;
  }
  std::size_t n2 = n / 2;
  n2 -= n2 % 8;
  return pairwise_sum(a, n2) + pairwise_sum(a + n2, n - n2);
}

}  // namespace

double np_sum(const double* a, std::size_t n) {
  if (n == 0) return 0.0;
  return 0.0 + pairwise_sum(a, n);
}

std::vector<std::vector<int>> components(int num_agents, const std::vector<std::pair<int, int>>& edges) {
  std::vector<int> parent(static_cast<std::size_t>(num_agents));
  for (int i = 0; i < num_agents; ++i) parent[static_cast<std::size_t>(i)] = i;
  auto root = [&](int x) {
    while (parent[static_cast<std::size_t>(x)] != x) {
      parent[static_cast<std::size_t>(x)] = parent[static_cast<std::size_t>(parent[static_cast<std::size_t>(x)])];
      x = parent[static_cast<std::size_t>(x)];
    }
    return x;
  };
  for (const auto& [m, n] : edges) {
    int a = root(m), b = root(n);
    if (a != b) parent[static_cast<std::size_t>(b)] = a;
  }
  std::vector<std::vector<int>> groups;
  std::vector<int> group_of(static_cast<std::size_t>(num_agents), -1);
  for (int m = 0; m < num_agents; ++m) {
    int r = root(m);
    if (group_of[static_cast<std::size_t>(r)] < 0) {
      group_of[static_cast<std::size_t>(r)] = static_cast<int>(groups.size());
      groups.emplace_back();
    }
    groups[static_cast<std::size_t>(group_of[static_cast<std::size_t>(r)])].push_back(m);
  }
  return groups;
}

namespace {

void fill_diagonal(std::vector<double>& clock, int n, double time) {
  for (int i = 0; i < n; ++i) clock[static_cast<std::size_t>(i) * n + i] = time;
}

void group_max(std::vector<double>& clock, int n, const std::vector<int>& group) {
  if (group.size() < 2) return;
  std::vector<double> best(static_cast<std::size_t>(n));
  for (int c = 0; c < n; ++c) {
    double m = clock[static_cast<std::size_t>(group[0]) * n + c];
    for (std::size_t k = 1; k < group.size(); ++k) {
      double v = clock[static_cast<std::size_t>(group[k]) * n + c];
      if (v > m) m = v;
    }
    best[static_cast<std::size_t>(c)] = m;
  }
  for (int g : group)
    for (int c = 0; c < n; ++c) clock[static_cast<std::size_t>(g) * n + c] = best[static_cast<std::size_t>(c)];
}

}  // namespace

void propagate(std::vector<double>& clock, int num_agents, double time,
               const std::vector<std::pair<int, int>>& edges) {
  fill_diagonal(clock, num_agents, time);
  for (const auto& group : components(num_agents, edges)) group_max(clock, num_agents, group);
}

void update_information(std::vector<double>& clock, int num_agents, double time,
                        const std::vector<std::pair<int, int>>& edges,
                        const std::string& relay_policy) {
  fill_diagonal(clock, num_agents, time);
  const std::size_t n = static_cast<std::size_t>(num_agents);
  if (relay_policy == "full") {
    for (const auto& group : components(num_agents, edges)) group_max(clock, num_agents, group);
  } else if (relay_policy == "direct") {
    for (const auto& [first, second] : edges) {
      clock[static_cast<std::size_t>(first) * n + static_cast<std::size_t>(second)] = time;
      clock[static_cast<std::size_t>(second) * n + static_cast<std::size_t>(first)] = time;
    }
  } else {
    for (const auto& group : components(num_agents, edges))
      for (int a : group)
        for (int b : group) clock[static_cast<std::size_t>(a) * n + static_cast<std::size_t>(b)] = time;
  }
}

CommunicationResult sweep(int num_agents, double horizon, const std::vector<ContactRecord>& records,
                          std::optional<double> recurrence_bound, const std::string& relay_policy,
                          bool track_indirect_updates) {
  if (num_agents < 1 || horizon < 0) throw ValueError("Invalid mission dimensions");
  if (relay_policy != "direct" && relay_policy != "simultaneous" && relay_policy != "full")
    throw ValueError("Unknown relay policy");
  struct Link {
    int m, n;
    double s, e;
  };
  std::vector<Link> links;
  for (const auto& record : records)
    for (const auto& [s, e] : record.effective)
      links.push_back({record.agents.first, record.agents.second, s, e});
  for (const auto& l : links)
    if (!(0 <= l.m && l.m < l.n && l.n < num_agents && 0 <= l.s && l.s <= l.e && l.e <= horizon))
      throw ValueError("Invalid effective link");
  std::vector<double> breakpoints{0.0, horizon};
  for (const auto& l : links) {
    breakpoints.push_back(l.s);
    breakpoints.push_back(l.e);
  }
  std::stable_sort(breakpoints.begin(), breakpoints.end());
  breakpoints.erase(std::unique(breakpoints.begin(), breakpoints.end()), breakpoints.end());

  const std::size_t N = static_cast<std::size_t>(num_agents);
  std::vector<double> clock(N * N, 0.0);
  CommunicationResult result;
  double delta = 0.0;
  std::optional<Bottleneck> bottleneck;
  std::vector<double> pair_peaks(N * N, 0.0);
  double excess = 0.0;
  std::vector<double> previous_ages(N * N, 0.0);
  std::vector<double> ages(N * N, 0.0);
  std::vector<IndirectUpdate> indirect_updates;
  const double neg_inf = -std::numeric_limits<double>::infinity();

  auto apply_update = [&](double time, const char* phase, const std::vector<std::pair<int, int>>& edges) {
    bool track = track_indirect_updates && relay_policy == "full";
    std::vector<double> before;
    if (track) before = clock;
    update_information(clock, num_agents, time, edges, relay_policy);
    if (!track) return;
    std::set<std::pair<int, int>> direct_edges;
    for (const auto& [a, b] : edges) direct_edges.insert({std::min(a, b), std::max(a, b)});
    std::vector<std::vector<int>> adjacency(N);
    for (const auto& [a, b] : direct_edges) {
      adjacency[static_cast<std::size_t>(a)].push_back(b);
      adjacency[static_cast<std::size_t>(b)].push_back(a);
    }
    std::vector<int> membership(N, -1);
    int gi = 0;
    for (const auto& group : components(num_agents, edges)) {
      for (int agent : group) membership[static_cast<std::size_t>(agent)] = gi;
      ++gi;
    }
    for (int receiver = 0; receiver < num_agents; ++receiver)
      for (int source = 0; source < num_agents; ++source) {
        std::size_t k = static_cast<std::size_t>(receiver) * N + static_cast<std::size_t>(source);
        if (!(std::fabs(clock[k] - before[k]) > 1e-12)) continue;
        if (receiver == source ||
            direct_edges.count({std::min(receiver, source), std::max(receiver, source)}))
          continue;
        bool simultaneous = membership[static_cast<std::size_t>(receiver)] == membership[static_cast<std::size_t>(source)];
        std::optional<int> hops;
        if (simultaneous) {
          std::map<int, int> distances{{receiver, 0}};
          std::vector<int> queue{receiver};
          std::size_t head = 0;
          while (head < queue.size() && !distances.count(source)) {
            int node = queue[head++];
            for (int other : adjacency[static_cast<std::size_t>(node)])
              if (!distances.count(other)) {
                distances[other] = distances[node] + 1;
                queue.push_back(other);
              }
          }
          auto it = distances.find(source);
          if (it != distances.end()) hops = it->second;
        }
        indirect_updates.push_back(IndirectUpdate{time, phase, simultaneous ? "simultaneous" : "temporal",
                                                  source, receiver, hops});
      }
  };

  auto age = [&](double time, const char* phase) -> double {
    if (num_agents == 1) return 0.0;
    double value = neg_inf;
    std::size_t arg = 0;
    for (std::size_t r = 0; r < N; ++r)
      for (std::size_t c = 0; c < N; ++c) {
        std::size_t k = r * N + c;
        double a = r == c ? neg_inf : time - clock[k];
        ages[k] = a;
        if (a > value) {
          value = a;
          arg = k;
        }
        double w = r == c ? 0.0 : a;
        if (pair_peaks[k] >= w) {
        } else {
          pair_peaks[k] = w;
        }
      }
    if (value > delta) {
      delta = value;
      bottleneck = Bottleneck{static_cast<int>(arg % N), static_cast<int>(arg / N), time, phase};
    }
    return value;
  };

  double previous = 0.0;
  std::vector<double> start_v, end_v, both_terms, rising_terms, falling_terms;
  for (double t : breakpoints) {
    if (t > previous) {
      double middle = (previous + t) / 2;
      std::vector<std::pair<int, int>> edges;
      for (const auto& l : links)
        if (l.s < middle && middle < l.e) edges.emplace_back(l.m, l.n);
      apply_update(t, "open_interval", edges);
    }
    std::vector<double> left_ages(N * N, 0.0);
    for (std::size_t r = 0; r < N; ++r)
      for (std::size_t c = 0; c < N; ++c)
        if (r != c) left_ages[r * N + c] = t - clock[r * N + c];
    if (recurrence_bound && t > previous) {
      const double rb = *recurrence_bound;
      double duration = t - previous;
      both_terms.clear();
      rising_terms.clear();
      falling_terms.clear();
      for (std::size_t r = 0; r < N; ++r)
        for (std::size_t c = 0; c < N; ++c) {
          if (r == c) continue;
          double s = previous_ages[r * N + c] - rb;
          double e = left_ages[r * N + c] - rb;
          if (s > 0 && e > 0) both_terms.push_back((s + e) * duration / 2);
          else if (s <= 0 && e > 0) rising_terms.push_back(e * e * duration / (2 * (e - s)));
          else if (s > 0 && e <= 0) falling_terms.push_back(s * s * duration / (2 * (s - e)));
        }
      excess += np_sum(both_terms.data(), both_terms.size());
      excess += np_sum(rising_terms.data(), rising_terms.size());
      excess += np_sum(falling_terms.data(), falling_terms.size());
    }
    double left = age(t, "left");
    std::vector<std::pair<int, int>> active_all;
    for (const auto& l : links)
      if (l.s <= t && t <= l.e) active_all.emplace_back(l.m, l.n);
    apply_update(t, "event", active_all);
    double exact = age(t, "event");
    result.history.emplace_back(t, left, exact);
    std::vector<std::pair<int, int>> active = active_all;
    std::sort(active.begin(), active.end());
    ClockCheckpoint cp;
    cp.time = t;
    cp.clock.assign(N, std::vector<double>(N));
    for (std::size_t r = 0; r < N; ++r)
      for (std::size_t c = 0; c < N; ++c) cp.clock[r][c] = clock[r * N + c];
    cp.active_edges = std::move(active);
    result.checkpoints.push_back(std::move(cp));
    previous = t;
    for (std::size_t r = 0; r < N; ++r)
      for (std::size_t c = 0; c < N; ++c)
        previous_ages[r * N + c] = r == c ? 0.0 : t - clock[r * N + c];
  }
  result.peak_staleness = delta;
  result.contacts = records;
  result.final_clock.assign(N, std::vector<double>(N));
  result.pair_peaks.assign(N, std::vector<double>(N));
  for (std::size_t r = 0; r < N; ++r)
    for (std::size_t c = 0; c < N; ++c) {
      result.final_clock[r][c] = clock[r * N + c];
      result.pair_peaks[r][c] = pair_peaks[r * N + c];
    }
  result.bottleneck = bottleneck;
  result.integrated_excess = excess;
  result.index = build_contact_index(records, num_agents);
  result.relay_policy = relay_policy;
  if (track_indirect_updates) {
    std::stable_sort(indirect_updates.begin(), indirect_updates.end(),
                     [](const IndirectUpdate& a, const IndirectUpdate& b) {
                       return std::tie(a.time, a.phase, a.kind, a.source, a.receiver) <
                              std::tie(b.time, b.phase, b.kind, b.source, b.receiver);
                     });
    result.indirect_clock_updates = std::move(indirect_updates);
  }
  return result;
}

CommunicationResult evaluate_communication(
    const std::vector<TrajectoryPtr>& trajectories, double rssi_threshold,
    std::optional<double> recurrence_bound, const std::string& relay_policy,
    const CommunicationResult* parent_communication, const std::set<int>* reusable_agents,
    std::optional<double> parent_horizon, Counter* metrics,
    const std::vector<TimingImpact>& timing_impacts) {
  double horizon = trajectories.at(0)->completion_time;
  for (const auto& t : trajectories)
    if (t->completion_time > horizon) horizon = t->completion_time;
  std::vector<ContactRecord> records;
  static const std::set<int> kNone;
  const std::set<int>& reusable = reusable_agents ? *reusable_agents : kNone;
  std::map<std::pair<int, int>, const ContactRecord*> previous;
  if (parent_communication)
    for (const auto& record : parent_communication->contacts) previous[record.agents] = &record;
  std::map<int, double> cutoffs;
  for (const auto& impact : timing_impacts) cutoffs[impact.agent] = impact.first_changed_time;
  const int count = static_cast<int>(trajectories.size());
  for (int m = 0; m < count; ++m)
    for (int n = m + 1; n < count; ++n) {
      auto it = previous.find({m, n});
      const ContactRecord* old = it == previous.end() ? nullptr : it->second;
      if (reusable.count(m) && reusable.count(n) && old && parent_horizon && *parent_horizon == horizon) {
        records.push_back(*old);
        if (metrics) metrics->inc("pairs_reused");
      } else if (old && parent_horizon) {
        double cutoff = horizon;
        if (*parent_horizon < cutoff) cutoff = *parent_horizon;
        for (int agent : {m, n}) {
          if (reusable.count(agent)) continue;
          auto ci = cutoffs.find(agent);
          double a = ci == cutoffs.end() ? 0.0 : ci->second;
          if (a < cutoff) cutoff = a;
        }
        std::vector<Interval> combined;
        std::size_t prefix_count = 0;
        for (const auto& [start, end] : old->effective)
          if (start <= cutoff) {
            combined.emplace_back(start, cutoff < end ? cutoff : end);
            ++prefix_count;
          }
        auto suffix = pair_contacts_suffix(*trajectories[static_cast<std::size_t>(m)],
                                           *trajectories[static_cast<std::size_t>(n)], horizon,
                                           rssi_threshold, cutoff);
        combined.insert(combined.end(), suffix.begin(), suffix.end());
        combined = merge_intervals(std::move(combined));
        records.push_back(ContactRecord{{m, n}, combined, combined});
        if (metrics) {
          if (prefix_count) {
            metrics->inc("pairs_partially_rebuilt");
            metrics->inc("contact_prefix_intervals_reused", static_cast<long long>(prefix_count));
          } else {
            metrics->inc("pairs_rebuilt");
          }
        }
      } else {
        auto raw = pair_contacts(*trajectories[static_cast<std::size_t>(m)],
                                 *trajectories[static_cast<std::size_t>(n)], horizon, rssi_threshold);
        records.push_back(ContactRecord{{m, n}, raw, raw});
        if (metrics) metrics->inc("pairs_rebuilt");
      }
    }
  return sweep(count, horizon, records, recurrence_bound, relay_policy);
}

}  // namespace top_icc
