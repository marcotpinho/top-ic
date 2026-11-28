"""Independent polynomial audit of serialized physical trajectories."""

from itertools import combinations
from math import hypot, log10, sqrt

import numpy as np
from scipy.integrate import quad


def state(trajectory, time):
    if time >= trajectory["completion_time"]:
        return np.asarray(trajectory["end"]["position"]), np.zeros(2), np.zeros(2)
    for piece in trajectory["pieces"]:
        dt = time - piece["start_time"]
        if 0 <= dt <= piece["duration"]:
            p, v, a = (np.asarray(piece[key]) for key in ("position", "velocity", "acceleration"))
            return p + v * dt + a * dt * dt / 2, v + a * dt, a
    return np.asarray(trajectory["start"]["position"]), np.asarray(trajectory["start"]["velocity"]), np.zeros(2)


def roots(coefficients, duration):
    c = np.trim_zeros(np.asarray(coefficients), "b")
    if len(c) < 2:
        return []
    return [float(x.real) for x in np.polynomial.polynomial.polyroots(c) if abs(x.imag) < 1e-7 and 0 < x.real < duration]


def connected(count, edges):
    reached = {0}
    while True:
        added = {b for a, b in edges if a in reached} | {a for a, b in edges if b in reached}
        updated = reached | added
        if updated == reached:
            return len(reached) == count
        reached = updated


def audit(solution, problem, gamma, tc=0, tx_power=-30, exponent=2, min_distance=0.1, allow_velocity_jumps=False, relay_policy="full"):
    if relay_policy not in ("direct", "simultaneous", "full"):
        raise ValueError("Unknown relay policy")
    trajectories = solution["trajectories"]
    motion_valid = True
    for agent, trajectory in enumerate(trajectories):
        previous_p = np.asarray(trajectory["start"]["position"])
        previous_v = np.asarray(trajectory["start"]["velocity"])
        elapsed = 0.0
        limits = problem["agents"][agent]
        vmax = np.asarray(limits.get("velocity_axis_limit", [float("inf"), float("inf")]))
        amax = np.asarray(limits.get("acceleration_axis_limit", [float("inf"), float("inf")]))
        for piece in trajectory["pieces"]:
            p, v, a = (np.asarray(piece[key]) for key in ("position", "velocity", "acceleration"))
            duration = piece["duration"]
            motion_valid &= duration >= 0 and abs(piece["start_time"] - elapsed) < 1e-5
            motion_valid &= bool(np.max(np.abs(p - previous_p)) < 1e-5)
            if not allow_velocity_jumps:
                motion_valid &= bool(np.max(np.abs(v - previous_v)) < 1e-5 and np.all(np.abs(a) <= amax + 1e-5))
            motion_valid &= bool(np.all(np.abs(v) <= vmax + 1e-5) and np.all(np.abs(v + a * duration) <= vmax + 1e-5))
            previous_p, previous_v = p + v * duration + a * duration * duration / 2, v + a * duration
            elapsed += duration
        motion_valid &= abs(elapsed - trajectory["completion_time"]) < 1e-5
        motion_valid &= bool(np.max(np.abs(previous_p - np.asarray(trajectory["end"]["position"]))) < 1e-5)
    horizon = max(t["completion_time"] for t in trajectories)
    boundaries = sorted({0.0, horizon, *(p["start_time"] for t in trajectories for p in t["pieces"]), *(p["start_time"] + p["duration"] for t in trajectories for p in t["pieces"])})
    polynomials = []
    maximum_distance = 0.0
    for left, right in zip(boundaries, boundaries[1:]):
        duration = right - left
        if duration <= 1e-10:
            continue
        rows = []
        for first, second in combinations(range(len(trajectories)), 2):
            middle = (left + right) / 2
            pa, va, aa = state(trajectories[first], middle)
            pb, vb, ab = state(trajectories[second], middle)
            offset = middle - left
            pa, pb = pa - va * offset + aa * offset * offset / 2, pb - vb * offset + ab * offset * offset / 2
            va, vb = va - aa * offset, vb - ab * offset
            q = [np.array([pa[d] - pb[d], va[d] - vb[d], (aa[d] - ab[d]) / 2]) for d in range(2)]
            coefficients = sum((np.convolve(axis, axis) for axis in q), np.zeros(5))
            nodes = [0, duration, *roots([i * coefficients[i] for i in range(1, 5)], duration)]
            maximum_distance = max(maximum_distance, max(0.0, max(np.polynomial.polynomial.polyval(t, coefficients) for t in nodes)) ** 0.5)
            rows.append((first, second, coefficients))
        polynomials.append((left, right, rows))

    def graph_intervals(radius):
        contacts = []
        checks = []
        for left, right, rows in polynomials:
            events = {0.0, right - left}
            for _, _, coefficients in rows:
                shifted = coefficients.copy()
                shifted[0] -= radius * radius
                events.update(roots(shifted, right - left))
            events = sorted(events)
            for a, b in zip(events, events[1:]):
                middle = (a + b) / 2
                edges = [(i, j) for i, j, c in rows if np.polynomial.polynomial.polyval(middle, c) <= radius * radius + 1e-10]
                checks.append(connected(len(trajectories), edges))
                contacts.append((left + a, left + b, edges))
        return all(checks), contacts

    radius = 10 ** ((tx_power - gamma) / (10 * exponent))
    continuous, intervals = graph_intervals(radius)
    clocks = np.zeros((len(trajectories), len(trajectories)))
    peaks = np.zeros_like(clocks)

    def update_clock(time, edges):
        np.fill_diagonal(clocks, time)
        if relay_policy == "direct":
            for first, second in edges:
                clocks[first, second] = time
                clocks[second, first] = time
            return
        groups = [{agent} for agent in range(len(trajectories))]
        for first, second in edges:
            merged = groups[first] | groups[second]
            for agent in merged:
                groups[agent] = merged
        for group in {tuple(sorted(group)) for group in groups}:
            if relay_policy == "full":
                clocks[list(group), :] = np.max(clocks[list(group), :], axis=0)
            else:
                clocks[np.ix_(group, group)] = time

    for left, right, edges in intervals:
        for time in (left, right):
            update_clock(time, edges)
            peaks = np.maximum(peaks, time - clocks)
        next_ages = right - clocks
        np.fill_diagonal(next_ages, 0)
        peaks = np.maximum(peaks, next_ages)
    high = 0.0
    for left, right, polynomials_at_time in polynomials:
        duration = right - left
        candidates = {0.0, duration}
        for _, _, coefficients in polynomials_at_time:
            candidates.update(roots([i * coefficients[i] for i in range(1, 5)], duration))
        for first, second in combinations(polynomials_at_time, 2):
            candidates.update(roots(first[2] - second[2], duration))
        for time in candidates:
            edges = sorted((max(0.0, np.polynomial.polynomial.polyval(time, c)), a, b) for a, b, c in polynomials_at_time)
            groups = [{agent} for agent in range(len(trajectories))]
            bottleneck = 0.0
            for distance_squared, a, b in edges:
                if groups[a] != groups[b]:
                    merged = groups[a] | groups[b]
                    for agent in merged:
                        groups[agent] = merged
                    bottleneck = distance_squared
            high = max(high, sqrt(bottleneck))
    lengths = [sum(hypot(b["position"][0] - a["position"][0], b["position"][1] - a["position"][1]) for a, b in zip(route, route[1:])) for route in solution["routes"]]
    flown = [sum(quad(lambda time: hypot(*(np.asarray(piece["velocity"]) + np.asarray(piece["acceleration"]) * time)), 0, piece["duration"])[0] for piece in trajectory["pieces"]) for trajectory in trajectories]
    visited = {visit["task_id"] for route in solution["routes"] for visit in route if visit["kind"] == "TASK"}
    budgets = [a.get("distance_budget", a.get("time_budget")) for a in problem["agents"]]
    usage = lengths if problem["budget_unit"] == "distance" else [t["completion_time"] for t in trajectories]
    cv = float(np.maximum(peaks - tc, 0).sum())
    return {"motion_valid": bool(motion_valid), "reward": sum(t["reward"] for t in problem["tasks"] if t["id"] in visited), "route_lengths": lengths, "actual_flown_lengths": flown, "completion_times": [t["completion_time"] for t in trajectories], "budget_valid": all(x <= y + 1e-7 for x, y in zip(usage, budgets)), "continuous_network_connected": continuous, "peak_staleness": float(peaks.max()), "cv": cv, "minimum_pair_rssi": tx_power - 10 * exponent * log10(max(maximum_distance, min_distance)), "minimum_network_rssi": tx_power - 10 * exponent * log10(max(high, min_distance)), "contact_intervals": intervals, "recurrence_bound": tc, "relay_policy": relay_policy}
