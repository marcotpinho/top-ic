#include "physical_audit.hpp"

#include <algorithm>
#include <array>
#include <cfloat>
#include <cmath>
#include <cstdint>
#include <limits>
#include <set>

#include "pymath.hpp"
#include "types.hpp"

#ifdef __APPLE__
extern "C" void topcc_dgeev(const char* jobvl, const char* jobvr, const std::int64_t* n, double* a,
                            const std::int64_t* lda, double* wr, double* wi, double* vl, const std::int64_t* ldvl,
                            double* vr, const std::int64_t* ldvr, double* work, const std::int64_t* lwork,
                            std::int64_t* info) __asm__("_dgeev$NEWLAPACK$ILP64");
#else
extern "C" void dgeev_(const char* jobvl, const char* jobvr, const int* n, double* a, const int* lda, double* wr,
                       double* wi, double* vl, const int* ldvl, double* vr, const int* ldvr, double* work,
                       const int* lwork, int* info, std::size_t jobvl_len, std::size_t jobvr_len);
#endif

namespace top_icc {

namespace {

// Eigenvalues only (jobvl = jobvr = "N"). Accelerate's ILP64 dgeev on macOS, reference LP64 LAPACK elsewhere.
void dgeev_eigenvalues(std::int64_t n, double* a, double* wr, double* wi, double* work, std::int64_t lwork,
                       std::int64_t* info) {
  double dummy = 0.0;
#ifdef __APPLE__
  std::int64_t lda = n, one = 1;
  topcc_dgeev("N", "N", &n, a, &lda, wr, wi, &dummy, &one, &dummy, &one, work, &lwork, info);
#else
  int n32 = static_cast<int>(n), lda = n32, one = 1, lwork32 = static_cast<int>(lwork), info32 = 0;
  dgeev_("N", "N", &n32, a, &lda, wr, wi, &dummy, &one, &dummy, &one, work, &lwork32, &info32, 1, 1);
  *info = info32;
#endif
}

// ---------------------------------------------------------------- numpy helpers

constexpr double INF = std::numeric_limits<double>::infinity();

// numpy pairwise_sum for float64 (contiguous), add reduction starting from the identity 0.0.
double pairwise(const double* a, std::size_t n) {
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
  return pairwise(a, n2) + pairwise(a + n2, n - n2);
}

using Poly = std::vector<double>;

Poly convolve(const Poly& x, const Poly& y) {
  const Poly* a = &x;
  const Poly* v = &y;
  if (v->size() > a->size()) std::swap(a, v);
  std::size_t n1 = a->size(), n2 = v->size();
  Poly out(n1 + n2 - 1, 0.0);
  for (std::size_t k = 0; k < out.size(); ++k) {
    double tmp = 0.0;
    std::size_t jlo = k >= n2 - 1 ? k - (n2 - 1) : 0;
    std::size_t jhi = std::min(k, n1 - 1);
    for (std::size_t j = jlo; j <= jhi; ++j) tmp = std::fma((*a)[j], (*v)[k - j], tmp);
    out[k] = tmp;
  }
  return out;
}

double polyval(double x, const Poly& c) {
  double c0 = c.back() + x * 0.0;
  for (std::size_t i = 2; i <= c.size(); ++i) c0 = c[c.size() - i] + c0 * x;
  return c0;
}

struct Eig {
  double re, im;
};

std::vector<Eig> eigvals_companion(const Poly& c) {
  std::int64_t n = static_cast<std::int64_t>(c.size()) - 1;
  std::vector<double> mat(static_cast<std::size_t>(n * n), 0.0);  // column-major A[i + j*n]
  for (std::int64_t i = 0; i + 1 < n; ++i) mat[static_cast<std::size_t>((i + 1) + i * n)] = 1.0;
  for (std::int64_t i = 0; i < n; ++i) {
    double q = c[static_cast<std::size_t>(i)] / c[static_cast<std::size_t>(n)];
    double& cell = mat[static_cast<std::size_t>(i + (n - 1) * n)];
    cell = cell - q;
  }
  std::vector<double> wr(static_cast<std::size_t>(n)), wi(static_cast<std::size_t>(n));
  std::int64_t info = 0, lwork = -1;
  double wkopt = 0.0;
  dgeev_eigenvalues(n, mat.data(), wr.data(), wi.data(), &wkopt, lwork, &info);
  lwork = static_cast<std::int64_t>(wkopt);
  std::vector<double> work(static_cast<std::size_t>(lwork));
  dgeev_eigenvalues(n, mat.data(), wr.data(), wi.data(), work.data(), lwork, &info);
  if (info != 0) throw ValueError("Eigenvalues did not converge");
  std::vector<Eig> out(static_cast<std::size_t>(n));
  for (std::int64_t i = 0; i < n; ++i) out[static_cast<std::size_t>(i)] = {wr[static_cast<std::size_t>(i)], wi[static_cast<std::size_t>(i)]};
  std::sort(out.begin(), out.end(), [](const Eig& a, const Eig& b) {
    if (a.re < b.re) return true;
    if (a.re > b.re) return false;
    return a.im < b.im;
  });
  return out;
}

std::vector<double> roots(const Poly& coefficients, double duration) {
  Poly c = coefficients;
  while (!c.empty() && c.back() == 0.0) c.pop_back();
  if (c.size() < 2) return {};
  std::vector<double> out;
  if (c.size() == 2) {
    double r = -c[0] / c[1];
    if (std::fabs(0.0) < 1e-7 && 0 < r && r < duration) out.push_back(r);
    return out;
  }
  for (const Eig& x : eigvals_companion(c))
    if (std::fabs(x.im) < 1e-7 && 0 < x.re && x.re < duration) out.push_back(x.re);
  return out;
}

// ---------------------------------------------------------------- QUADPACK dqagse (double precision)

constexpr double XGK[11] = {0.995657163025808080735527280689003, 0.973906528517171720077964012084452,
                            0.930157491355708226001207180059508, 0.865063366688984510732096688423493,
                            0.780817726586416897063717578345042, 0.679409568299024406234327365114874,
                            0.562757134668604683339000099272694, 0.433395394129247190799265943165784,
                            0.294392862701460198131126603103866, 0.148874338981631210884826001129720,
                            0.0};
constexpr double WGK[11] = {0.011694638867371874278064396062192, 0.032558162307964727478818972459390,
                            0.054755896574351996031381300244580, 0.075039674810919952767043140916190,
                            0.093125454583697605535065465083366, 0.109387158802297641899210590325805,
                            0.123491976262065851077958109831074, 0.134709217311473325928054001771707,
                            0.142775938577060080797094273138717, 0.147739104901338491374841515972068,
                            0.149445554002916905664936468389821};
constexpr double WG[5] = {0.066671344308688137593568809893332, 0.149451349150580593145776339657697,
                          0.219086362515982043995534934228163, 0.269266719309996355091226921569469,
                          0.295524224714752870173892994651338};

constexpr double EPMACH = DBL_EPSILON;
constexpr double UFLOW = DBL_MIN;
constexpr double OFLOW = DBL_MAX;

void qk21(const std::function<double(double)>& f, double a, double b, double& result, double& abserr, double& resabs,
          double& resasc) {
  double fv1[10], fv2[10];
  double centr = 0.5 * (a + b);
  double hlgth = 0.5 * (b - a);
  double dhlgth = std::fabs(hlgth);
  double resg = 0.0;
  double fc = f(centr);
  double resk = WGK[10] * fc;
  resabs = std::fabs(resk);
  for (int j = 0; j < 5; ++j) {
    int jtw = 2 * j + 1;  // 0-based index of xgk(2*j)
    double absc = hlgth * XGK[jtw];
    double fval1 = f(centr - absc);
    double fval2 = f(centr + absc);
    fv1[jtw] = fval1;
    fv2[jtw] = fval2;
    double fsum = fval1 + fval2;
    resg = std::fma(WG[j], fsum, resg);
    resk = std::fma(WGK[jtw], fsum, resk);
    resabs = std::fma(WGK[jtw], std::fabs(fval1) + std::fabs(fval2), resabs);
  }
  for (int j = 0; j < 5; ++j) {
    int jtwm1 = 2 * j;
    double absc = hlgth * XGK[jtwm1];
    double fval1 = f(centr - absc);
    double fval2 = f(centr + absc);
    fv1[jtwm1] = fval1;
    fv2[jtwm1] = fval2;
    double fsum = fval1 + fval2;
    resk = std::fma(WGK[jtwm1], fsum, resk);
    resabs = std::fma(WGK[jtwm1], std::fabs(fval1) + std::fabs(fval2), resabs);
  }
  double reskh = resk * 0.5;
  resasc = WGK[10] * std::fabs(fc - reskh);
  for (int j = 0; j < 10; ++j) resasc = std::fma(WGK[j], std::fabs(fv1[j] - reskh) + std::fabs(fv2[j] - reskh), resasc);
  result = resk * hlgth;
  resabs = resabs * dhlgth;
  resasc = resasc * dhlgth;
  abserr = std::fabs((resk - resg) * hlgth);
  if (resasc != 0.0 && abserr != 0.0) abserr = resasc * std::min(1.0, py_pow(200.0 * abserr / resasc, 1.5));
  if (resabs > UFLOW / (50.0 * EPMACH)) abserr = std::max((EPMACH * 50.0) * resabs, abserr);
}

// 1-based arrays like the Fortran original.
void qelg(int& n, double* epstab, double& result, double& abserr, double* res3la, int& nres) {
  ++nres;
  abserr = OFLOW;
  result = epstab[n];
  if (n < 3) {
    abserr = std::max(abserr, 5.0 * EPMACH * std::fabs(result));
    return;
  }
  const int limexp = 50;
  epstab[n + 2] = epstab[n];
  int newelm = (n - 1) / 2;
  epstab[n] = OFLOW;
  int num = n;
  int k1 = n;
  bool converged = false;
  for (int i = 1; i <= newelm; ++i) {
    int k2 = k1 - 1;
    int k3 = k1 - 2;
    double res = epstab[k1 + 2];
    double e0 = epstab[k3];
    double e1 = epstab[k2];
    double e2 = res;
    double e1abs = std::fabs(e1);
    double delta2 = e2 - e1;
    double err2 = std::fabs(delta2);
    double tol2 = std::max(std::fabs(e2), e1abs) * EPMACH;
    double delta3 = e1 - e0;
    double err3 = std::fabs(delta3);
    double tol3 = std::max(e1abs, std::fabs(e0)) * EPMACH;
    if (err2 <= tol2 && err3 <= tol3) {
      result = res;
      abserr = err2 + err3;
      converged = true;
      break;
    }
    double e3 = epstab[k1];
    epstab[k1] = e1;
    double delta1 = e1 - e3;
    double err1 = std::fabs(delta1);
    double tol1 = std::max(e1abs, std::fabs(e3)) * EPMACH;
    if (err1 <= tol1 || err2 <= tol2 || err3 <= tol3) {
      n = i + i - 1;
      break;
    }
    double ss = 1.0 / delta1 + 1.0 / delta2 - 1.0 / delta3;
    double epsinf = std::fabs(ss * e1);
    if (epsinf <= 1e-4) {
      n = i + i - 1;
      break;
    }
    res = e1 + 1.0 / ss;
    epstab[k1] = res;
    k1 -= 2;
    double error = err2 + std::fabs(res - e2) + err3;
    if (error > abserr) continue;
    abserr = error;
    result = res;
  }
  if (!converged) {
    if (n == limexp) n = 2 * (limexp / 2) - 1;
    int ib = (num / 2) * 2 == num ? 2 : 1;
    int ie = newelm + 1;
    for (int i = 1; i <= ie; ++i) {
      int ib2 = ib + 2;
      epstab[ib] = epstab[ib2];
      ib = ib2;
    }
    if (num != n) {
      int indx = num - n + 1;
      for (int i = 1; i <= n; ++i) {
        epstab[i] = epstab[indx];
        ++indx;
      }
    }
    if (nres >= 4) {
      abserr = std::fabs(result - res3la[3]) + std::fabs(result - res3la[2]) + std::fabs(result - res3la[1]);
      res3la[1] = res3la[2];
      res3la[2] = res3la[3];
      res3la[3] = result;
    } else {
      res3la[nres] = result;
      abserr = OFLOW;
    }
  }
  abserr = std::max(abserr, 5.0 * EPMACH * std::fabs(result));
}

void qpsrt(int limit, int last, int& maxerr, double& ermax, const double* elist, int* iord, int& nrmax) {
  if (last <= 2) {
    iord[1] = 1;
    iord[2] = 2;
  } else {
    double errmax = elist[maxerr];
    if (nrmax != 1) {
      int ido = nrmax - 1;
      for (int i = 1; i <= ido; ++i) {
        int isucc = iord[nrmax - 1];
        if (errmax <= elist[isucc]) break;
        iord[nrmax] = isucc;
        --nrmax;
      }
    }
    int jupbn = last;
    if (last > (limit / 2 + 2)) jupbn = limit + 3 - last;
    double errmin = elist[last];
    int jbnd = jupbn - 1;
    int ibeg = nrmax + 1;
    bool inserted_max = false;
    int i = ibeg;
    if (ibeg <= jbnd) {
      for (i = ibeg; i <= jbnd; ++i) {
        int isucc = iord[i];
        if (errmax >= elist[isucc]) {
          inserted_max = true;
          break;
        }
        iord[i - 1] = isucc;
      }
    }
    if (!inserted_max) {
      iord[jbnd] = maxerr;
      iord[jupbn] = last;
    } else {
      iord[i - 1] = maxerr;
      int k = jbnd;
      bool placed = false;
      for (int j = i; j <= jbnd; ++j) {
        int isucc = iord[k];
        if (errmin < elist[isucc]) {
          iord[k + 1] = last;
          placed = true;
          break;
        }
        iord[k + 1] = isucc;
        --k;
      }
      if (!placed) iord[i] = last;
    }
  }
  maxerr = iord[nrmax];
  ermax = elist[maxerr];
}

}  // namespace

double quad_qagse(const std::function<double(double)>& f, double a, double b, double* abserr_out, int* ier_out) {
  const double epsabs = 1.49e-8, epsrel = 1.49e-8;
  const int limit = 50;
  double alist[limit + 2], blist[limit + 2], rlist[limit + 2], elist[limit + 2];
  int iord[limit + 2];
  double rlist2[53], res3la[4];
  int ier = 0, last = 0;
  double result = 0.0, abserr = 0.0;
  alist[1] = a;
  blist[1] = b;
  rlist[1] = 0.0;
  elist[1] = 0.0;
  int ierro = 0;
  double defabs, resabs;
  qk21(f, a, b, result, abserr, defabs, resabs);
  double dres = std::fabs(result);
  double errbnd = std::max(epsabs, epsrel * dres);
  last = 1;
  rlist[1] = result;
  elist[1] = abserr;
  iord[1] = 1;
  if (abserr <= 100.0 * EPMACH * defabs && abserr > errbnd) ier = 2;
  if (limit == 1) ier = 1;
  auto finish = [&]() {
    if (abserr_out) *abserr_out = abserr;
    if (ier_out) *ier_out = ier;
    return result;
  };
  if (ier != 0 || (abserr <= errbnd && abserr != resabs) || abserr == 0.0) return finish();

  rlist2[1] = result;
  double errmax = abserr;
  int maxerr = 1;
  double area = result;
  double errsum = abserr;
  abserr = OFLOW;
  int nrmax = 1, nres = 0, numrl2 = 2, ktmin = 0;
  bool extrap = false, noext = false;
  int iroff1 = 0, iroff2 = 0, iroff3 = 0;
  int ksgn = -1;
  if (dres >= (1.0 - 50.0 * EPMACH) * defabs) ksgn = 1;
  double small = 0.0, erlarg = 0.0, ertest = 0.0, correc = 0.0, reseps, abseps;
  bool goto115 = false;

  for (last = 2; last <= limit; ++last) {
    double a1 = alist[maxerr];
    double b1 = 0.5 * (alist[maxerr] + blist[maxerr]);
    double a2 = b1;
    double b2 = blist[maxerr];
    double erlast = errmax;
    double area1, error1, area2, error2, defab1, defab2;
    qk21(f, a1, b1, area1, error1, resabs, defab1);
    qk21(f, a2, b2, area2, error2, resabs, defab2);
    double area12 = area1 + area2;
    double erro12 = error1 + error2;
    errsum = errsum + erro12 - errmax;
    area = area + area12 - rlist[maxerr];
    if (defab1 != error1 && defab2 != error2) {
      if (std::fabs(rlist[maxerr] - area12) <= 1e-5 * std::fabs(area12) && erro12 >= 0.99 * errmax) {
        if (extrap) ++iroff2;
        else ++iroff1;
      }
      if (last > 10 && erro12 > errmax) ++iroff3;
    }
    rlist[maxerr] = area1;
    rlist[last] = area2;
    errbnd = std::max(epsabs, epsrel * std::fabs(area));
    if (iroff1 + iroff2 >= 10 || iroff3 >= 20) ier = 2;
    if (iroff2 >= 5) ierro = 3;
    if (last == limit) ier = 1;
    if (std::max(std::fabs(a1), std::fabs(b2)) <= (1.0 + 100.0 * EPMACH) * (std::fabs(a2) + 1000.0 * UFLOW)) ier = 4;
    if (error2 > error1) {
      alist[maxerr] = a2;
      alist[last] = a1;
      blist[last] = b1;
      rlist[maxerr] = area2;
      rlist[last] = area1;
      elist[maxerr] = error2;
      elist[last] = error1;
    } else {
      alist[last] = a2;
      blist[maxerr] = b1;
      blist[last] = b2;
      elist[maxerr] = error1;
      elist[last] = error2;
    }
    qpsrt(limit, last, maxerr, errmax, elist, iord, nrmax);
    if (errsum <= errbnd) {
      goto115 = true;
      break;
    }
    if (ier != 0) break;
    if (last == 2) {
      small = std::fabs(b - a) * 0.375;
      erlarg = errsum;
      ertest = errbnd;
      rlist2[2] = area;
      continue;
    }
    if (noext) continue;
    erlarg -= erlast;
    if (std::fabs(b1 - a1) > small) erlarg += erro12;
    if (!extrap) {
      if (std::fabs(blist[maxerr] - alist[maxerr]) > small) continue;
      extrap = true;
      nrmax = 2;
    }
    if (ierro != 3 && erlarg > ertest) {
      int id = nrmax;
      int jupbnd = last;
      if (last > (2 + limit / 2)) jupbnd = limit + 3 - last;
      bool skip = false;
      for (int k = id; k <= jupbnd; ++k) {
        maxerr = iord[nrmax];
        errmax = elist[maxerr];
        if (std::fabs(blist[maxerr] - alist[maxerr]) > small) {
          skip = true;
          break;
        }
        ++nrmax;
      }
      if (skip) continue;
    }
    ++numrl2;
    rlist2[numrl2] = area;
    qelg(numrl2, rlist2, reseps, abseps, res3la, nres);
    ++ktmin;
    if (ktmin > 5 && abserr < 1e-3 * errsum) ier = 5;
    if (abseps < abserr) {
      ktmin = 0;
      abserr = abseps;
      result = reseps;
      correc = erlarg;
      ertest = std::max(epsabs, epsrel * std::fabs(reseps));
      if (abserr <= ertest) break;
    }
    if (numrl2 == 1) noext = true;
    if (ier == 5) break;
    maxerr = iord[1];
    errmax = elist[maxerr];
    nrmax = 1;
    extrap = false;
    small *= 0.5;
    erlarg = errsum;
  }
  if (last > limit) last = limit;  // loop ran to completion (cannot happen: ier=1 at last==limit breaks)

  bool final115 = goto115;
  bool go130 = false;
  if (!final115) {
    if (abserr == OFLOW) {
      final115 = true;
    } else {
      bool test110 = true;
      if (ier + ierro != 0) {
        if (ierro == 3) abserr += correc;
        if (ier == 0) ier = 3;
        if (result != 0.0 && area != 0.0) {
          if (abserr / std::fabs(result) > errsum / std::fabs(area)) {
            final115 = true;
            test110 = false;
          }
        } else if (abserr > errsum) {
          final115 = true;
          test110 = false;
        } else if (area == 0.0) {
          go130 = true;
          test110 = false;
        }
      }
      if (test110 && !final115 && !go130) {
        if (!(ksgn == -1 && std::max(std::fabs(result), std::fabs(area)) <= defabs * 0.01)) {
          if (0.01 > result / area || result / area > 100.0 || errsum > std::fabs(area)) ier = 6;
        }
      }
    }
  }
  if (final115) {
    result = 0.0;
    for (int k = 1; k <= last; ++k) result += rlist[k];
    abserr = errsum;
  }
  if (ier > 2) --ier;
  return finish();
}

std::vector<double> poly_roots(std::vector<double> c, double duration) { return roots(c, duration); }
double poly_val(double x, const std::vector<double>& c) { return polyval(x, c); }
std::vector<double> np_convolve_same(const std::vector<double>& a, const std::vector<double>& v) {
  return convolve(a, v);
}
double np_pairwise_sum(const double* a, std::size_t n) { return pairwise(a, n); }

// ---------------------------------------------------------------- audit

namespace {

struct Piece {
  Vec2 p, v, a;
  double duration, start_time;
};
struct Traj {
  std::vector<Piece> pieces;
  double completion_time;
  Vec2 start_p, start_v, end_p;
};

Vec2 vec_of(const Json& j) { return {j[0].as_double(), j[1].as_double()}; }

Traj traj_of(const Json& t) {
  Traj out;
  for (const Json& piece : t.at("pieces").items())
    out.pieces.push_back({vec_of(piece.at("position")), vec_of(piece.at("velocity")),
                          vec_of(piece.at("acceleration")), piece.at("duration").as_double(),
                          piece.at("start_time").as_double()});
  out.completion_time = t.at("completion_time").as_double();
  out.start_p = vec_of(t.at("start").at("position"));
  out.start_v = vec_of(t.at("start").at("velocity"));
  out.end_p = vec_of(t.at("end").at("position"));
  return out;
}

struct PVA {
  Vec2 p, v, a;
};

PVA state_at(const Traj& t, double time) {
  if (time >= t.completion_time) return {t.end_p, {0.0, 0.0}, {0.0, 0.0}};
  for (const Piece& piece : t.pieces) {
    double dt = time - piece.start_time;
    if (0 <= dt && dt <= piece.duration) {
      PVA r;
      for (int d = 0; d < 2; ++d) {
        r.p[d] = piece.p[d] + piece.v[d] * dt + piece.a[d] * dt * dt / 2;
        r.v[d] = piece.v[d] + piece.a[d] * dt;
        r.a[d] = piece.a[d];
      }
      return r;
    }
  }
  return {t.start_p, t.start_v, {0.0, 0.0}};
}

struct Row {
  int first, second;
  Poly c;
};

bool connected(int count, const std::vector<std::pair<int, int>>& edges) {
  std::set<int> reached{0};
  while (true) {
    std::set<int> updated = reached;
    for (auto [a, b] : edges) {
      if (reached.count(a)) updated.insert(b);
      if (reached.count(b)) updated.insert(a);
    }
    if (updated == reached) return static_cast<int>(reached.size()) == count;
    reached = updated;
  }
}

Poly derivative_terms(const Poly& c) {
  Poly d;
  for (int i = 1; i <= 4; ++i) d.push_back(static_cast<double>(i) * c[static_cast<std::size_t>(i)]);
  return d;
}

}  // namespace

Json audit(const Json& solution, const Json& problem, double gamma, double tc, double tx_power, double exponent,
           double min_distance, bool allow_velocity_jumps, const std::string& relay_policy) {
  if (relay_policy != "direct" && relay_policy != "simultaneous" && relay_policy != "full")
    throw ValueError("Unknown relay policy");
  std::vector<Traj> trajectories;
  for (const Json& t : solution.at("trajectories").items()) trajectories.push_back(traj_of(t));
  const int n = static_cast<int>(trajectories.size());
  bool motion_valid = true;
  auto max_abs_diff_lt = [](const Vec2& x, const Vec2& y, double tol) {
    return std::max(std::fabs(x[0] - y[0]), std::fabs(x[1] - y[1])) < tol;
  };
  for (int agent = 0; agent < n; ++agent) {
    const Traj& trajectory = trajectories[static_cast<std::size_t>(agent)];
    Vec2 previous_p = trajectory.start_p, previous_v = trajectory.start_v;
    double elapsed = 0.0;
    const Json& limits = problem.at("agents")[static_cast<std::size_t>(agent)];
    Vec2 vmax = limits.has("velocity_axis_limit") ? vec_of(limits.at("velocity_axis_limit")) : Vec2{INF, INF};
    Vec2 amax = limits.has("acceleration_axis_limit") ? vec_of(limits.at("acceleration_axis_limit")) : Vec2{INF, INF};
    for (const Piece& piece : trajectory.pieces) {
      const Vec2 &p = piece.p, &v = piece.v, &a = piece.a;
      double duration = piece.duration;
      motion_valid &= duration >= 0 && std::fabs(piece.start_time - elapsed) < 1e-5;
      motion_valid &= max_abs_diff_lt(p, previous_p, 1e-5);
      if (!allow_velocity_jumps) {
        bool acc_ok = std::fabs(a[0]) <= amax[0] + 1e-5 && std::fabs(a[1]) <= amax[1] + 1e-5;
        motion_valid &= max_abs_diff_lt(v, previous_v, 1e-5) && acc_ok;
      }
      Vec2 vend{v[0] + a[0] * duration, v[1] + a[1] * duration};
      motion_valid &= std::fabs(v[0]) <= vmax[0] + 1e-5 && std::fabs(v[1]) <= vmax[1] + 1e-5 &&
                      std::fabs(vend[0]) <= vmax[0] + 1e-5 && std::fabs(vend[1]) <= vmax[1] + 1e-5;
      previous_p = {p[0] + v[0] * duration + a[0] * duration * duration / 2,
                    p[1] + v[1] * duration + a[1] * duration * duration / 2};
      previous_v = vend;
      elapsed += duration;
    }
    motion_valid &= std::fabs(elapsed - trajectory.completion_time) < 1e-5;
    motion_valid &= max_abs_diff_lt(previous_p, trajectory.end_p, 1e-5);
  }
  double horizon = trajectories[0].completion_time;
  for (const Traj& t : trajectories) horizon = std::max(horizon, t.completion_time);
  std::vector<double> boundaries;
  {
    std::set<double> seen;
    auto add = [&](double x) {
      if (seen.insert(x).second) boundaries.push_back(x);
    };
    add(0.0);
    add(horizon);
    for (const Traj& t : trajectories)
      for (const Piece& p : t.pieces) add(p.start_time);
    for (const Traj& t : trajectories)
      for (const Piece& p : t.pieces) add(p.start_time + p.duration);
    std::sort(boundaries.begin(), boundaries.end());
  }
  struct Interval {
    double left, right;
    std::vector<Row> rows;
  };
  std::vector<Interval> polynomials;
  double maximum_distance = 0.0;
  for (std::size_t bi = 0; bi + 1 < boundaries.size(); ++bi) {
    double left = boundaries[bi], right = boundaries[bi + 1];
    double duration = right - left;
    if (duration <= 1e-10) continue;
    std::vector<Row> rows;
    for (int first = 0; first < n; ++first) {
      for (int second = first + 1; second < n; ++second) {
        double middle = (left + right) / 2;
        PVA A = state_at(trajectories[static_cast<std::size_t>(first)], middle);
        PVA B = state_at(trajectories[static_cast<std::size_t>(second)], middle);
        double offset = middle - left;
        Vec2 pa, pb, va, vb;
        for (int d = 0; d < 2; ++d) {
          pa[d] = A.p[d] - A.v[d] * offset + A.a[d] * offset * offset / 2;
          pb[d] = B.p[d] - B.v[d] * offset + B.a[d] * offset * offset / 2;
          va[d] = A.v[d] - A.a[d] * offset;
          vb[d] = B.v[d] - B.a[d] * offset;
        }
        Poly sum(5, 0.0);
        for (int d = 0; d < 2; ++d) {
          Poly q{pa[d] - pb[d], va[d] - vb[d], (A.a[d] - B.a[d]) / 2};
          Poly cv = convolve(q, q);
          for (int k = 0; k < 5; ++k) sum[static_cast<std::size_t>(k)] = sum[static_cast<std::size_t>(k)] + cv[static_cast<std::size_t>(k)];
        }
        std::vector<double> nodes{0.0, duration};
        for (double r : roots(derivative_terms(sum), duration)) nodes.push_back(r);
        double best = polyval(nodes[0], sum);
        for (std::size_t k = 1; k < nodes.size(); ++k) {
          double v = polyval(nodes[k], sum);
          if (v > best) best = v;
        }
        double clipped = best > 0.0 ? best : 0.0;
        maximum_distance = std::max(maximum_distance, py_pow(clipped, 0.5));
        rows.push_back({first, second, sum});
      }
    }
    polynomials.push_back({left, right, std::move(rows)});
  }

  struct Contact {
    double left, right;
    std::vector<std::pair<int, int>> edges;
  };
  auto graph_intervals = [&](double radius) {
    std::vector<Contact> contacts;
    bool all_connected = true;
    for (const Interval& iv : polynomials) {
      std::vector<double> events;
      {
        std::set<double> seen;
        auto add = [&](double x) {
          if (seen.insert(x).second) events.push_back(x);
        };
        add(0.0);
        add(iv.right - iv.left);
        for (const Row& row : iv.rows) {
          Poly shifted = row.c;
          shifted[0] -= radius * radius;
          for (double r : roots(shifted, iv.right - iv.left)) add(r);
        }
        std::sort(events.begin(), events.end());
      }
      for (std::size_t k = 0; k + 1 < events.size(); ++k) {
        double a = events[k], b = events[k + 1];
        double middle = (a + b) / 2;
        std::vector<std::pair<int, int>> edges;
        for (const Row& row : iv.rows)
          if (polyval(middle, row.c) <= radius * radius + 1e-10) edges.emplace_back(row.first, row.second);
        all_connected = all_connected && connected(n, edges);
        contacts.push_back({iv.left + a, iv.left + b, std::move(edges)});
      }
    }
    return std::make_pair(all_connected, std::move(contacts));
  };

  double radius = py_pow(10.0, (tx_power - gamma) / (10 * exponent));
  auto [continuous, intervals] = graph_intervals(radius);

  std::vector<double> clocks(static_cast<std::size_t>(n * n), 0.0), peaks(static_cast<std::size_t>(n * n), 0.0);
  auto at = [&](std::vector<double>& m, int i, int j) -> double& { return m[static_cast<std::size_t>(i * n + j)]; };
  auto groups_of = [&](const std::vector<std::pair<int, int>>& edges) {
    std::vector<std::uint64_t> groups(static_cast<std::size_t>(n));
    for (int i = 0; i < n; ++i) groups[static_cast<std::size_t>(i)] = 1ULL << i;
    for (auto [f, s] : edges) {
      std::uint64_t merged = groups[static_cast<std::size_t>(f)] | groups[static_cast<std::size_t>(s)];
      for (int a = 0; a < n; ++a)
        if (merged >> a & 1ULL) groups[static_cast<std::size_t>(a)] = merged;
    }
    return groups;
  };
  auto update_clock = [&](double time, const std::vector<std::pair<int, int>>& edges) {
    for (int i = 0; i < n; ++i) at(clocks, i, i) = time;
    if (relay_policy == "direct") {
      for (auto [f, s] : edges) {
        at(clocks, f, s) = time;
        at(clocks, s, f) = time;
      }
      return;
    }
    std::vector<std::uint64_t> groups = groups_of(edges);
    std::set<std::uint64_t> distinct(groups.begin(), groups.end());
    for (std::uint64_t group : distinct) {
      std::vector<int> members;
      for (int a = 0; a < n; ++a)
        if (group >> a & 1ULL) members.push_back(a);
      if (relay_policy == "full") {
        std::vector<double> best(static_cast<std::size_t>(n));
        for (int j = 0; j < n; ++j) {
          double m = at(clocks, members[0], j);
          for (std::size_t k = 1; k < members.size(); ++k) m = std::max(m, at(clocks, members[k], j));
          best[static_cast<std::size_t>(j)] = m;
        }
        for (int a : members)
          for (int j = 0; j < n; ++j) at(clocks, a, j) = best[static_cast<std::size_t>(j)];
      } else {
        for (int a : members)
          for (int b : members) at(clocks, a, b) = time;
      }
    }
  };
  for (const Contact& c : intervals) {
    for (double time : {c.left, c.right}) {
      update_clock(time, c.edges);
      for (std::size_t k = 0; k < peaks.size(); ++k) peaks[k] = std::max(peaks[k], time - clocks[k]);
    }
    std::vector<double> next_ages(clocks.size());
    for (std::size_t k = 0; k < clocks.size(); ++k) next_ages[k] = c.right - clocks[k];
    for (int i = 0; i < n; ++i) at(next_ages, i, i) = 0.0;
    for (std::size_t k = 0; k < peaks.size(); ++k) peaks[k] = std::max(peaks[k], next_ages[k]);
  }

  double high = 0.0;
  for (const Interval& iv : polynomials) {
    double duration = iv.right - iv.left;
    std::vector<double> candidates{0.0, duration};
    for (const Row& row : iv.rows)
      for (double r : roots(derivative_terms(row.c), duration)) candidates.push_back(r);
    for (std::size_t i = 0; i < iv.rows.size(); ++i)
      for (std::size_t j = i + 1; j < iv.rows.size(); ++j) {
        Poly diff(5);
        for (std::size_t k = 0; k < 5; ++k) diff[k] = iv.rows[i].c[k] - iv.rows[j].c[k];
        for (double r : roots(diff, duration)) candidates.push_back(r);
      }
    for (double time : candidates) {
      struct E {
        double d;
        int a, b;
      };
      std::vector<E> edges;
      for (const Row& row : iv.rows) {
        double v = polyval(time, row.c);
        edges.push_back({v > 0.0 ? v : 0.0, row.first, row.second});
      }
      std::stable_sort(edges.begin(), edges.end(), [](const E& x, const E& y) {
        if (x.d != y.d) return x.d < y.d;
        if (x.a != y.a) return x.a < y.a;
        return x.b < y.b;
      });
      std::vector<std::uint64_t> groups(static_cast<std::size_t>(n));
      for (int i = 0; i < n; ++i) groups[static_cast<std::size_t>(i)] = 1ULL << i;
      double bottleneck = 0.0;
      for (const E& e : edges) {
        if (groups[static_cast<std::size_t>(e.a)] != groups[static_cast<std::size_t>(e.b)]) {
          std::uint64_t merged = groups[static_cast<std::size_t>(e.a)] | groups[static_cast<std::size_t>(e.b)];
          for (int a = 0; a < n; ++a)
            if (merged >> a & 1ULL) groups[static_cast<std::size_t>(a)] = merged;
          bottleneck = e.d;
        }
      }
      high = std::max(high, std::sqrt(bottleneck));
    }
  }

  const Json& routes = solution.at("routes");
  std::vector<Json> lengths_json;
  std::vector<double> lengths;
  for (const Json& route : routes.items()) {
    std::vector<double> parts;
    for (std::size_t i = 0; i + 1 < route.size(); ++i) {
      Vec2 pa = vec_of(route[i].at("position")), pb = vec_of(route[i + 1].at("position"));
      parts.push_back(py_hypot(pb[0] - pa[0], pb[1] - pa[1]));
    }
    double total = py_sum(parts);
    lengths.push_back(total);
    lengths_json.push_back(parts.empty() ? Json(0LL) : Json(total));
  }
  std::vector<Json> flown;
  for (const Traj& t : trajectories) {
    std::vector<double> parts;
    for (const Piece& piece : t.pieces) {
      auto f = [&](double time) {
        return py_hypot(piece.v[0] + piece.a[0] * time, piece.v[1] + piece.a[1] * time);
      };
      parts.push_back(quad_qagse(f, 0.0, piece.duration));
    }
    flown.push_back(parts.empty() ? Json(0LL) : Json(py_sum(parts)));
  }
  std::set<std::string> visited;
  for (const Json& route : routes.items())
    for (const Json& visit : route.items())
      if (visit.at("kind").as_string() == "TASK") visited.insert(visit.at("task_id").as_string());
  std::vector<double> rewards;
  for (const Json& task : problem.at("tasks").items())
    if (visited.count(task.at("id").as_string())) rewards.push_back(task.at("reward").as_double());
  std::vector<double> usage;
  bool distance_unit = problem.at("budget_unit").as_string() == "distance";
  for (int i = 0; i < n; ++i) usage.push_back(distance_unit ? lengths[static_cast<std::size_t>(i)] : trajectories[static_cast<std::size_t>(i)].completion_time);
  bool budget_valid = true;
  {
    const auto& agents = problem.at("agents").items();
    std::size_t m = std::min<std::size_t>(usage.size(), agents.size());
    for (std::size_t i = 0; i < m; ++i) {
      const Json* b = agents[i].find("distance_budget");
      if (!b) b = agents[i].find("time_budget");
      if (!(usage[i] <= b->as_double() + 1e-7)) budget_valid = false;
    }
  }
  std::vector<double> excess(peaks.size());
  for (std::size_t k = 0; k < peaks.size(); ++k) excess[k] = std::max(peaks[k] - tc, 0.0);
  double cv = pairwise(excess.data(), excess.size());
  double peak_max = peaks[0];
  for (double v : peaks) peak_max = std::max(peak_max, v);

  Json out = Json::object();
  out.set("motion_valid", Json(motion_valid));
  out.set("reward", rewards.empty() ? Json(0LL) : Json(py_sum(rewards)));
  {
    Json a = Json::array();
    for (auto& j : lengths_json) a.push_back(j);
    out.set("route_lengths", std::move(a));
  }
  {
    Json a = Json::array();
    for (auto& j : flown) a.push_back(j);
    out.set("actual_flown_lengths", std::move(a));
  }
  {
    Json a = Json::array();
    for (const Traj& t : trajectories) a.push_back(Json(t.completion_time));
    out.set("completion_times", std::move(a));
  }
  out.set("budget_valid", Json(budget_valid));
  out.set("continuous_network_connected", Json(continuous));
  out.set("peak_staleness", Json(peak_max));
  out.set("cv", Json(cv));
  out.set("minimum_pair_rssi", Json(tx_power - 10 * exponent * std::log10(std::max(maximum_distance, min_distance))));
  out.set("minimum_network_rssi", Json(tx_power - 10 * exponent * std::log10(std::max(high, min_distance))));
  {
    Json a = Json::array();
    for (const Contact& c : intervals) {
      Json row = Json::array();
      row.push_back(Json(c.left));
      row.push_back(Json(c.right));
      Json e = Json::array();
      for (auto [f, s] : c.edges) {
        Json pair = Json::array();
        pair.push_back(Json(static_cast<long long>(f)));
        pair.push_back(Json(static_cast<long long>(s)));
        e.push_back(std::move(pair));
      }
      row.push_back(std::move(e));
      a.push_back(std::move(row));
    }
    out.set("contact_intervals", std::move(a));
  }
  out.set("recurrence_bound", Json(tc));
  out.set("relay_policy", Json(relay_policy));
  return out;
}

}  // namespace top_icc
