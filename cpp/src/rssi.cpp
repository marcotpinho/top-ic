#include "rssi.hpp"

#include <cmath>
#include <stdexcept>

namespace top_icc {

double rssi(double distance, double tx_power, double path_loss_exponent, double min_distance) {
  if (!std::isfinite(distance) || distance < 0)
    throw ValueError("RSSI distance must be finite and nonnegative");
  double arg = std::max(distance, min_distance);
  if (!(arg > 0)) throw ValueError("math domain error");
  return tx_power - 10 * path_loss_exponent * std::log10(arg);
}

double distance_at_rssi(double threshold, double tx_power, double path_loss_exponent,
                        double min_distance) {
  if (!std::isfinite(threshold)) throw ValueError("RSSI threshold must be finite");
  double e = (tx_power - threshold) / (10 * path_loss_exponent);
  double distance = py_pow(10.0, e);
  if (std::isinf(distance) && std::isfinite(e)) throw std::overflow_error("(34, 'Numerical result out of range')");
  return std::max(min_distance, distance);
}

bool meets_threshold(double distance, double threshold) { return rssi(distance) >= threshold; }

}  // namespace top_icc
