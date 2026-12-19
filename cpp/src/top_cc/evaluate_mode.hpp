// --evaluate-solutions FILE: evaluates fixed solution matrices with the same evaluators and metrics as a run
// (equivalence validation, see README "Equivalence protocol"). No search is performed.
#pragma once

namespace top_icc::cc {

// Input JSON: {"instance": PATH, "comm_range": R, "speed": S, "matched": bool, "reward_only": bool,
//              "solutions": [ [[agent row of task values] ...], ... ]}. Writes a JSON array of results to
// stdout, or to the file given by `--output FILE`. Returns the process exit status.
int evaluate_solutions_main(int argc, char** argv);

}  // namespace top_icc::cc
