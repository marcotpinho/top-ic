"""Log-distance RSSI model shared with TOP-CC."""

from math import isfinite, log10

TX_POWER = -30.0
PATH_LOSS_EXPONENT = 2.0
MIN_DISTANCE = 0.1


def rssi(distance: float, tx_power: float = TX_POWER, path_loss_exponent: float = PATH_LOSS_EXPONENT, min_distance: float = MIN_DISTANCE) -> float:
    if not isfinite(distance) or distance < 0:
        raise ValueError("RSSI distance must be finite and nonnegative")
    return tx_power - 10 * path_loss_exponent * log10(max(distance, min_distance))


def distance_at_rssi(threshold: float, tx_power: float = TX_POWER, path_loss_exponent: float = PATH_LOSS_EXPONENT, min_distance: float = MIN_DISTANCE) -> float:
    if not isfinite(threshold):
        raise ValueError("RSSI threshold must be finite")
    distance = 10 ** ((tx_power - threshold) / (10 * path_loss_exponent))
    return max(min_distance, distance)


def meets_threshold(distance: float, threshold: float) -> bool:
    return rssi(distance) >= threshold
