// Command-line interface (mirrors core/application/main.py, including argparse's parsing and error behaviour).
#pragma once
#include <optional>
#include <string>
#include <vector>

#include "config.hpp"
#include "record_mode.hpp"

namespace top_icc {

struct CliArgs {
  bool campaign_output = false;
  std::string instance;  // empty: built-in smoke map
  std::string output;    // empty: do not save
  Config config;
  RecordMode record_mode = RecordMode::Full;  // CLI-only, not a Config field
  bool speed_fractions_default_int = true;  // --speed-fractions not given (Python default list ends with int 1)
};

struct CliOutcome {
  bool run = false;       // true: arguments parsed and the search should run
  int exit_code = 0;      // when !run
  std::string out, err;   // text for stdout / stderr when !run
  CliArgs args;           // valid when run
};

// argparse.parse_args + main._config (ValueError from Config -> parser.error). prog is the usage program name.
CliOutcome parse_cli(const std::vector<std::string>& argv, const std::string& prog = "top_icc");

int run_main(int argc, char** argv);

}  // namespace top_icc
