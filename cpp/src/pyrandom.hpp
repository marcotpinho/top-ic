// Bit-compatible re-implementation of CPython's random.Random (MT19937).
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <stdexcept>
#include <unordered_set>
#include <utility>
#include <vector>

namespace top_icc {

class PyRandom {
 public:
  explicit PyRandom(std::uint64_t seed) { seed_int(seed); }

  std::uint32_t genrand() {
    if (index_ >= N) generate();
    std::uint32_t y = mt_[index_++];
    y ^= (y >> 11);
    y ^= (y << 7) & 0x9d2c5680U;
    y ^= (y << 15) & 0xefc60000U;
    y ^= (y >> 18);
    return y;
  }

  double random() {
    std::uint32_t a = genrand() >> 5, b = genrand() >> 6;
    return (a * 67108864.0 + b) * (1.0 / 9007199254740992.0);
  }

  std::uint64_t getrandbits(int k) {
    if (k == 0) return 0;
    if (k <= 32) return genrand() >> (32 - k);
    std::uint64_t r = 0;
    int shift = 0;
    for (int words = (k - 1) / 32 + 1; words > 0; --words, k -= 32, shift += 32) {
      std::uint32_t w = genrand();
      if (k < 32) w >>= (32 - k);
      r |= std::uint64_t(w) << shift;
    }
    return r;
  }

  std::uint64_t randbelow(std::uint64_t n) {
    if (n == 0) return 0;
    int k = 0;
    for (std::uint64_t t = n; t; t >>= 1) ++k;
    std::uint64_t r = getrandbits(k);
    while (r >= n) r = getrandbits(k);
    return r;
  }

  std::size_t randrange(std::size_t n) {
    if (n == 0) throw std::invalid_argument("empty range for randrange()");
    return static_cast<std::size_t>(randbelow(n));
  }

  double uniform(double a, double b) { return a + (b - a) * random(); }

  template <class T>
  const T& choice(const std::vector<T>& seq) {
    if (seq.empty()) throw std::out_of_range("Cannot choose from an empty sequence");
    return seq[randbelow(seq.size())];
  }

  template <class T>
  void shuffle(std::vector<T>& x) {
    for (std::size_t i = x.size(); i-- > 1;) {
      std::size_t j = static_cast<std::size_t>(randbelow(i + 1));
      std::swap(x[i], x[j]);
    }
  }

  template <class T>
  std::vector<T> sample(const std::vector<T>& population, std::size_t k) {
    std::size_t n = population.size();
    if (k > n) throw std::invalid_argument("Sample larger than population or is negative");
    std::vector<T> result;
    result.reserve(k);
    std::size_t setsize = 21;
    if (k > 5) {
      double e = std::ceil(std::log(double(k) * 3) / std::log(4.0));
      setsize += static_cast<std::size_t>(std::pow(4.0, e));
    }
    if (n <= setsize) {
      std::vector<T> pool(population);
      for (std::size_t i = 0; i < k; ++i) {
        std::size_t j = static_cast<std::size_t>(randbelow(n - i));
        result.push_back(pool[j]);
        pool[j] = pool[n - i - 1];
      }
    } else {
      std::unordered_set<std::size_t> selected;
      for (std::size_t i = 0; i < k; ++i) {
        std::size_t j = static_cast<std::size_t>(randbelow(n));
        while (selected.count(j)) j = static_cast<std::size_t>(randbelow(n));
        selected.insert(j);
        result.push_back(population[j]);
      }
    }
    return result;
  }

 private:
  static constexpr int N = 624, M = 397;
  std::uint32_t mt_[N];
  int index_ = N + 1;

  void init_genrand(std::uint32_t s) {
    mt_[0] = s;
    for (int i = 1; i < N; ++i)
      mt_[i] = 1812433253U * (mt_[i - 1] ^ (mt_[i - 1] >> 30)) + std::uint32_t(i);
    index_ = N;
  }

  void seed_int(std::uint64_t n) {
    std::vector<std::uint32_t> key;
    if (n == 0) key.push_back(0);
    while (n) {
      key.push_back(std::uint32_t(n & 0xffffffffU));
      n >>= 32;
    }
    init_genrand(19650218U);
    int i = 1, j = 0;
    int len = int(key.size());
    for (int k = N > len ? N : len; k; --k) {
      mt_[i] = (mt_[i] ^ ((mt_[i - 1] ^ (mt_[i - 1] >> 30)) * 1664525U)) + key[j] + std::uint32_t(j);
      ++i;
      ++j;
      if (i >= N) {
        mt_[0] = mt_[N - 1];
        i = 1;
      }
      if (j >= len) j = 0;
    }
    for (int k = N - 1; k; --k) {
      mt_[i] = (mt_[i] ^ ((mt_[i - 1] ^ (mt_[i - 1] >> 30)) * 1566083941U)) - std::uint32_t(i);
      ++i;
      if (i >= N) {
        mt_[0] = mt_[N - 1];
        i = 1;
      }
    }
    mt_[0] = 0x80000000U;
    index_ = N;
  }

  void generate() {
    static const std::uint32_t mag[2] = {0U, 0x9908b0dfU};
    int kk = 0;
    std::uint32_t y;
    for (; kk < N - M; ++kk) {
      y = (mt_[kk] & 0x80000000U) | (mt_[kk + 1] & 0x7fffffffU);
      mt_[kk] = mt_[kk + M] ^ (y >> 1) ^ mag[y & 1U];
    }
    for (; kk < N - 1; ++kk) {
      y = (mt_[kk] & 0x80000000U) | (mt_[kk + 1] & 0x7fffffffU);
      mt_[kk] = mt_[kk + (M - N)] ^ (y >> 1) ^ mag[y & 1U];
    }
    y = (mt_[N - 1] & 0x80000000U) | (mt_[0] & 0x7fffffffU);
    mt_[N - 1] = mt_[M - 1] ^ (y >> 1) ^ mag[y & 1U];
    index_ = 0;
  }
};

}  // namespace top_icc
