"""Minimal per-run record: identification, effort, counters, checkpoints, final front (one JSON object).

merge_minimal builds it from the solver's --record-mode minimal JSON; slim_record builds the same record from a full result JSON
(reference for --record-mode check validation). Definitions are stored in the record.
"""
import gzip, hashlib, json, re
from pathlib import Path

CHECKPOINT_STEP = 30.0
DEFINITIONS = {
    "checkpoint_clock": "seconds of search wall time since search start (process is single-threaded and not oversubscribed: CPU ~ wall); "
                        "state of the last completed iteration at or before each multiple of 30 s",
    "hypervolume": "archive hypervolume in (reward, mean completion time), normalized by the solver as in the paper (reference point (1,1))",
    "elite_expansions": "iterations whose base was the elite",
    "duplicates": "perturbation (ruin-and-recreate) attempts rejected as already-seen solutions",
    "expansions_with_retry": "iterations in which at least one duplicate perturbation was retried",
    "successful_retries": "iterations with retries whose last attempt produced an evaluated solution",
    "expansions_returned_to_base": "iterations whose perturbation yielded no usable solution (local search started from the base)",
    "repair_evaluations": "exact evaluations spent in communication-repair families",
    "max_budget_fraction": "largest fraction of the individual budget used by any agent (route length / distance budget, or completion time / time budget)",
    "front_encoding": "per agent, interior visits in order: ['T', task_id, speed_fraction] or ['W', x, y, speed_fraction]; "
                      "speed_fraction = max over axes of |v|/Vmax at the visit; speed fractions and waypoint coordinates are stored at full double precision (shortest round-trip digits); START/END omitted (fixed by the instance)",
    "hardware": "instance_type: EC2 instance type when the EC2 metadata service answers, otherwise the machine model identifier (macOS hw.model / Linux DMI product name); cpu_model: CPU brand string",
}

def _fraction(velocity, limit):
    return max(abs(velocity[0]) / limit[0], abs(velocity[1]) / limit[1])

_HARDWARE = None

def hardware_info():
    """Machine instance type (EC2 type if available, else model identifier) and CPU model; cached."""
    global _HARDWARE
    if _HARDWARE is not None:
        return _HARDWARE
    import platform, subprocess, urllib.request
    def sh(*cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip() or None
        except Exception:
            return None
    info = {"instance_type": None, "instance_type_source": None, "cpu_model": None}
    if platform.system() == "Darwin":
        info["cpu_model"] = sh("sysctl", "-n", "machdep.cpu.brand_string")
        info["instance_type"], info["instance_type_source"] = sh("sysctl", "-n", "hw.model"), "hw.model"
    else:
        try:
            info["cpu_model"] = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.lower().startswith(("model name", "hardware"))), None)
        except OSError:
            pass
        try:
            info["instance_type"], info["instance_type_source"] = open("/sys/devices/virtual/dmi/id/product_name").read().strip(), "dmi"
        except OSError:
            pass
    try:
        req = urllib.request.Request("http://169.254.169.254/latest/api/token", method="PUT", headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"})
        token = urllib.request.urlopen(req, timeout=0.3).read().decode()
        req = urllib.request.Request("http://169.254.169.254/latest/meta-data/instance-type", headers={"X-aws-ec2-metadata-token": token})
        info["instance_type"], info["instance_type_source"] = urllib.request.urlopen(req, timeout=0.3).read().decode(), "ec2-imds"
    except Exception:
        pass
    _HARDWARE = info
    return info

def parse_time_output(text):
    """Parse `/usr/bin/time -l` (macOS) or `-v` (Linux) output appended to stderr."""
    out = {}
    m = re.search(r"([\d.]+)\s+real\s+([\d.]+)\s+user\s+([\d.]+)\s+sys", text)
    if m:
        out["wall_seconds"], out["cpu_user_seconds"], out["cpu_sys_seconds"] = map(float, m.groups())
        out["cpu_seconds"] = out["cpu_user_seconds"] + out["cpu_sys_seconds"]
    m = re.search(r"(\d+)\s+maximum resident set size", text)
    if m:
        out["max_rss_mb"] = round(int(m.group(1)) / 2**20, 1)
    m = re.search(r"User time \(seconds\):\s*([\d.]+)\s+System time \(seconds\):\s*([\d.]+)", text)
    if m:
        out["cpu_user_seconds"], out["cpu_sys_seconds"] = map(float, m.groups())
        out["cpu_seconds"] = out["cpu_user_seconds"] + out["cpu_sys_seconds"]
    m = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", text)
    if m:
        out["max_rss_mb"] = round(int(m.group(1)) / 2**10, 1)
    return out

def slim_record(result, meta, run):
    cfg, st, prob = result["config"], result["statistics"], result["problem"]
    cps = st["time_checkpoints"]; final = cps[-1]
    oc = st["operator_counts"]; sel = st["selection_history"]
    shaken = len(sel) if cfg["ruin_recreate_enabled"] else 0
    ruin = oc.get("ruin_recreate", {})
    retried = [r for r in sel if r.get("shake_retry_count", 0) > 0]
    budget_key = "distance_budget" if prob["budget_unit"] == "distance" else "time_budget"
    budgets = [a[budget_key] for a in prob["agents"]]
    limits = [a["velocity_axis_limit"] for a in prob["agents"]]
    horizon = cfg["max_seconds"] if cfg.get("max_cpu_seconds") is None else cfg["max_cpu_seconds"]
    history = st["objective_history"]
    checkpoints, j = [], -1
    for k in range(1, int(horizon // CHECKPOINT_STEP) + 1):
        t = k * CHECKPOINT_STEP
        while j + 1 < len(history) and history[j + 1]["elapsed_seconds"] <= t:
            j += 1
        row = history[j] if j >= 0 else None
        checkpoints.append({"t": t, "best_reward": row["maximum_reward"] if row else None, "front_size": len(row["objectives"]) if row else None,
                            "hypervolume": row["hypervolume"] if row else None})
    front = []
    for s in result["front"]:
        if not s["feasible"]:
            continue
        usage = s["route_lengths"] if prob["budget_unit"] == "distance" else s["completion_times"]
        routes = []
        for agent, route in enumerate(s["routes"]):
            items = []
            for v in route:
                if v["kind"] == "TASK":
                    items.append(["T", v["task_id"], _fraction(v["velocity"], limits[agent])])
                elif v["kind"] == "FREE":
                    items.append(["W", v["position"][0], v["position"][1], _fraction(v["velocity"], limits[agent])])
            routes.append(items)
        front.append({"reward": s["reward"], "mean_completion_time": s["mean_completion_time"],
                      "max_budget_fraction": round(max(u / b for u, b in zip(usage, budgets)), 6), "routes": routes})
    return {
        "identification": {**meta, "solver": "topcc", "commit": run.get("commit"), "binary_sha256": run.get("binary_sha256"),
                           "command": run.get("command"), "config": cfg, "seed": cfg["seed"], "relay_policy": cfg["relay_policy"],
                           "free_waypoints": cfg["free_moves_enabled"], "instance_name": prob["name"], "budget_unit": prob["budget_unit"],
                           "tasks": len(prob["tasks"]), "agents": len(prob["agents"]), **hardware_info()},
        "effort": {"cpu_seconds": run.get("cpu_seconds"), "wall_seconds": run.get("wall_seconds"),
                   "search_wall_seconds": final["observed_elapsed_seconds"], "iterations": st["iterations"],
                   "exact_evaluations": st["exact_evaluations"], "generated_candidates": st["generated"], "stop_reason": final["kind"],
                   "status": result["status"], "max_rss_mb": run.get("max_rss_mb"), "exit_code": run.get("exit_code", 0)},
        "counters": {
            "repair": {"calls": st.get("communication_repair_calls", 0), "reduced_cv": st.get("communication_repair_reduced", 0),
                       "zeroed_cv": st.get("communication_repair_zeroed", 0),
                       "repair_evaluations": sum(v.get("exact_evaluations", 0) for k, v in oc.items() if k.startswith("communication_repair"))},
            "perturbation": {"elite_expansions": sum(r["source"] == "elite" for r in sel), "duplicates": ruin.get("cache_hits", 0),
                             "expansions_with_retry": len(retried),
                             "successful_retries": sum(bool(r["shake_attempts"][-1]["evaluated"]) for r in retried),
                             "expansions_returned_to_base": max(0, shaken - ruin.get("valid", 0))}},
        "checkpoints": checkpoints,
        "front": front,
        "definitions": DEFINITIONS,
    }

def merge_minimal(minimal, meta, run):
    """Final record from the solver's own minimal record (--record-mode minimal): same structure as slim_record()."""
    cfg, eff = minimal["config"], minimal["effort"]
    prob = minimal["problem"]
    return {
        "identification": {**meta, "solver": "topcc", "commit": run.get("commit"), "binary_sha256": run.get("binary_sha256"),
                           "command": run.get("command"), "config": cfg, "seed": cfg["seed"], "relay_policy": cfg["relay_policy"],
                           "free_waypoints": cfg["free_moves_enabled"], "instance_name": prob["name"], "budget_unit": prob["budget_unit"],
                           "tasks": prob["tasks"], "agents": prob["agents"], **hardware_info()},
        "effort": {"cpu_seconds": run.get("cpu_seconds"), "wall_seconds": run.get("wall_seconds"),
                   "search_wall_seconds": eff["search_wall_seconds"], "iterations": eff["iterations"],
                   "exact_evaluations": eff["exact_evaluations"], "generated_candidates": eff["generated_candidates"],
                   "stop_reason": eff["stop_reason"], "status": eff["status"], "max_rss_mb": run.get("max_rss_mb"),
                   "exit_code": run.get("exit_code", 0)},
        "counters": minimal["counters"],
        "checkpoints": minimal["checkpoints"],
        "front": minimal["front"],
        "definitions": DEFINITIONS,
    }

def write_record(path, record):
    with gzip.GzipFile(path, "wb", compresslevel=9, mtime=0) as f:
        f.write(json.dumps(record, separators=(",", ":"), allow_nan=False).encode())
