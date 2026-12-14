"""Inventory the official Chao archives and prepare deterministic campaign selections."""

import argparse
import csv
import hashlib
import json
import math
import re
import zipfile
from pathlib import Path


from script_paths import TOPICC_ROOT as ROOT
SOURCE_URL = "https://www.mech.kuleuven.be/en/mim/op/instances/ChaoTOP4"
SECONDARY_URL = "https://www.leandro-coelho.com/team-orienteering-problem/"
FORMAT_URL = "https://www.mech.kuleuven.be/en/mim/op/instances/TOPformat"
SISR_URL = "https://github.com/hankarudova/open-source-sisr-routing/tree/top"
SISR_COMMIT = "90e1f7d8a2cb45447a8ad82f33515cc339f523e2"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_instance(name, raw, source, source_sha):
    lines = raw.decode("utf-8-sig").splitlines()
    if len(lines) < 5:
        raise ValueError(f"{source}: too few lines")
    vertices = int(lines[0].split()[-1])
    agents = int(lines[1].split()[-1])
    budget = float(lines[2].split()[-1])
    points = [tuple(map(float, line.split()[:3])) for line in lines[3:] if line.strip()]
    if len(points) != vertices:
        raise ValueError(f"{source}: declared {vertices} vertices, found {len(points)}")
    if points[0][2] != 0 or points[-1][2] != 0:
        raise ValueError(f"{source}: endpoints must have zero reward")
    diameter = max(math.dist((a[0], a[1]), (b[0], b[1])) for a in points for b in points)
    return {
        "id": Path(name).stem,
        "family": re.match(r"p(\d+)", Path(name).stem).group(1),
        "agents": agents,
        "vertices": vertices,
        "tasks": vertices - 2,
        "start": [points[0][0], points[0][1]],
        "destination": [points[-1][0], points[-1][1]],
        "points": [[point[0], point[1], point[2]] for point in points],
        "reward_total": sum(point[2] for point in points[1:-1]),
        "distance_budget": budget,
        "diameter": diameter,
        "budget_to_diameter": budget / diameter if diameter else None,
        "units": "source coordinates and budget; Euclidean distance, no rounding",
        "source": source,
        "sources": [{"source": source, "archive_sha256": source_sha, "instance_sha256": sha256(raw)}],
        "source_sha256": source_sha,
        "instance_sha256": sha256(raw),
        "semantic_fingerprint": sha256(json.dumps({"vertices": vertices, "agents": agents, "budget": budget, "points": points}, separators=(",", ":")).encode()),
    }


def read_official_instances():
    records = {}
    archives = []
    official = ROOT / "benchmarks/chao/official"
    archive_paths = sorted(official.glob("ChaoTOP*.zip")) + [ROOT / "benchmarks/chao/secondary/TOP-Instances-and-Solutions_Final.zip"]
    for archive in archive_paths:
        if not archive.exists():
            continue
        archive_bytes = archive.read_bytes()
        archives.append({"path": str(archive.relative_to(ROOT)), "sha256": sha256(archive_bytes)})
        with zipfile.ZipFile(archive) as zf:
            members = []
            for n in zf.namelist():
                if not n.endswith(".txt"):
                    continue
                if archive.name.startswith("ChaoTOP"):
                    members.append(n)
                elif re.search(r"Chao et al\., \(1996\)/Set [1-7]/p[1-7]\.[234]\.[a-z]\.txt$", n):
                    members.append(n)
            for member in sorted(members):
                raw = zf.read(member)
                name = Path(member).name
                source = f"{archive.relative_to(ROOT)}#{member}"
                rec = parse_instance(name, raw, source, sha256(archive_bytes))
                old = records.get(rec["id"])
                if old and old["instance_sha256"] != rec["instance_sha256"]:
                    if old["semantic_fingerprint"] != rec["semantic_fingerprint"]:
                        old.setdefault("source_discrepancies", []).append({"source": source, "semantic_fingerprint": rec["semantic_fingerprint"], "instance_sha256": rec["instance_sha256"]})
                    old["sources"].extend(rec["sources"])
                elif old:
                    old["sources"].extend(rec["sources"])
                else:
                    records[rec["id"]] = rec
    return sorted(records.values(), key=lambda x: x["id"]), archives


def pilot_select(records, count=16):
    groups = {}
    for rec in records:
        groups.setdefault((int(rec["family"]), rec["agents"]), []).append(rec)
    keys = sorted(groups)
    ranked = {key: sorted(rows, key=lambda r: (r["budget_to_diameter"], r["id"])) for key, rows in groups.items()}
    families = sorted({int(r["family"]) for r in records})
    all_agents = sorted({r["agents"] for r in records})
    selected = []
    for family_index, family in enumerate(families):
        agent = all_agents[family_index % len(all_agents)]
        rows = ranked[(family, agent)]
        selected.append(rows[len(rows) // 2])
    while len(selected) < count:
        progressed = False
        for family in families:
            for agent in all_agents:
                rows = ranked.get((family, agent), [])
                if rows and not any(r["family"] == str(family) and r["agents"] == agent for r in selected):
                    rank = (family + agent) % 3
                    idx = (0, len(rows) // 2, len(rows) - 1)[rank]
                    selected.append(rows[idx])
                    progressed = True
                    break
            if len(selected) >= count:
                break
        if not progressed:
            break
    return sorted(selected, key=lambda r: (int(r["family"]), r["agents"], r["id"]))


def select_confirmatory(records, csv_path):
    with csv_path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    by_key = {}
    for row in rows:
        by_key.setdefault(row["instance_id"], {})[row["regime"]] = float(row["reward"])
    scores = []
    for rec in records:
        values = by_key.get(rec["id"], {})
        if "C0" not in values or "Off" not in values:
            continue
        denom = values["Off"] - values["C0"]
        sensitivity = denom / max(1.0, rec["reward_total"])
        scores.append((rec, sensitivity))
    if len(scores) < 5:
        raise ValueError("need C0 and Off rewards for at least five distinct Chao instances")
    ordered = sorted(scores, key=lambda pair: (pair[1], pair[0]["id"]))
    targets = [0, round((len(ordered) - 1) / 2), len(ordered) - 1]
    chosen = [ordered[i] for i in targets]
    for target_quantile in (0.25, 0.75):
        if len(chosen) >= 5:
            break
        target_rank = target_quantile * (len(ordered) - 1)
        existing_families = {pair[0]["family"] for pair in chosen}
        existing_agents = {pair[0]["agents"] for pair in chosen}
        candidates = [pair for pair in ordered if pair not in chosen]
        chosen.append(min(candidates, key=lambda pair: (-int(pair[0]["agents"] not in existing_agents), -int(pair[0]["family"] not in existing_families), abs(ordered.index(pair) - target_rank), pair[0]["id"])))
    return [{"id": r["id"], "family": r["family"], "agents": r["agents"], "sensitivity_reward_off_minus_c0_per_total_reward": score} for r, score in chosen]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "results/manifests")
    parser.add_argument("--select-confirmatory", type=Path)
    args = parser.parse_args()
    output = args.output if args.output.is_absolute() else ROOT / args.output
    output.mkdir(parents=True, exist_ok=True)
    records, archives = read_official_instances()
    discrepancies = [{"id": r["id"], "sources": r.get("sources", []), "differing_source_values": r["source_discrepancies"]} for r in records if r.get("source_discrepancies")]
    for rec in records:
        direct_distance = math.dist(rec["start"], rec["destination"])
        retained = [point for point in rec["points"][1:-1] if math.dist(rec["start"], point[:2]) + math.dist(point[:2], rec["destination"]) <= rec["distance_budget"] + 1e-9]
        if direct_distance > rec["distance_budget"] + 1e-9:
            rec["sisr_compatibility"] = {"status": "infeasible_direct_depot_path", "reason": "direct start-to-end Euclidean distance exceeds Tmax", "retained_tasks": len(retained)}
        elif not retained:
            rec["sisr_compatibility"] = {"status": "trivial_optimum_reward_zero", "reason": "no task is individually reachable; zero reward is certifiable", "retained_tasks": 0}
        elif len(retained) < 4:
            rec["sisr_compatibility"] = {"status": "unsupported_postfilter_small_instance", "reason": "upstream KNN preprocessing requires at least four retained tasks", "retained_tasks": len(retained)}
        else:
            rec["sisr_compatibility"] = {"status": "supported", "retained_tasks": len(retained)}
        input_data = {"schema_version": 2, "budget_unit": "distance", "coordinate_unit": "source Euclidean units mapped to metres by TOP-ICC convention; source states no physical unit", "name": f"chao-{rec['id']}", "start": rec["start"], "end": rec["destination"], "tasks": [{"id": f"chao-{i:03d}", "position": [x, y], "reward": reward} for i, (x, y, reward) in enumerate(rec["points"][1:-1], 1)], "agents": [{"distance_budget": rec["distance_budget"], "velocity_axis_limit": [3.0, 3.0], "acceleration_axis_limit": [1.5, 1.5], "initial_velocity": [0.0, 0.0]} for _ in range(rec["agents"])]}
        input_data["source_metadata"] = {"format": "Chao TOP n/N, m/P, tmax/Tmax", "source_files": [s["source"] for s in rec["sources"]], "source_file_sha256": [s["instance_sha256"] for s in rec["sources"]], "velocity_acceleration_status": "provisional common defaults; freeze after pilot"}
        input_path = ROOT / "maps/chao/official" / f"{rec['id']}.json"
        input_path.parent.mkdir(parents=True, exist_ok=True)
        input_bytes = (json.dumps(input_data, indent=2) + "\n").encode()
        input_path.write_bytes(input_bytes)
        rec["topicc_input"] = str(input_path.relative_to(ROOT))
        rec["topicc_input_sha256"] = sha256(input_bytes)
    manifest = {
        "dataset": "Chao, Golden and Wasil Team Orienteering Problem instances",
        "source_url": SOURCE_URL,
        "format_url": FORMAT_URL,
        "format_convention": "n N / m P / tmax Tmax, followed by x y score; first and last rows are start/end; Euclidean distance; no rounding",
        "coordinate_unit": "Chao publishes Euclidean coordinates and route-distance Tmax but no physical unit; converted schema maps source units to metres by explicit TOP-ICC modelling convention.",
        "secondary_source_url": SECONDARY_URL,
        "license_status": "No dataset license/redistribution terms located for either data source; retain source attribution and archive provenance, and verify terms before redistribution.",
        "archives": archives,
        "instance_count": len(records),
        "families": {family: sum(row["family"] == family for row in records) for family in sorted({row["family"] for row in records})},
        "sisr_compatibility": {status: sum(row["sisr_compatibility"]["status"] == status for row in records) for status in ("supported", "unsupported_postfilter_small_instance", "trivial_optimum_reward_zero", "infeasible_direct_depot_path")},
        "source_audit": {"duplicate_id_count": sum(len(r["sources"]) > 1 for r in records), "semantic_discrepancy_count": len(discrepancies), "semantic_discrepancies": discrepancies, "independent_archive_sha256": next((a["sha256"] for a in archives if "TOP-Instances-and-Solutions_Final" in a["path"]), None)},
        "records": records,
        "sisr_top": {"repository": SISR_URL, "branch_commit": SISR_COMMIT, "license": "Apache-2.0 per upstream repository metadata", "paper": "Pajerský, Sobotka, Rudová, Open-Source Implementation of Slack Induction by String Removals for Routing and Orienteering Problems, CPAIOR 2026, DOI 10.1007/978-3-032-27242-3_22", "status": "source identified; not present in local project checkouts; build, input/output compatibility, and anytime logging remain unverified"},
        "data_notes": ["KU Leuven archive members are primary when present; all seven-family entries are cross-checked by semantic values against the Coelho archive.", "The five legacy benchmarks/chao/{1..5}.txt probes are excluded because their headers disagree with point counts.", "No Chao instance is filtered based on communication sensitivity or solver output."]
    }
    (output / "chao-dataset.json").write_text(json.dumps(manifest, indent=2) + "\n")
    pilot = pilot_select(records, 18)
    pilot_manifest = {"selection": "Deterministic stratified sample: cover each family, cycle agent-count strata, then add one further family × agent-count stratum per family in stable order; choose median budget-to-diameter values for the first pass and cycle low/median/high values afterward. No solver outcomes used.", "count": len(pilot), "records": [{"id": r["id"], "family": r["family"], "agents": r["agents"], "budget_to_diameter": r["budget_to_diameter"], "instance_sha256": r["instance_sha256"], "source": r["source"], "topicc_input": r["topicc_input"]} for r in pilot]}
    (output / "chao-pilot.json").write_text(json.dumps(pilot_manifest, indent=2) + "\n")
    with (output / "chao-inventory.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    temporal_paths = [ROOT / f"maps/scenarios/{name}.json" for name in ("01_post_disaster", "02_wildfire_front", "03_pipeline_corridor", "04_energy_farm", "05_agriculture")]
    temporal = []
    for path in temporal_paths:
        data = json.loads(path.read_text())
        if data.get("budget_unit") != "seconds" or not all("time_budget" in agent for agent in data["agents"]):
            raise ValueError(f"temporal scenario needs explicit time limits: {path}")
        temporal.append({"id": data["name"], "path": str(path.relative_to(ROOT)), "sha256": sha256(path.read_bytes()), "budget_unit": data["budget_unit"], "agents": len(data["agents"]), "time_budgets": [agent["time_budget"] for agent in data["agents"]], "provenance": "Existing TOP-ICC application scenario; time limits retained as authored; no conversion from Chao tmax."})
    (output / "chao-temporal-sample.json").write_text(json.dumps({"count": len(temporal), "selection": "First five authored temporal scenarios in stable ID order, all with explicit seconds budgets.", "instances": temporal}, indent=2) + "\n")
    if args.select_confirmatory:
        selected = select_confirmatory(records, args.select_confirmatory)
        (output / "chao-confirmatory.json").write_text(json.dumps({"selection": "Deterministically select minimum, median, and maximum reward sensitivity (Off-C0), then fill by family medians and ID tie-breaks; requires broad-campaign C0/Off rewards.", "source_results": str(args.select_confirmatory), "selected": selected}, indent=2) + "\n")
    print(json.dumps({"instance_count": len(records), "pilot_ids": [r["id"] for r in pilot], "output": str(output)}, indent=2))


if __name__ == "__main__":
    main()
