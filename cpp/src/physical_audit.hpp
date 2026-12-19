// Independent polynomial audit of serialized physical trajectories (mirrors core/evaluation/physical_audit.py).
// Operates on JSON dicts like the Python original. numpy/scipy numerics are reproduced with the same libraries
// where the result is library-dependent: roots via Accelerate dgeev (as numpy.linalg.eigvals), quad via a QUADPACK
// dqagse port. Link with -framework Accelerate on macOS, -llapack -lblas elsewhere (results may differ in the last bits).
#pragma once
#include <functional>
#include <string>
#include <vector>

#include "json.hpp"

namespace top_icc {

// audit(solution, problem, gamma, tc, tx_power, exponent, min_distance, allow_velocity_jumps, relay_policy)
Json audit(const Json& solution, const Json& problem, double gamma, double tc = 0.0, double tx_power = -30.0,
           double exponent = 2.0, double min_distance = 0.1, bool allow_velocity_jumps = false,
           const std::string& relay_policy = "full");

// Building blocks exposed for validation.
std::vector<double> poly_roots(std::vector<double> coefficients, double duration);  // audit.roots
double poly_val(double x, const std::vector<double>& c);                            // numpy polyval (scalar x)
std::vector<double> np_convolve_same(const std::vector<double>& a, const std::vector<double>& v);  // np.convolve
double np_pairwise_sum(const double* a, std::size_t n);                              // np.sum over contiguous float64
// scipy.integrate.quad(f, a, b) with default tolerances; returns the integral.
double quad_qagse(const std::function<double(double)>& f, double a, double b, double* abserr = nullptr, int* ier = nullptr);

}  // namespace top_icc
