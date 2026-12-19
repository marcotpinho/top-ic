// Port of src/core/evaluation/contacts.py (Horner + exact FMA emulation reference).
#pragma once
#include <cmath>
#include <stdexcept>
#include <utility>
#include <vector>

#include "types.hpp"

namespace top_icc {

using Interval = std::pair<double, double>;

constexpr double ROOT_TOL = 2e-13;
constexpr double RESIDUAL_TOL = 2e-11;

// scipy.optimize.brentq (Zeros/brentq.c), full_output=False, maxiter=100.
template <class F>
double brentq(F&& f, double xa, double xb, double xtol, double rtol, int maxiter = 100) {
  double xpre = xa, xcur = xb;
  double xblk = 0., fpre, fcur, fblk = 0., spre = 0., scur = 0., sbis;
  double delta, stry, dpre, dblk;
  fpre = f(xpre);
  fcur = f(xcur);
  if (fpre == 0) return xpre;
  if (fcur == 0) return xcur;
  if (std::signbit(fpre) == std::signbit(fcur))
    throw ValueError("f(a) and f(b) must have different signs");
  for (int i = 0; i < maxiter; i++) {
    if (fpre != 0 && fcur != 0 && (std::signbit(fpre) != std::signbit(fcur))) {
      xblk = xpre;
      fblk = fpre;
      spre = scur = xcur - xpre;
    }
    if (std::fabs(fblk) < std::fabs(fcur)) {
      xpre = xcur;
      xcur = xblk;
      xblk = xpre;
      fpre = fcur;
      fcur = fblk;
      fblk = fpre;
    }
    delta = std::fma(rtol, std::fabs(xcur), xtol) / 2;  // scipy's arm64 build fuses these (verified in disassembly)
    sbis = (xblk - xcur) / 2;
    if (fcur == 0 || std::fabs(sbis) < delta) return xcur;
    if (std::fabs(spre) > delta && std::fabs(fcur) < std::fabs(fpre)) {
      if (xpre == xblk) {
        stry = -fcur * (xcur - xpre) / (fcur - fpre);
      } else {
        dpre = (fpre - fcur) / (xpre - xcur);
        dblk = (fblk - fcur) / (xblk - xcur);
        stry = -fcur * std::fma(fblk, dblk, -(fpre * dpre)) / (dblk * dpre * (fblk - fpre));
      }
      double lim = std::fma(3.0, std::fabs(sbis), -delta);
      double m = std::fabs(spre) < lim ? std::fabs(spre) : lim;
      if (2 * std::fabs(stry) < m) {
        spre = scur;
        scur = stry;
      } else {
        spre = sbis;
        scur = sbis;
      }
    } else {
      spre = sbis;
      scur = sbis;
    }
    xpre = xcur;
    fpre = fcur;
    if (std::fabs(scur) > delta) xcur += scur;
    else xcur += (sbis > 0 ? delta : -delta);
    fcur = f(xcur);
  }
  throw std::logic_error("Failed to converge after 100 iterations");
}

// Python _fma emulation (exact a*b+c with the round-to-odd fixup), kept bit-exact.
double contacts_fma(double a, double b, double c);

std::vector<double> polynomial_roots(const std::vector<double>& coefficients,
                                     bool check_uncertain = true);

std::vector<Interval> range_intervals(const Vec2& position, const Vec2& velocity,
                                      const Vec2& acceleration, double duration, double radius);

std::vector<Interval> merge_intervals(std::vector<Interval> intervals);

std::vector<MotionPiece> trajectory_pieces(const AgentTrajectory& trajectory, double horizon);

std::vector<Interval> pair_contacts(const AgentTrajectory& first, const AgentTrajectory& second,
                                    double horizon, double rssi_threshold);

std::vector<Interval> pair_contacts_suffix(const AgentTrajectory& first,
                                           const AgentTrajectory& second, double horizon,
                                           double rssi_threshold, double start_time);

}  // namespace top_icc
