"""Complete native and matched TOP-CC export bundles using saved results."""

import json
import sys
from pathlib import Path

from campaign_validate import native_solution
from topcc.core.visualization.viz_animation import save_path_animation
from topcc.core.visualization.viz import draw_solution_paths


def main():
    output = Path(sys.argv[1])
    data = json.loads((output / "result.json").read_text())
    problem = json.loads(Path(data["instance"]).read_text())
    best = data.get("best_connected")
    if best:
        solution = best.get("kinematic_solution")
        if solution is None:
            solution = native_solution(best, problem)
            solution.update(reward=best["reward"], objectives=(-best["reward"], best["mean_completion_time"]), first_visitors=[])
        draw_solution_paths(problem, solution, data["algorithm"], output / "agent-paths.png")
        save_path_animation(problem, solution, output / "paths-animation.gif", fps=5, playback_seconds=3)
    source = output / "supervisor.log"
    if source.exists():
        (output / "run.log").write_text(source.read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
