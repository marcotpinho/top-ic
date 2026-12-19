// CPython 3.12 numeric semantics that differ from plain C++ arithmetic.
#pragma once
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>

namespace top_icc {

// builtin sum() over floats: Neumaier compensation; empty sum is 0.
inline double py_sum(const double* v, std::size_t n) {
  if (n == 0) return 0.0;
  double f = 0.0 + v[0], c = 0.0;
  for (std::size_t i = 1; i < n; ++i) {
    double x = v[i], t = f + x;
    if (std::fabs(f) >= std::fabs(x)) c += (f - t) + x;
    else c += (x - t) + f;
    f = t;
  }
  if (c != 0.0 && std::isfinite(c)) f += c;
  return f;
}
inline double py_sum(const std::vector<double>& v) { return py_sum(v.data(), v.size()); }

// math.hypot(x, y): CPython vector_norm with fma-based double-length products.
inline double py_hypot(double x, double y) {
  double ax = std::fabs(x), ay = std::fabs(y);
  if (std::isinf(ax) || std::isinf(ay)) return INFINITY;
  if (std::isnan(ax) || std::isnan(ay)) return NAN;
  double vec[2] = {ax, ay};
  double max = ax > ay ? ax : ay;
  if (max == 0.0) return max;
  int max_e;
  std::frexp(max, &max_e);
  if (max_e < -1023) return std::hypot(x, y);
  double scale = std::ldexp(1.0, -max_e);
  double csum = 1.0, frac1 = 0.0, frac2 = 0.0;
  for (int i = 0; i < 2; ++i) {
    double v = vec[i] * scale;
    double z = v * v, zz = std::fma(v, v, -z);
    double sx = csum + z, sy = (csum - sx) + z;
    csum = sx;
    frac1 += zz;
    frac2 += sy;
  }
  double h = std::sqrt(csum - 1.0 + (frac1 + frac2));
  double z = -h * h, zz = std::fma(-h, h, -z);
  double sx = csum + z, sy = (csum - sx) + z;
  csum = sx;
  frac1 += zz;
  frac2 += sy;
  double x2 = csum - 1.0 + (frac1 + frac2);
  h += x2 / (2.0 * h);
  return h / scale;
}

// float ** y: Python calls libm pow; the compiler must not rewrite pow(x, 2.0) as x * x.
inline double py_pow(double x, double y) {
  static double (*volatile libm_pow)(double, double) = ::pow;
  return libm_pow(x, y);
}

// math.sin / math.cos: clang fuses sin(x) and cos(x) of one argument into __sincos_stret, which can differ by 1 ulp
// from the separate libm calls Python makes. Opaque calls keep them separate.
inline double py_sin(double x) {
  static double (*volatile libm_sin)(double) = ::sin;
  return libm_sin(x);
}
inline double py_cos(double x) {
  static double (*volatile libm_cos)(double) = ::cos;
  return libm_cos(x);
}

// round(x, ndigits): correctly rounded decimal string, parsed back.
inline double py_round(double x, int ndigits) {
  if (!std::isfinite(x)) return x;
  char buf[512];
  std::snprintf(buf, sizeof buf, "%.*f", ndigits, x);
  return std::strtod(buf, nullptr);
}

// round(x) -> int, half to even.
inline long long py_round_int(double x) { return static_cast<long long>(std::nearbyint(x)); }

}  // namespace top_icc
