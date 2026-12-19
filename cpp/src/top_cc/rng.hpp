// Portable random helpers on CPython's MT19937 (pyrandom.hpp). No std::*_distribution anywhere.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <vector>

#include "pyrandom.hpp"

namespace top_icc::cc {

class Rng {
 public:
  explicit Rng(std::uint64_t seed) : mt_(seed) {}

  // 53-bit double in [0, 1).
  double random() { return mt_.random(); }

  // Uniform integer in [0, n) by rejection on getrandbits; n <= 1 consumes no draw.
  std::size_t below(std::size_t n) { return n <= 1 ? 0 : static_cast<std::size_t>(mt_.randbelow(n)); }

  // Uniform integer in [lo, hi).
  std::size_t integer(std::size_t lo, std::size_t hi) { return lo + below(hi - lo); }

  double uniform(double a, double b) { return a + (b - a) * random(); }

  // Index drawn with probabilities p: one random() draw, cdf upper_bound (numpy legacy choice(p=...)).
  std::size_t weighted(const std::vector<double>& p) {
    if (p.empty()) throw std::runtime_error("Cannot choose from an empty sequence");
    std::vector<double> cdf(p.size());
    double acc = 0.0;
    for (std::size_t i = 0; i < p.size(); ++i) {
      if (!std::isfinite(p[i]) || p[i] < 0.0) throw std::runtime_error("probabilities are not valid");
      acc += p[i];
      cdf[i] = acc;
    }
    if (std::fabs(acc - 1.0) > 1e-8) throw std::runtime_error("probabilities do not sum to 1");
    double last = cdf.back();
    for (double& c : cdf) c /= last;
    double u = random();
    std::size_t idx = static_cast<std::size_t>(std::upper_bound(cdf.begin(), cdf.end(), u) - cdf.begin());
    return std::min(idx, p.size() - 1);
  }

 private:
  PyRandom mt_;
};

}  // namespace top_icc::cc
