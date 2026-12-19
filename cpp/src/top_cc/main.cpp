// top_cc: native TOP-CC baseline binary. See README.md in this directory for the contract.
#include <cstdlib>
#include <iostream>
#include <map>
#include <set>
#include <stdexcept>
#include <string>

#include "evaluate_mode.hpp"
#include "harness.hpp"
#include "matched_variant.hpp"

namespace {

using top_icc::cc::Options;

const char* kUsage =
    "usage: top_cc --instance PATH --output-dir DIR --comm-range R [--speed 3.0] [--seed 42]\n"
    "              [--max-seconds 600] [--max-cpu-seconds S] [--max-evaluations N] [--max-iterations N]\n"
    "              [--archive-size 40] [--algorithm unique_vis] [--connected-convoy-seed]\n"
    "              [--deadline-lead 0] [--matched] [--reward-only] [--compact-artifacts]\n";

double to_double(const std::string& flag, const std::string& v) {
  std::size_t used = 0;
  double d = std::stod(v, &used);
  if (used != v.size()) throw std::invalid_argument("invalid value for " + flag + ": " + v);
  return d;
}

long long to_int(const std::string& flag, const std::string& v) {
  std::size_t used = 0;
  long long d = std::stoll(v, &used);
  if (used != v.size()) throw std::invalid_argument("invalid value for " + flag + ": " + v);
  return d;
}

Options parse(int argc, char** argv) {
  static const std::set<std::string> value_flags = {
      "--instance", "--output-dir", "--comm-range", "--speed", "--seed", "--max-seconds", "--max-cpu-seconds",
      "--max-evaluations", "--max-iterations", "--archive-size", "--algorithm", "--deadline-lead"};
  static const std::set<std::string> bool_flags = {"--connected-convoy-seed", "--matched", "--reward-only",
                                                   "--compact-artifacts"};
  std::map<std::string, std::string> values;
  std::set<std::string> flags;
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i], value;
    bool inline_value = false;
    auto eq = arg.find('=');
    if (arg.rfind("--", 0) == 0 && eq != std::string::npos) {
      value = arg.substr(eq + 1);
      arg = arg.substr(0, eq);
      inline_value = true;
    }
    if (bool_flags.count(arg)) {
      if (inline_value) throw std::invalid_argument(arg + " takes no value");
      flags.insert(arg);
    } else if (value_flags.count(arg)) {
      if (!inline_value) {
        if (i + 1 >= argc) throw std::invalid_argument(arg + " requires a value");
        value = argv[++i];
      }
      values[arg] = value;
    } else {
      throw std::invalid_argument("unknown argument: " + arg);
    }
  }
  for (const char* required : {"--instance", "--output-dir", "--comm-range"})
    if (!values.count(required)) throw std::invalid_argument(std::string(required) + " is required");

  Options o;
  o.instance = values["--instance"];
  o.output_dir = values["--output-dir"];
  o.comm_range = to_double("--comm-range", values["--comm-range"]);
  if (values.count("--speed")) o.speed = to_double("--speed", values["--speed"]);
  if (values.count("--seed")) {
    long long seed = to_int("--seed", values["--seed"]);
    if (seed < 0) throw std::invalid_argument("--seed must be non-negative");
    o.seed = static_cast<std::uint64_t>(seed);
  }
  if (values.count("--max-seconds")) o.max_seconds = to_double("--max-seconds", values["--max-seconds"]);
  if (values.count("--max-cpu-seconds")) o.max_cpu_seconds = to_double("--max-cpu-seconds", values["--max-cpu-seconds"]);
  if (values.count("--max-evaluations")) o.max_evaluations = to_int("--max-evaluations", values["--max-evaluations"]);
  if (values.count("--max-iterations")) o.max_iterations = to_int("--max-iterations", values["--max-iterations"]);
  if (values.count("--archive-size")) o.archive_size = static_cast<int>(to_int("--archive-size", values["--archive-size"]));
  if (values.count("--algorithm")) o.algorithm = values["--algorithm"];
  if (values.count("--deadline-lead")) o.deadline_lead = to_double("--deadline-lead", values["--deadline-lead"]);
  o.connected_convoy_seed = flags.count("--connected-convoy-seed") > 0;
  o.matched = flags.count("--matched") > 0;
  o.reward_only = flags.count("--reward-only") > 0;
  o.compact_artifacts = flags.count("--compact-artifacts") > 0;

  if (o.reward_only && !o.matched) throw std::invalid_argument("--reward-only requires --matched");
  if (o.algorithm == "multi_vis") throw std::invalid_argument("--algorithm multi_vis is not supported by top_cc");
  if (o.algorithm != "unique_vis") throw std::invalid_argument("unknown algorithm: " + o.algorithm);
  if (o.speed <= 0) throw std::invalid_argument("--speed must be positive");
  if (o.archive_size < 1) throw std::invalid_argument("--archive-size must be positive");
  if (o.max_seconds <= 0) throw std::invalid_argument("--max-seconds must be positive");
  return o;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    for (int i = 1; i < argc; ++i)
      if (std::string(argv[i]) == "--help" || std::string(argv[i]) == "-h") {
        std::cout << kUsage;
        return 0;
      }
    for (int i = 1; i < argc; ++i) if (std::string(argv[i]) == "--evaluate-solutions") return top_icc::cc::evaluate_solutions_main(argc, argv);
    Options options = parse(argc, argv);
    if (options.matched) {
      top_icc::cc::MatchedVariant matched(options.reward_only);
      return top_icc::cc::run_top_cc(options, matched);
    }
    top_icc::cc::Variant native;
    return top_icc::cc::run_top_cc(options, native);
  } catch (const std::exception& e) {
    std::cerr << "top_cc: error: " << e.what() << "\n" << kUsage;
    return 2;
  }
}
