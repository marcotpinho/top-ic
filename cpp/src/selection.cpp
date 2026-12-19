#include "selection.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <unordered_map>

#include "types.hpp"

namespace top_icc {

// ---------------------------------------------------------------- SHA-256
namespace {
const std::uint32_t K256[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
inline std::uint32_t rotr(std::uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }
}  // namespace

std::string sha256_hex(const std::string& data) {
  std::uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
  std::string msg = data;
  std::uint64_t bits = std::uint64_t(data.size()) * 8;
  msg.push_back(char(0x80));
  while (msg.size() % 64 != 56) msg.push_back(0);
  for (int i = 7; i >= 0; --i) msg.push_back(char((bits >> (8 * i)) & 0xff));
  for (std::size_t off = 0; off < msg.size(); off += 64) {
    std::uint32_t w[64];
    for (int i = 0; i < 16; ++i) {
      const unsigned char* p = reinterpret_cast<const unsigned char*>(msg.data()) + off + 4 * i;
      w[i] = (std::uint32_t(p[0]) << 24) | (std::uint32_t(p[1]) << 16) | (std::uint32_t(p[2]) << 8) | p[3];
    }
    for (int i = 16; i < 64; ++i) {
      std::uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
      std::uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
      w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    std::uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];
    for (int i = 0; i < 64; ++i) {
      std::uint32_t S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      std::uint32_t ch = (e & f) ^ (~e & g);
      std::uint32_t t1 = hh + S1 + ch + K256[i] + w[i];
      std::uint32_t S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      std::uint32_t mj = (a & b) ^ (a & c) ^ (b & c);
      std::uint32_t t2 = S0 + mj;
      hh = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
  }
  static const char* hex = "0123456789abcdef";
  std::string out;
  for (int i = 0; i < 8; ++i)
    for (int s = 28; s >= 0; s -= 4) out.push_back(hex[(h[i] >> s) & 0xf]);
  return out;
}

// ---------------------------------------------------------------- repr(key)
namespace {
void repr_str(std::string& out, const std::string& s) {
  char quote = (s.find('\'') != std::string::npos && s.find('"') == std::string::npos) ? '"' : '\'';
  out.push_back(quote);
  for (unsigned char c : s) {
    if (c == static_cast<unsigned char>(quote) || c == '\\') { out.push_back('\\'); out.push_back(char(c)); }
    else if (c == '\n') out += "\\n";
    else if (c == '\r') out += "\\r";
    else if (c == '\t') out += "\\t";
    else if (c < 0x20 || c == 0x7f) {
      static const char* hex = "0123456789abcdef";
      out += "\\x"; out.push_back(hex[c >> 4]); out.push_back(hex[c & 15]);
    } else out.push_back(char(c));
  }
  out.push_back(quote);
}

void repr_vec(std::string& out, const Vec2& v) {
  out.push_back('(');
  out += format_double(v[0]);
  out += ", ";
  out += format_double(v[1]);
  out.push_back(')');
}

std::string build_repr(const Routes& routes) {
  std::string out = "(";
  for (std::size_t r = 0; r < routes.size(); ++r) {
    if (r) out += ", ";
    out.push_back('(');
    const Route& route = routes[r];
    for (std::size_t i = 0; i < route.size(); ++i) {
      if (i) out += ", ";
      const Visit& v = route[i];
      out += "('";
      out += kind_name(v.kind);
      out += "', ";
      repr_vec(out, v.position);
      out += ", ";
      repr_vec(out, v.velocity);
      out += ", ";
      if (v.has_task_id) repr_str(out, v.task_id);
      else out += "None";
      out.push_back(')');
    }
    if (route.size() == 1) out.push_back(',');
    out.push_back(')');
  }
  if (routes.size() == 1) out.push_back(',');
  out.push_back(')');
  return out;
}

struct ReprEntry {
  std::shared_ptr<const Routes> holder;
  std::string text;
};
std::unordered_map<const Routes*, ReprEntry>& repr_cache() {
  static std::unordered_map<const Routes*, ReprEntry> cache;
  return cache;
}
}  // namespace

const std::string& repr_key(const Solution& solution) {
  auto& cache = repr_cache();
  auto it = cache.find(solution.routes.get());
  if (it == cache.end())
    it = cache.emplace(solution.routes.get(), ReprEntry{solution.routes, build_repr(*solution.routes)}).first;
  return it->second.text;
}

void repr_cache_trim() {
  if (repr_cache().size() > 20000) repr_cache().clear();
}

// ---------------------------------------------------------------- vectors
PoolVector pool_vector(const Solution& solution, const std::string& objective_mode) {
  const Evaluation& ev = *solution.evaluation;
  double reward = ev.reward();
  return {ev.comm_violation, -reward, objective_mode == "reward_only" ? 0.0 : ev.objectives[1]};
}

namespace {
template <class Vec, class F>
std::vector<Solution> nondominated_impl(const std::vector<Solution>& source, F vector) {
  std::vector<Vec> points;
  points.reserve(source.size());
  for (const auto& s : source) points.push_back(vector(s));
  std::vector<Solution> out;
  for (std::size_t i = 0; i < source.size(); ++i) {
    bool dominated = false;
    for (std::size_t j = 0; j < source.size() && !dominated; ++j)
      if (vector_dominates(points[j], points[i]) && source[j].key != source[i].key) dominated = true;
    if (!dominated) out.push_back(source[i]);
  }
  return out;
}

Vec2 front_vector(const Solution& s) { return {s.evaluation->objectives[0], s.evaluation->objectives[1]}; }

std::vector<double> crowding_impl(const std::vector<Solution>& source, const std::vector<double>& flat, int dim) {
  const double inf = std::numeric_limits<double>::infinity();
  std::size_t n = source.size();
  if (n <= 2) return std::vector<double>(n, inf);
  std::vector<double> distances(n, 0.0);
  std::vector<std::size_t> ordered(n);
  for (int axis = 0; axis < dim; ++axis) {
    for (std::size_t i = 0; i < n; ++i) ordered[i] = i;
    auto val = [&](std::size_t i) { return flat[i * dim + axis]; };
    std::stable_sort(ordered.begin(), ordered.end(), [&](std::size_t a, std::size_t b) {
      double va = val(a), vb = val(b);
      if (va != vb) return va < vb;
      return repr_key(source[a]) < repr_key(source[b]);
    });
    double minimum = val(ordered[0]);
    double maximum = val(ordered[n - 1]);
    if (maximum == minimum) continue;
    distances[ordered[0]] = inf;
    distances[ordered[n - 1]] = inf;
    for (std::size_t index = 1; index + 1 < n; ++index) {
      if (distances[ordered[index]] == inf) continue;
      double previous = val(ordered[index - 1]);
      double following = val(ordered[index + 1]);
      distances[ordered[index]] += (following - previous) / (maximum - minimum);
    }
  }
  return distances;
}
}  // namespace

std::vector<Solution> nondominated_front(const std::vector<Solution>& source) {
  return nondominated_impl<Vec2>(source, front_vector);
}

std::vector<Solution> nondominated_pool(const std::vector<Solution>& source, const std::string& mode) {
  return nondominated_impl<PoolVector>(source, [&](const Solution& s) { return pool_vector(s, mode); });
}

std::vector<double> crowding_distances_front(const std::vector<Solution>& source) {
  std::vector<double> flat;
  flat.reserve(source.size() * 2);
  for (const auto& s : source) {
    flat.push_back(s.evaluation->objectives[0]);
    flat.push_back(s.evaluation->objectives[1]);
  }
  return crowding_impl(source, flat, 2);
}

std::vector<double> crowding_distances_pool(const std::vector<Solution>& source, const std::string& mode) {
  std::vector<double> flat;
  flat.reserve(source.size() * 3);
  for (const auto& s : source) {
    PoolVector v = pool_vector(s, mode);
    flat.insert(flat.end(), v.begin(), v.end());
  }
  return crowding_impl(source, flat, 3);
}

// ---------------------------------------------------------------- tournaments
bool stable_key_less(const Solution& a, const Solution& b, const std::string& mode) {
  PoolVector va = pool_vector(a, mode), vb = pool_vector(b, mode);
  for (int i = 0; i < 3; ++i)
    if (va[i] != vb[i]) return va[i] < vb[i];
  return repr_key(a) < repr_key(b);
}

namespace {
const Solution& min_stable(const Solution& first, const Solution& second, const std::string& mode) {
  return stable_key_less(second, first, mode) ? second : first;
}
std::vector<std::size_t> sample2(std::size_t n, PyRandom& rng) {
  std::vector<std::size_t> idx(n);
  for (std::size_t i = 0; i < n; ++i) idx[i] = i;
  return rng.sample(idx, 2);
}
}  // namespace

const Solution& front_tournament(const std::vector<Solution>& source, PyRandom& rng, const std::string& mode) {
  if (source.size() == 1) return source[0];
  std::vector<double> crowding = crowding_distances_front(source);
  auto pick = sample2(source.size(), rng);
  double fd = crowding[pick[0]], sd = crowding[pick[1]];
  const Solution& first = source[pick[0]];
  const Solution& second = source[pick[1]];
  if (fd != sd) return fd > sd ? first : second;
  return min_stable(first, second, mode);
}

const Solution& pool_tournament(const std::vector<Solution>& source, PyRandom& rng, const std::string& mode) {
  if (source.size() == 1) return source[0];
  std::vector<double> crowding = crowding_distances_pool(source, mode);
  auto pick = sample2(source.size(), rng);
  const Solution& first = source[pick[0]];
  const Solution& second = source[pick[1]];
  if (rng.random() < 0.75) return min_stable(first, second, mode);
  double fd = crowding[pick[0]], sd = crowding[pick[1]];
  if (fd == sd) return rng.randbelow(2) == 0 ? first : second;
  return fd > sd ? first : second;
}

const Solution& elite(const std::vector<Solution>& source, const std::string& mode) {
  if (source.empty()) throw std::invalid_argument("min() iterable argument is empty");
  auto less = [&](const Solution& a, const Solution& b) {
    const Evaluation& ea = *a.evaluation;
    const Evaluation& eb = *b.evaluation;
    double a0 = -ea.reward(), b0 = -eb.reward();
    if (a0 != b0) return a0 < b0;
    double a1 = mode == "reward_only" ? 0.0 : ea.objectives[1];
    double b1 = mode == "reward_only" ? 0.0 : eb.objectives[1];
    if (a1 != b1) return a1 < b1;
    return repr_key(a) < repr_key(b);
  };
  const Solution* best = &source[0];
  for (std::size_t i = 1; i < source.size(); ++i)
    if (less(source[i], *best)) best = &source[i];
  return *best;
}

namespace {

SelectionRecord make_record(SelectionSource source, double rho_elite, double rho_front, double rho_pool,
                            std::size_t nd_front_size, std::size_t nd_pool_size, const Solution& chosen,
                            bool pool_selection_enabled, bool elite_enabled) {
  SelectionRecord rec;
  rec.source = source;
  rec.rho_elite = rho_elite;
  rec.rho_front = rho_front;
  rec.rho_pool = rho_pool;
  rec.nd_front_size = static_cast<std::int32_t>(nd_front_size);
  rec.nd_pool_size = static_cast<std::int32_t>(nd_pool_size);
  rec.base_cv = chosen.evaluation->comm_violation;
  rec.pool_selection_enabled = pool_selection_enabled;
  rec.elite_enabled = elite_enabled;
  rec.base_fingerprint = SelectionRecord::fingerprint_from_hex(sha256_hex(repr_key(chosen)));
  rec.base_reward = chosen.evaluation->reward();
  rec.base_mean_time = chosen.evaluation->objectives[1];
  return rec;
}

}  // namespace

std::pair<Solution, SelectionRecord> select_base(const std::vector<Solution>& front, const std::vector<Solution>& pool,
                                      PyRandom& rng, bool pool_selection_enabled, double elite_probability,
                                      double fixed_pool_probability, bool elite_enabled,
                                      const std::string& mode) {
  if (front.empty() && pool.empty()) throw ValueError("Cannot select from empty archives");
  std::vector<Solution> nd_front = nondominated_front(front);
  std::vector<Solution> nd_pool = nondominated_pool(pool, mode);
  double effective_elite_probability, pool_probability, front_probability;
  SelectionSource source;
  const Solution* solution;
  if (!front.empty()) {
    pool_probability = pool.empty() ? 0.0 : fixed_pool_probability;
    if (!pool_selection_enabled) pool_probability = 0.0;
    effective_elite_probability = elite_enabled ? elite_probability : 0.0;
    front_probability = 1.0 - pool_probability - effective_elite_probability;
    double draw = rng.random();
    const Solution& el = elite(nd_front, mode);
    std::vector<Solution> diverse;
    for (const auto& c : nd_front)
      if (c.key != el.key) diverse.push_back(c);
    if (draw < effective_elite_probability) {
      source = SelectionSource::Elite;
      solution = &el;
    } else if (draw < effective_elite_probability + front_probability) {
      if (!diverse.empty()) {
        source = SelectionSource::Front;
        solution = &front_tournament(diverse, rng, mode);
      } else {
        source = SelectionSource::Elite;
        solution = &el;
      }
    } else {
      source = SelectionSource::Pool;
      solution = &pool_tournament(nd_pool, rng, mode);
    }
    // `solution` may point into local vectors; copy before they die.
    Solution chosen = *solution;
    SelectionRecord rec = make_record(source, effective_elite_probability, front_probability, pool_probability,
                                      nd_front.size(), nd_pool.size(), chosen, pool_selection_enabled,
                                      elite_enabled);
    return {std::move(chosen), std::move(rec)};
  }
  effective_elite_probability = 0.0;
  pool_probability = 1.0;
  front_probability = 0.0;
  rng.random();
  Solution chosen = pool_tournament(nd_pool, rng, mode);
  SelectionRecord rec = make_record(SelectionSource::Pool, effective_elite_probability, front_probability,
                                    pool_probability, nd_front.size(), nd_pool.size(), chosen,
                                    pool_selection_enabled, elite_enabled);
  return {std::move(chosen), std::move(rec)};
}

}  // namespace top_icc
