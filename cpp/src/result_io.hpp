// Result serialization (mirrors core/application/solver.py: solution_to_dict, _tc_slice, result_to_dict,
// campaign_statistics, save_result).
#pragma once
#include <string>
#include <vector>

#include "config.hpp"
#include "json.hpp"
#include "problem.hpp"
#include "solution.hpp"
#include "statistics.hpp"

namespace top_icc {

struct ResultOptions {
  // The Python CLI default speed_fractions list ends with the int 1 (argparse default [.., 1]); the config block
  // of a result produced without --speed-fractions therefore stores 1, not 1.0.
  bool speed_fractions_default_int = false;
};

// json.dumps(data, indent=indent (<0: separators=(",", ":")), allow_nan=allow_nan, ensure_ascii=True).
// Throws ValueError("Out of range float values are not JSON compliant: nan|inf|-inf") for non-finite floats
// when allow_nan is false. indent == -2 selects Python's default separators (", ", ": ") on one line.
std::string json_dumps(const Json& value, int indent, bool allow_nan);

Json solution_to_dict(const Solution& s, const Problem* problem = nullptr, const Config* config = nullptr,
                      const Json* problem_dict = nullptr);
Json tc_slice(const std::vector<Solution>& front, double tc);  // _tc_slice
Json result_to_dict(const RunResult& result, const ResultOptions& options = {});
Json campaign_statistics(const Json& statistics);
// `minimal_record_extra`, when given, is appended as the last top-level key "minimal_record" (record mode check).
void save_result(const RunResult& result, const std::string& path, bool campaign_output = false,
                 const ResultOptions& options = {}, const Json* minimal_record_extra = nullptr);
// config dict as stored in result["config"] (recurrence_bound "inf" rule, default speed_fractions spelling).
Json result_config_dict(const Config& config, const ResultOptions& options);
// "topcc-minimal-record-1": requires result.minimal_core (record modes minimal and check).
Json minimal_record(const RunResult& result, const ResultOptions& options = {});
void save_minimal_record(const Json& record, const std::string& path);

// pathlib.Path(path).name / .stem (suffix rule: last '.' not at position 0 and not trailing).
std::string path_name(const std::string& path);
std::string path_suffix(const std::string& path);
std::string path_stem(const std::string& path);

}  // namespace top_icc
