"""Optional Numba kernel for the contact computations in contacts.py.

Mirrors polynomial_roots/range_intervals/_pair_contacts in float64 (the
reference uses np.longdouble, identical to float64 only on platforms where
longdouble is 64-bit, e.g. Apple Silicon) with a port of scipy's brentq.
"""

import math
from functools import lru_cache

import numpy as np
from numba import njit

from ...entities.evaluation.ContactUncertain import ContactUncertain
from ...entities.motion.AgentTrajectory import AgentTrajectory
from .contacts import RESIDUAL_TOL, ROOT_TOL, trajectory_pieces

OK, NONFINITE, NEAR_MULTIPLE, ROOT_RESIDUAL, RANGE_RESIDUAL = range(5)
INVALID = -1
MESSAGES = {
    NONFINITE: "Nonfinite contact polynomial",
    NEAR_MULTIPLE: "Near-multiple polynomial root is unresolved",
    ROOT_RESIDUAL: "Root residual outside numerical policy",
    RANGE_RESIDUAL: "Reconstructed range residual outside numerical policy",
}
BRENT_RTOL = 1e-14
MAX_LOCAL = 32  # Upper bound on intervals appended by one piece pair.


@njit(cache=True)
def _horner(coef, n, x):
    value = coef[n - 1]
    for i in range(n - 2, -1, -1):
        value = coef[i] + value * x
    return value


@njit(cache=True)
def _brentq(coef, n, xa, xb):
    xpre, xcur = xa, xb
    xblk = 0.0
    fblk = 0.0
    spre = 0.0
    scur = 0.0
    fpre = _horner(coef, n, xpre)
    fcur = _horner(coef, n, xcur)
    if fpre == 0:
        return xpre
    if fcur == 0:
        return xcur
    for _ in range(100):
        if fpre != 0 and fcur != 0 and (fpre < 0) != (fcur < 0):
            xblk = xpre
            fblk = fpre
            spre = xcur - xpre
            scur = spre
        if abs(fblk) < abs(fcur):
            xpre = xcur
            xcur = xblk
            xblk = xpre
            fpre = fcur
            fcur = fblk
            fblk = fpre
        delta = (ROOT_TOL + BRENT_RTOL * abs(xcur)) / 2
        sbis = (xblk - xcur) / 2
        if fcur == 0 or abs(sbis) < delta:
            return xcur
        if abs(spre) > delta and abs(fcur) < abs(fpre):
            if xpre == xblk:
                stry = -fcur * (xcur - xpre) / (fcur - fpre)
            else:
                dpre = (fpre - fcur) / (xpre - xcur)
                dblk = (fblk - fcur) / (xblk - xcur)
                stry = (
                    -fcur * (fblk * dblk - fpre * dpre) / (dblk * dpre * (fblk - fpre))
                )
            if 2 * abs(stry) < min(abs(spre), 3 * abs(sbis) - delta):
                spre = scur
                scur = stry
            else:
                spre = sbis
                scur = sbis
        else:
            spre = sbis
            scur = sbis
        xpre = xcur
        fpre = fcur
        if abs(scur) > delta:
            xcur += scur
        else:
            xcur += delta if sbis > 0 else -delta
        fcur = _horner(coef, n, xcur)
    return xcur


@njit(cache=True)
def _sorted_unique(values, count):
    out = np.sort(values[:count])
    m = 0
    for i in range(count):
        if m == 0 or out[i] != out[m - 1]:
            out[m] = out[i]
            m += 1
    return out, m


@njit(cache=True)
def _solve_level(coef, n, critical, ncrit, check):
    """Roots on [0,1] of one trimmed polynomial given its derivative's roots."""
    if n == 1:
        return np.empty(0), 0, OK
    if n == 2:
        root = -coef[0] / coef[1]
        out = np.empty(1)
        if 0 <= root <= 1:
            out[0] = root
            return out, 1, OK
        return out, 0, OK
    allnodes = np.empty(ncrit + 2)
    allnodes[0] = 0.0
    allnodes[1] = 1.0
    for i in range(ncrit):
        allnodes[i + 2] = critical[i]
    nodes, nn = _sorted_unique(allnodes, ncrit + 2)
    roots = np.empty(2 * nn)
    count = 0
    for k in range(nn):
        t = nodes[k]
        value = _horner(coef, n, t)
        if value == 0:
            roots[count] = t
            count += 1
        else:
            is_critical = False
            for i in range(ncrit):
                if critical[i] == t:
                    is_critical = True
            if is_critical and abs(value) < RESIDUAL_TOL:
                if check:
                    return roots, 0, NEAR_MULTIPLE
                roots[count] = t
                count += 1
    for k in range(nn - 1):
        left, right = nodes[k], nodes[k + 1]
        if _horner(coef, n, left) * _horner(coef, n, right) < 0:
            roots[count] = _brentq(coef, n, left, right)
            count += 1
    out, m = _sorted_unique(roots, count)
    return out, m, OK


@njit(cache=True)
def _roots(coef, n, check):
    """Real roots on [0,1] of an n-coefficient polynomial (n <= 5): (roots, count, status)."""
    polys = np.zeros((5, 5))
    lens = np.zeros(5, np.int64)
    polys[0, :n] = coef[:n]
    level = 0
    while True:
        m = n if level == 0 else lens[level]
        while m > 1 and polys[level, m - 1] == 0:
            m -= 1
        lens[level] = m
        if m <= 2:
            break
        for i in range(1, m):
            polys[level + 1, i - 1] = i * polys[level, i]
        lens[level + 1] = m - 1
        level += 1
    critical = np.empty(0)
    ncrit = 0
    status = OK
    for lev in range(level, -1, -1):
        critical, ncrit, status = _solve_level(
            polys[lev], lens[lev], critical, ncrit, check and lev == 0
        )
        if status != OK:
            break
    return critical, ncrit, status


@njit(cache=True)
def _merge(starts, ends, count):
    order = np.argsort(starts[:count], kind="mergesort")
    s = starts[:count][order]
    e = ends[:count][order]
    for i in range(1, count):
        j = i
        while j > 0 and s[j] == s[j - 1] and e[j] < e[j - 1]:
            e[j], e[j - 1] = e[j - 1], e[j]
            j -= 1
    out = np.empty((count, 2))
    m = 0
    for i in range(count):
        if m > 0 and s[i] <= out[m - 1, 1]:
            out[m - 1, 1] = max(e[i], out[m - 1, 1])
        else:
            out[m, 0] = s[i]
            out[m, 1] = e[i]
            m += 1
    return out, m


@njit(cache=True)
def _range(px, py, vx, vy, ax, ay, duration, radius, starts, ends, count):
    """Append merged local contact intervals at starts/ends[count:]."""
    r2 = radius * radius
    if duration == 0:
        if px * px + py * py <= r2:
            starts[count] = 0.0
            ends[count] = 0.0
            count += 1
        return count, OK
    q = np.empty((2, 3))
    q[0, 0] = px
    q[0, 1] = vx * duration
    q[0, 2] = 0.5 * ax * duration**2
    q[1, 0] = py
    q[1, 1] = vy * duration
    q[1, 2] = 0.5 * ay * duration**2
    c = np.zeros(5)
    for d in range(2):
        a0, a1, a2 = q[d, 0], q[d, 1], q[d, 2]
        c[0] += a0 * a0
        c[1] += a0 * a1 + a1 * a0
        c[2] += a0 * a2 + a1 * a1 + a2 * a0
        c[3] += a1 * a2 + a2 * a1
        c[4] += a2 * a2
    c[0] -= r2
    scale = 1.0
    for i in range(5):
        if not math.isfinite(c[i]):
            return count, NONFINITE
        scale = max(scale, abs(c[i]))
    allzero = True
    for i in range(5):
        c[i] = c[i] / scale
        if c[i] != 0:
            allzero = False
    if allzero:
        starts[count] = 0.0
        ends[count] = duration
        return count + 1, OK
    roots, nr, status = _roots(c, 5, True)
    if status != OK:
        return count, status
    for k in range(nr):
        root = roots[k]
        if abs(_horner(c, 5, root)) > RESIDUAL_TOL:
            return count, ROOT_RESIDUAL
        rx = _horner(q[0], 3, root)
        ry = _horner(q[1], 3, root)
        if abs(rx * rx + ry * ry - r2) > scale * RESIDUAL_TOL:
            return count, RANGE_RESIDUAL
    allnodes = np.empty(nr + 2)
    allnodes[0] = 0.0
    allnodes[1] = 1.0
    for k in range(nr):
        allnodes[k + 2] = roots[k]
    nodes, nn = _sorted_unique(allnodes, nr + 2)
    base = count
    for k in range(nn - 1):
        left, right = nodes[k], nodes[k + 1]
        if _horner(c, 5, (left + right) / 2) < 0:
            starts[count] = left * duration
            ends[count] = right * duration
            count += 1
    n_iv = count
    for k in range(nr):
        t = roots[k] * duration
        covered = False
        for i in range(base, n_iv):
            if starts[i] - ROOT_TOL <= t <= ends[i] + ROOT_TOL:
                covered = True
        if not covered:
            starts[count] = t
            ends[count] = t
            count += 1
    n_iv = count
    for endpoint in (0.0, 1.0):
        if _horner(c, 5, endpoint) <= 0:
            t = endpoint * duration
            covered = False
            for i in range(base, n_iv):
                if starts[i] <= t <= ends[i]:
                    covered = True
            if not covered:
                starts[count] = t
                ends[count] = t
                count += 1
    out, m = _merge(starts[base:count], ends[base:count], count - base)
    for i in range(m):
        starts[base + i] = out[i, 0]
        ends[base + i] = out[i, 1]
    return base + m, OK


@njit(cache=True)
def _sweep(ta, da, pa, va, aa, tb, db, pb, vb, ab, horizon, radius, start_time):
    cap = 8 * (len(ta) + len(tb)) + 2 * MAX_LOCAL
    starts = np.empty(cap)
    ends = np.empty(cap)
    count = 0
    i = j = 0
    while i < len(ta) and j < len(tb):
        left = max(ta[i], tb[j], start_time)
        ea = ta[i] + da[i]
        eb = tb[j] + db[j]
        right = min(ea, eb, horizon)
        if right >= left:
            if not math.isfinite(right - left):
                return np.empty((0, 2)), 0, INVALID
            la = max(0.0, left - ta[i])
            lb = max(0.0, left - tb[j])
            pax = pa[i, 0] + va[i, 0] * la + 0.5 * aa[i, 0] * la * la
            pay = pa[i, 1] + va[i, 1] * la + 0.5 * aa[i, 1] * la * la
            pbx = pb[j, 0] + vb[j, 0] * lb + 0.5 * ab[j, 0] * lb * lb
            pby = pb[j, 1] + vb[j, 1] * lb + 0.5 * ab[j, 1] * lb * lb
            vax = va[i, 0] + aa[i, 0] * la
            vay = va[i, 1] + aa[i, 1] * la
            vbx = vb[j, 0] + ab[j, 0] * lb
            vby = vb[j, 1] + ab[j, 1] * lb
            if cap - count < MAX_LOCAL:
                cap *= 2
                ns = np.empty(cap)
                ne = np.empty(cap)
                ns[:count] = starts[:count]
                ne[:count] = ends[:count]
                starts, ends = ns, ne
            before = count
            count, status = _range(
                pax - pbx,
                pay - pby,
                vax - vbx,
                vay - vby,
                aa[i, 0] - ab[j, 0],
                aa[i, 1] - ab[j, 1],
                right - left,
                radius,
                starts,
                ends,
                count,
            )
            if status != OK:
                return np.empty((0, 2)), 0, status
            for k in range(before, count):
                starts[k] = left + starts[k]
                ends[k] = left + ends[k]
        if ea <= eb:
            i += 1
        if eb <= ea:
            j += 1
    out, m = _merge(starts, ends, count)
    return out, m, OK


def _raise(status):
    if status == INVALID:
        raise ValueError("Invalid contact duration/range")
    raise ContactUncertain(MESSAGES[status])


def range_intervals(position, velocity, acceleration, duration, radius):
    if not math.isfinite(duration) or duration < 0 or radius <= 0:
        raise ValueError("Invalid contact duration/range")
    starts = np.empty(MAX_LOCAL)
    ends = np.empty(MAX_LOCAL)
    count, status = _range(
        position[0],
        position[1],
        velocity[0],
        velocity[1],
        acceleration[0],
        acceleration[1],
        duration,
        radius,
        starts,
        ends,
        0,
    )
    if status != OK:
        _raise(status)
    return tuple((float(starts[i]), float(ends[i])) for i in range(count))


@lru_cache(maxsize=4096)
def _arrays(trajectory: AgentTrajectory, horizon: float):
    pieces = trajectory_pieces(trajectory, horizon)
    return (
        np.array([p.start_time for p in pieces], dtype=np.float64),
        np.array([p.duration for p in pieces], dtype=np.float64),
        np.array([p.position for p in pieces], dtype=np.float64).reshape(-1, 2),
        np.array([p.velocity for p in pieces], dtype=np.float64).reshape(-1, 2),
        np.array([p.acceleration for p in pieces], dtype=np.float64).reshape(-1, 2),
    )


def pair_sweep(first, second, horizon, radius, start_time):
    out, count, status = _sweep(
        *_arrays(first, horizon),
        *_arrays(second, horizon),
        float(horizon),
        float(radius),
        float(start_time),
    )
    if status != OK:
        _raise(status)
    return tuple((float(out[i, 0]), float(out[i, 1])) for i in range(count))
