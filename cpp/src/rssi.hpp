// Log-distance RSSI model (core/evaluation/rssi.py).
#pragma once
#include "types.hpp"

namespace top_icc {

constexpr double RSSI_TX_POWER = -30.0;
constexpr double RSSI_PATH_LOSS_EXPONENT = 2.0;
constexpr double RSSI_MIN_DISTANCE = 0.1;

double rssi(double distance, double tx_power = RSSI_TX_POWER,
            double path_loss_exponent = RSSI_PATH_LOSS_EXPONENT,
            double min_distance = RSSI_MIN_DISTANCE);
double distance_at_rssi(double threshold, double tx_power = RSSI_TX_POWER,
                        double path_loss_exponent = RSSI_PATH_LOSS_EXPONENT,
                        double min_distance = RSSI_MIN_DISTANCE);
bool meets_threshold(double distance, double threshold);

}  // namespace top_icc
