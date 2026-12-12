"""Continuous range contacts between quadratic motion pieces.

Time is scaled to [0,1]. Derivative roots partition a polynomial into
monotone intervals; bracketing finds crossings and critical points expose
isolated tangencies. Positive near-zero critical residuals are unresolved,
not manufactured links. No sampling grid certifies contact continuity.
"""

import math
from functools import lru_cache

import numpy as np
from scipy.optimize import brentq

from ...entities.evaluation.ContactUncertain import ContactUncertain
from ..motion.trajectory import AgentTrajectory, MotionPiece
from .rssi import distance_at_rssi, meets_threshold

Interval = tuple[float, float]

ROOT_TOL = 2e-13
RESIDUAL_TOL = 2e-11

_kernel = None


def set_contact_kernel(name: str) -> None:
    """Select "python" (reference) or "numba" (compiled, optional) contacts."""
    global _kernel
    if name == "python":
        _kernel = None
    elif name == "numba":
        try:
            from . import contacts_kernel
        except ImportError as error:
            raise RuntimeError(
                "contact_kernel='numba' requires numba (pip install topcc[fast])"
            ) from error
        _kernel = contacts_kernel
    else:
        raise ValueError("Contact kernel must be python or numba")


_REAL = np.longdouble if np.finfo(np.longdouble).bits > 64 else float
_SPLIT = 134217729.0


def _fma(a, b, c):
    """Correctly rounded a*b + c, matching the fused kernel behind np.convolve."""
    p = a * b
    t = _SPLIT * a
    ah = t - (t - a)
    al = a - ah
    t = _SPLIT * b
    bh = t - (t - b)
    bl = b - bh
    pl = ((ah * bh - p) + ah * bl + al * bh) + al * bl
    s = c + p
    bb = s - c
    e = (c - (s - bb)) + (p - bb)
    v = e + pl
    bb = v - e
    err = (e - (v - bb)) + (pl - bb)
    if err != 0.0 and not (math.frexp(v)[0] * 9007199254740992.0) % 2:
        v = math.nextafter(v, math.inf if err > 0 else -math.inf)
    return s + v


def _mid(a0, a1, a2):
    if _REAL is float:
        return _fma(a2, a0, _fma(a1, a1, a0 * a2))
    return a0 * a2 + a1 * a1 + a2 * a0


def _value(coefficients, x):
    x = _REAL(x)
    it = reversed(coefficients)
    value = _REAL(next(it))
    for c in it:
        value = c + value * x
    return value


def _horner(coefficients):
    rev = tuple(reversed(coefficients))
    head, tail = rev[0], rev[1:]

    def evaluate(x):
        value = head
        for c in tail:
            value = c + value * x
        return float(value)

    return evaluate


def polynomial_roots(
    coefficients: list[float] | np.ndarray, check_uncertain: bool = True
) -> list[float]:
    """All real roots on [0,1], including derivative-root tangencies."""
    coefficients = [_REAL(c) for c in coefficients]
    while len(coefficients) > 1 and coefficients[-1] == 0:
        coefficients.pop()
    if len(coefficients) == 1:
        return []
    if len(coefficients) == 2:
        root = -coefficients[0] / coefficients[1]
        return [float(root)] if 0 <= root <= 1 else []
    critical = polynomial_roots([i * c for i, c in enumerate(coefficients)][1:], False)
    nodes = sorted(set([0.0, 1.0, *critical]))
    roots = []
    values = [_value(coefficients, t) for t in nodes]
    for t, value in zip(nodes, values):
        if value == 0:
            roots.append(t)
        elif t in critical and abs(value) < RESIDUAL_TOL:
            # A near tangent can hide two crossings: classify as uncertain.
            if check_uncertain:
                raise ContactUncertain("Near-multiple polynomial root is unresolved")
            roots.append(t)
    evaluate = None
    for k in range(len(nodes) - 1):
        if values[k] * values[k + 1] < 0:
            if evaluate is None:
                evaluate = _horner(coefficients)
            roots.append(
                brentq(evaluate, nodes[k], nodes[k + 1], xtol=ROOT_TOL, rtol=1e-14)
            )
    return sorted(set(roots))


def range_intervals(
    position: tuple[float, float],
    velocity: tuple[float, float],
    acceleration: tuple[float, float],
    duration: float,
    radius: float,
) -> tuple[Interval, ...]:
    """Relative motion -> local closed contact intervals in seconds."""
    if _kernel is not None:
        return _kernel.range_intervals(position, velocity, acceleration, duration, radius)
    if not math.isfinite(duration) or duration < 0 or radius <= 0:
        raise ValueError("Invalid contact duration/range")
    if duration == 0:
        return ((0.0, 0.0),) if sum(x * x for x in position) <= radius * radius else ()
    q = [
        (
            _REAL(position[d]),
            _REAL(velocity[d] * duration),
            _REAL(0.5 * acceleration[d] * duration**2),
        )
        for d in range(2)
    ]
    c0 = c1 = c2 = c3 = c4 = _REAL(0)
    for a0, a1, a2 in q:
        c0 += a0 * a0
        c1 += a0 * a1 + a1 * a0
        c2 += _mid(a0, a1, a2)
        c3 += a1 * a2 + a2 * a1
        c4 += a2 * a2
    radius2 = _REAL(radius) ** 2
    c = [c0 - radius2, c1, c2, c3, c4]
    if not all(math.isfinite(x) for x in c):
        raise ContactUncertain("Nonfinite contact polynomial")
    scale = max(float(max(abs(x) for x in c)), 1.0)
    c = [x / scale for x in c]
    if all(x == 0 for x in c):
        return ((0.0, duration),)
    roots = polynomial_roots(c)
    for root in roots:
        if abs(_value(c, root)) > RESIDUAL_TOL:
            raise ContactUncertain("Root residual outside numerical policy")
        r = _REAL(root)
        x0 = q[0][0] + r * (q[0][1] + r * q[0][2])
        x1 = q[1][0] + r * (q[1][1] + r * q[1][2])
        if abs(x0 * x0 + x1 * x1 - radius2) > scale * RESIDUAL_TOL:
            raise ContactUncertain(
                "Reconstructed range residual outside numerical policy"
            )
    nodes = sorted(set([0.0, 1.0, *roots]))
    intervals = []
    for left, right in zip(nodes, nodes[1:]):
        if _value(c, (left + right) / 2) < 0:
            intervals.append((left * duration, right * duration))
    for root in roots:
        if not any(
            left - ROOT_TOL <= root * duration <= end + ROOT_TOL
            for left, end in intervals
        ):
            intervals.append((root * duration, root * duration))
    for endpoint in (0.0, 1.0):
        if _value(c, endpoint) <= 0 and not any(
            left <= endpoint * duration <= end for left, end in intervals
        ):
            intervals.append((endpoint * duration, endpoint * duration))
    return merge_intervals(intervals)


def merge_intervals(
    intervals: list[Interval] | tuple[Interval, ...],
) -> tuple[Interval, ...]:
    """Only overlap/shared endpoints merge; never bridge a small proven gap."""
    merged = []
    for start, end in sorted(intervals):
        if start > end:
            raise ValueError("Reversed interval")
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((float(start), float(end)))
    return tuple(merged)


def trajectory_pieces(trajectory: AgentTrajectory, horizon: float) -> list[MotionPiece]:
    pieces = list(trajectory.pieces)
    if horizon > trajectory.completion_time:
        pieces.append(
            MotionPiece(
                trajectory.end.position,
                (0.0, 0.0),
                (0.0, 0.0),
                horizon - trajectory.completion_time,
                trajectory.completion_time,
            )
        )
    return pieces


@lru_cache(maxsize=10000)
def pair_contacts(
    first: AgentTrajectory,
    second: AgentTrajectory,
    horizon: float,
    rssi_threshold: float,
) -> tuple[Interval, ...]:
    return _pair_contacts(first, second, horizon, rssi_threshold, 0.0)


def pair_contacts_suffix(
    first: AgentTrajectory,
    second: AgentTrajectory,
    horizon: float,
    rssi_threshold: float,
    start_time: float,
) -> tuple[Interval, ...]:
    if not 0 <= start_time <= horizon:
        raise ValueError("Invalid contact suffix start")
    return _pair_contacts(first, second, horizon, rssi_threshold, start_time)


def _pair_contacts(
    first: AgentTrajectory,
    second: AgentTrajectory,
    horizon: float,
    rssi_threshold: float,
    start_time: float,
) -> tuple[Interval, ...]:
    radius = distance_at_rssi(rssi_threshold)
    if _kernel is not None and horizon != 0:
        return _kernel.pair_sweep(first, second, horizon, radius, start_time)
    a, b = trajectory_pieces(first, horizon), trajectory_pieces(second, horizon)
    if horizon == 0:
        return (
            ((0.0, 0.0),)
            if meets_threshold(
                math.sqrt(
                    sum(
                        (x - y) ** 2
                        for x, y in zip(first.start.position, second.start.position)
                    )
                ),
                rssi_threshold,
            )
            else ()
        )
    i = j = 0
    intervals = []
    while i < len(a) and j < len(b):
        left = max(a[i].start_time, b[j].start_time, start_time)
        ea = a[i].start_time + a[i].duration
        eb = b[j].start_time + b[j].duration
        right = min(ea, eb, horizon)
        if right >= left:
            sa = a[i].state(max(0.0, left - a[i].start_time))
            sb = b[j].state(max(0.0, left - b[j].start_time))
            local = range_intervals(
                tuple(x - y for x, y in zip(sa.position, sb.position)),
                tuple(x - y for x, y in zip(sa.velocity, sb.velocity)),
                tuple(x - y for x, y in zip(a[i].acceleration, b[j].acceleration)),
                right - left,
                radius,
            )
            intervals.extend((left + s, left + e) for s, e in local)
        if ea <= eb:
            i += 1
        if eb <= ea:
            j += 1
    return merge_intervals(intervals)
