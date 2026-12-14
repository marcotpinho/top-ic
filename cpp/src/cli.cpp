#include "cli.hpp"

#include <cctype>
#include <climits>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <sstream>
#include <map>

#include "cli_help.hpp"
#include "json.hpp"
#include "problem.hpp"
#include "result_io.hpp"
#include "solver.hpp"
#include "statistics.hpp"

namespace topcc {

namespace {

enum class Nargs { Flag, One, Plus, Star, Four };
enum class Type { Str, Int, Float };

struct Opt {
  const char* flag;
  const char* dest;
  Nargs nargs;
  Type type;
  std::vector<std::string> choices;
};

const std::vector<Opt>& options() {
  static const std::vector<Opt> table = {
      {"-h", "help", Nargs::Flag, Type::Str, {}},
      {"--help", "help", Nargs::Flag, Type::Str, {}},
      {"--campaign-output", "campaign_output", Nargs::Flag, Type::Str, {}},
      {"--instance", "instance", Nargs::One, Type::Str, {}},
      {"--seed", "seed", Nargs::One, Type::Int, {}},
      {"--evaluation-cache-size", "evaluation_cache_size", Nargs::One, Type::Int, {}},
      {"--route-cache-size", "route_cache_size", Nargs::One, Type::Int, {}},
      {"--disable-incremental-evaluation", "disable_incremental_evaluation", Nargs::Flag, Type::Str, {}},
      {"--verify-incremental", "verify_incremental", Nargs::Flag, Type::Str, {}},
      {"--max-seconds", "max_seconds", Nargs::One, Type::Float, {}},
      {"--max-cpu-seconds", "max_cpu_seconds", Nargs::One, Type::Float, {}},
      {"--reconstruction-policy", "reconstruction_policy", Nargs::One, Type::Str, {"legacy", "expanded"}},
      {"--elite-reward-stagnation", "elite_reward_stagnation", Nargs::Flag, Type::Str, {}},
      {"--shake-duplicate-retries", "shake_duplicate_retries", Nargs::One, Type::Int, {"0", "1", "2"}},
      {"--max-neighbors-per-iteration", "max_neighbors_per_iteration", Nargs::One, Type::Int, {}},
      {"--max-evaluations", "max_evaluations", Nargs::One, Type::Int, {}},
      {"--max-iterations", "max_iterations", Nargs::One, Type::Int, {}},
      {"--initialization-budget-fraction", "initialization_budget_fraction", Nargs::One, Type::Float, {}},
      {"--neighborhood-hv-tau", "neighborhood_hv_tau", Nargs::One, Type::Float, {}},
      {"--neighborhood-max-passes", "neighborhood_max_passes", Nargs::One, Type::Int, {}},
      {"--archive-size", "archive_size", Nargs::One, Type::Int, {}},
      {"--eps-reward", "eps_reward", Nargs::One, Type::Float, {}},
      {"--eps-time", "eps_time", Nargs::One, Type::Float, {}},
      {"--headings", "headings", Nargs::One, Type::Int, {}},
      {"--speed-fractions", "speed_fractions", Nargs::Plus, Type::Float, {}},
      {"--velocity-segment-lengths", "velocity_segment_lengths", Nargs::Plus, Type::Int, {}},
      {"--disable", "disable", Nargs::Star, Type::Str, {}},
      {"--kinematic-refinement-interval", "kinematic_refinement_interval", Nargs::One, Type::Int, {}},
      {"--comm-range", "comm_range", Nargs::One, Type::Float, {}},
      {"--rssi-threshold", "rssi_threshold", Nargs::One, Type::Float, {}},
      {"--recurrence-bound", "recurrence_bound", Nargs::One, Type::Float, {}},
      {"--relay-policy", "relay_policy", Nargs::One, Type::Str, {"direct", "simultaneous", "full"}},
      {"--contact-kernel", "contact_kernel", Nargs::One, Type::Str, {"python", "numba"}},
      {"--dominated-archive-size", "dominated_archive_size", Nargs::One, Type::Int, {}},
      {"--communication-repair-rounds", "communication_repair_rounds", Nargs::One, Type::Int, {}},
      {"--disable-communication-repair", "disable_communication_repair", Nargs::Flag, Type::Str, {}},
      {"--disable-ruin-recreate", "disable_ruin_recreate", Nargs::Flag, Type::Str, {}},
      {"--disable-pool", "disable_pool", Nargs::Flag, Type::Str, {}},
      {"--elite-selection-probability", "elite_selection_probability", Nargs::One, Type::Float, {}},
      {"--pool-selection-probability", "pool_selection_probability", Nargs::One, Type::Float, {}},
      {"--elite-cooldown-after", "elite_cooldown_after", Nargs::One, Type::Int, {}},
      {"--elite-cooldown-iterations", "elite_cooldown_iterations", Nargs::One, Type::Int, {}},
      {"--waypoint-workspace", "waypoint_workspace", Nargs::Four, Type::Float, {}},
      {"--waypoint-steps", "waypoint_steps", Nargs::Plus, Type::Float, {}},
      {"--neighborhood-candidates", "neighborhood_candidates", Nargs::One, Type::Int, {}},
      {"--output", "output", Nargs::One, Type::Str, {}},
      {"--free-segment-radius", "free_segment_radius", Nargs::One, Type::Float, {}},
      {"--disable-free-moves", "disable_free_moves", Nargs::Flag, Type::Str, {}},
      {"--route-only", "route_only", Nargs::Flag, Type::Str, {}},
      {"--fixed-velocities", "fixed_velocities", Nargs::Flag, Type::Str, {}},
      {"--structural-decoder", "structural_decoder", Nargs::Flag, Type::Str, {}},
      {"--objective-mode", "objective_mode", Nargs::One, Type::Str, {"reward_time", "reward_length", "reward_only"}},
      {"--record-mode", "record_mode", Nargs::One, Type::Str, {"full", "minimal", "check"}},
  };
  return table;
}

std::string repr_str(const std::string& s) {
  bool has_single = s.find('\'') != std::string::npos, has_double = s.find('"') != std::string::npos;
  char quote = (has_single && !has_double) ? '"' : '\'';
  std::string out(1, quote);
  for (unsigned char c : s) {
    if (c == static_cast<unsigned char>(quote) || c == '\\') {
      out += '\\';
      out += static_cast<char>(c);
    } else if (c == '\n') out += "\\n";
    else if (c == '\r') out += "\\r";
    else if (c == '\t') out += "\\t";
    else if (c < 0x20 || c == 0x7f) {
      char b[8];
      std::snprintf(b, sizeof b, "\\x%02x", c);
      out += b;
    } else out += static_cast<char>(c);
  }
  out += quote;
  return out;
}

struct ArgError {
  std::string message;
};

std::string action_name(const Opt& o) {
  if (std::string(o.flag) == "-h" || std::string(o.flag) == "--help") return "-h/--help";
  return o.flag;
}

[[noreturn]] void fail(const Opt* opt, const std::string& msg) {
  throw ArgError{opt ? "argument " + action_name(*opt) + ": " + msg : msg};
}

bool is_ws(unsigned char c) { return c == ' ' || (c >= 9 && c <= 13) || (c >= 0x1c && c <= 0x1f); }

std::string py_strip(const std::string& s) {
  std::size_t b = 0, e = s.size();
  while (b < e && is_ws(static_cast<unsigned char>(s[b]))) ++b;
  while (e > b && is_ws(static_cast<unsigned char>(s[e - 1]))) --e;
  return s.substr(b, e - b);
}


// _PyUnicode_TransformDecimalAndSpaceToASCII: Unicode decimal digits -> ASCII digits, Unicode spaces -> ' '.
std::string normalize_numeric(const std::string& s) {
  static const unsigned starts[] = {0x660, 0x6F0, 0x7C0, 0x966, 0x9E6, 0xA66, 0xAE6, 0xB66, 0xBE6, 0xC66, 0xCE6, 0xD66,
                                    0xDE6, 0xE50, 0xED0, 0xF20, 0x1040, 0x1090, 0x17E0, 0x1810, 0x1946, 0x19D0, 0x1A80,
                                    0x1A90, 0x1B50, 0x1BB0, 0x1C40, 0x1C50, 0xA620, 0xA8D0, 0xA900, 0xA9D0, 0xA9F0,
                                    0xAA50, 0xABF0, 0xFF10, 0x104A0, 0x10D30, 0x11066, 0x110F0, 0x11136, 0x111D0,
                                    0x112F0, 0x11450, 0x114D0, 0x11650, 0x116C0, 0x11730, 0x118E0, 0x11950, 0x11C50,
                                    0x11D50, 0x11DA0, 0x16A60, 0x16AC0, 0x16B50, 0x1D7CE, 0x1D7D8, 0x1D7E2, 0x1D7EC,
                                    0x1D7F6, 0x1E140, 0x1E2F0, 0x1E4F0, 0x1E950, 0x1FBF0};
  std::string out;
  std::size_t i = 0;
  while (i < s.size()) {
    unsigned char c = static_cast<unsigned char>(s[i]);
    if (c < 0x80) {
      out += static_cast<char>(c);
      ++i;
      continue;
    }
    unsigned cp = 0;
    int extra = 0;
    if ((c & 0xE0) == 0xC0) { cp = c & 0x1F; extra = 1; }
    else if ((c & 0xF0) == 0xE0) { cp = c & 0x0F; extra = 2; }
    else if ((c & 0xF8) == 0xF0) { cp = c & 0x07; extra = 3; }
    ++i;
    for (int k = 0; k < extra && i < s.size(); ++k, ++i) cp = (cp << 6) | (static_cast<unsigned char>(s[i]) & 0x3F);
    bool space = cp == 0x85 || cp == 0xA0 || cp == 0x1680 || (cp >= 0x2000 && cp <= 0x200A) || cp == 0x2028 ||
                 cp == 0x2029 || cp == 0x202F || cp == 0x205F || cp == 0x3000;
    bool digit = false;
    for (unsigned st : starts)
      if (cp >= st && cp < st + 10) {
        out += static_cast<char>('0' + (cp - st));
        digit = true;
        break;
      }
    if (!digit) out += space ? ' ' : '?';
  }
  return out;
}

// digits with single underscores between digits; returns false if malformed
bool digit_run(const std::string& s, std::size_t& i, std::string& out) {
  if (i >= s.size() || !std::isdigit(static_cast<unsigned char>(s[i]))) return false;
  while (i < s.size()) {
    if (std::isdigit(static_cast<unsigned char>(s[i]))) {
      out += s[i++];
    } else if (s[i] == '_' && i + 1 < s.size() && std::isdigit(static_cast<unsigned char>(s[i + 1])) &&
               !out.empty()) {
      ++i;
    } else {
      break;
    }
  }
  return true;
}

bool parse_py_int(const std::string& raw, long long& value) {
  std::string s = py_strip(normalize_numeric(raw));
  std::size_t i = 0;
  bool neg = false;
  if (i < s.size() && (s[i] == '+' || s[i] == '-')) neg = s[i++] == '-';
  std::string digits;
  if (!digit_run(s, i, digits) || i != s.size()) return false;
  if (digits.size() > 18) {
    std::size_t k = 0;
    while (k + 1 < digits.size() && digits[k] == '0') ++k;
    digits = digits.substr(k);
    if (digits.size() > 18) throw std::runtime_error("integer argument exceeds the supported 64-bit range");
  }
  long long v = std::strtoll(digits.c_str(), nullptr, 10);
  value = neg ? -v : v;
  return true;
}

bool ieq(const std::string& a, const char* b) {
  std::size_t n = std::string(b).size();
  if (a.size() != n) return false;
  for (std::size_t i = 0; i < n; ++i)
    if (std::tolower(static_cast<unsigned char>(a[i])) != b[i]) return false;
  return true;
}

bool parse_py_float(const std::string& raw, double& value) {
  std::string s = py_strip(normalize_numeric(raw));
  std::size_t i = 0;
  bool neg = false;
  if (i < s.size() && (s[i] == '+' || s[i] == '-')) neg = s[i++] == '-';
  std::string rest = s.substr(i);
  if (ieq(rest, "inf") || ieq(rest, "infinity")) {
    value = neg ? -INFINITY : INFINITY;
    return true;
  }
  if (ieq(rest, "nan")) {
    value = neg ? -NAN : NAN;
    return true;
  }
  std::string text = neg ? "-" : "";
  std::string part;
  bool have_digits = false;
  if (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i]))) {
    if (!digit_run(s, i, part)) return false;
    have_digits = true;
    text += part;
  }
  if (i < s.size() && s[i] == '.') {
    ++i;
    text += '.';
    if (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i]))) {
      part.clear();
      if (!digit_run(s, i, part)) return false;
      have_digits = true;
      text += part;
    }
  }
  if (!have_digits) return false;
  if (i < s.size() && (s[i] == 'e' || s[i] == 'E')) {
    ++i;
    text += 'e';
    if (i < s.size() && (s[i] == '+' || s[i] == '-')) text += s[i++];
    part.clear();
    if (!digit_run(s, i, part)) return false;
    text += part;
  }
  if (i != s.size()) return false;
  value = std::strtod(text.c_str(), nullptr);
  return true;
}

bool negative_number_like(const std::string& a) {
  std::string s = a;
  if (!s.empty() && s.back() == '\n') s.pop_back();  // regex `$` matches before a trailing newline
  if (s.size() < 2 || s[0] != '-') return false;
  std::size_t i = 1;
  std::size_t digits_before = 0;
  while (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i]))) ++i, ++digits_before;
  if (i == s.size()) return digits_before > 0;
  if (s[i] != '.') return false;
  ++i;
  std::size_t digits_after = 0;
  while (i < s.size() && std::isdigit(static_cast<unsigned char>(s[i]))) ++i, ++digits_after;
  return i == s.size() && digits_after > 0;
}

struct Tuple {
  int opt;  // index into options(), -1 when unknown
  std::string option_string;
  bool has_sep = false;
  std::string sep;
  std::optional<std::string> explicit_arg;
};

int find_option(const std::string& s) {
  const auto& t = options();
  for (std::size_t i = 0; i < t.size(); ++i)
    if (s == t[i].flag) return static_cast<int>(i);
  return -1;
}

// argparse._parse_optional; empty vector means "positional" (None).
bool parse_optional(const std::string& arg, std::vector<Tuple>& out) {
  out.clear();
  if (arg.empty() || arg[0] != '-') return false;
  int exact = find_option(arg);
  if (exact >= 0) {
    out.push_back({exact, arg, false, "", std::nullopt});
    return true;
  }
  if (arg.size() == 1) return false;
  std::string option_string = arg, explicit_arg;
  bool has_sep = false;
  if (auto eq = arg.find('='); eq != std::string::npos) {
    has_sep = true;
    option_string = arg.substr(0, eq);
    explicit_arg = arg.substr(eq + 1);
  }
  if (has_sep) {
    int idx = find_option(option_string);
    if (idx >= 0) {
      out.push_back({idx, option_string, true, "=", explicit_arg});
      return true;
    }
  }
  const auto& t = options();
  if (arg[1] == '-') {
    for (std::size_t i = 0; i < t.size(); ++i) {
      std::string name = t[i].flag;
      if (name.compare(0, option_string.size(), option_string) == 0) {
        Tuple tu{static_cast<int>(i), name, has_sep, has_sep ? "=" : "", std::nullopt};
        if (has_sep) tu.explicit_arg = explicit_arg;
        out.push_back(tu);
      }
    }
  } else {
    std::string short_prefix = arg.substr(0, 2), short_explicit = arg.substr(2);
    for (std::size_t i = 0; i < t.size(); ++i) {
      std::string name = t[i].flag;
      if (name == short_prefix) {
        out.push_back({static_cast<int>(i), name, true, "", short_explicit});
      } else if (name.compare(0, option_string.size(), option_string) == 0) {
        Tuple tu{static_cast<int>(i), name, has_sep, has_sep ? "=" : "", std::nullopt};
        if (has_sep) tu.explicit_arg = explicit_arg;
        out.push_back(tu);
      }
    }
  }
  if (!out.empty()) return true;
  if (negative_number_like(arg)) return false;
  if (arg.find(' ') != std::string::npos) return false;
  out.push_back({-1, arg, false, "", std::nullopt});
  return true;
}

struct Namespace {
  std::map<std::string, std::vector<std::string>> given;  // dest -> raw strings (converted lazily by typed getters)
  std::map<std::string, std::vector<long long>> ints;
  std::map<std::string, std::vector<double>> floats;
  std::map<std::string, bool> flags;
  std::map<std::string, std::string> strs;
};

struct HelpRequested {};

void convert_and_store(const Opt& opt, const std::vector<std::string>& values, Namespace& ns) {
  std::string dest = opt.dest;
  if (opt.nargs == Nargs::Flag) {
    if (dest == "help") throw HelpRequested{};
    ns.flags[dest] = true;
    return;
  }
  std::vector<long long> iv;
  std::vector<double> fv;
  std::vector<std::string> sv;
  for (const std::string& v : values) {
    if (opt.type == Type::Int) {
      long long x;
      if (!parse_py_int(v, x)) fail(&opt, "invalid int value: " + repr_str(v));
      iv.push_back(x);
    } else if (opt.type == Type::Float) {
      double x;
      if (!parse_py_float(v, x)) fail(&opt, "invalid float value: " + repr_str(v));
      fv.push_back(x);
    } else {
      sv.push_back(v);
    }
    if (!opt.choices.empty()) {
      bool ok = false;
      std::string shown = repr_str(v);
      if (opt.type == Type::Int) {
        shown = repr_str(std::to_string(iv.back()));
        for (const auto& c : opt.choices) ok = ok || c == std::to_string(iv.back());
      } else {
        for (const auto& c : opt.choices) ok = ok || c == v;
      }
      if (!ok) {
        std::string list;
        for (const auto& c : opt.choices) list += (list.empty() ? "" : ", ") + c;
        fail(&opt, "invalid choice: " + shown + " (choose from " + list + ")");
      }
    }
  }
  if (opt.type == Type::Int) ns.ints[dest] = iv;
  else if (opt.type == Type::Float) ns.floats[dest] = fv;
  else ns.strs[dest] = sv.empty() ? "" : sv[0], ns.given[dest] = sv;
}

// Returns number of argument strings matched after the option (argparse _match_argument with option patterns).
std::size_t match_argument(const Opt& opt, const std::string& pattern) {
  auto run_of_A = [&]() {
    std::size_t n = 0;
    while (n < pattern.size() && pattern[n] == 'A') ++n;
    return n;
  };
  switch (opt.nargs) {
    case Nargs::Flag: return 0;
    case Nargs::One:
      if (!pattern.empty() && pattern[0] == 'A') return 1;
      fail(&opt, "expected one argument");
    case Nargs::Plus: {
      std::size_t n = run_of_A();
      if (n == 0) fail(&opt, "expected at least one argument");
      return n;
    }
    case Nargs::Star: return run_of_A();
    case Nargs::Four:
      if (pattern.size() >= 4 && std::string("AO").find(pattern[0]) != std::string::npos &&
          std::string("AO").find(pattern[1]) != std::string::npos &&
          std::string("AO").find(pattern[2]) != std::string::npos &&
          std::string("AO").find(pattern[3]) != std::string::npos)
        return 4;
      fail(&opt, "expected 4 arguments");
  }
  return 0;
}

// argparse._parse_known_args for this parser (no positionals); returns extras.
std::vector<std::string> parse_known(const std::vector<std::string>& args, Namespace& ns) {
  std::map<std::size_t, std::vector<Tuple>> option_indices;
  std::string pattern;
  for (std::size_t i = 0; i < args.size(); ++i) {
    if (args[i] == "--") {
      pattern += '-';
      for (std::size_t j = i + 1; j < args.size(); ++j) pattern += 'A';
      break;
    }
    std::vector<Tuple> tuples;
    if (parse_optional(args[i], tuples)) {
      option_indices[i] = tuples;
      pattern += 'O';
    } else {
      pattern += 'A';
    }
  }
  std::vector<std::string> extras;
  std::size_t start = 0;
  long long max_option = option_indices.empty() ? -1 : static_cast<long long>(option_indices.rbegin()->first);
  auto consume_optional = [&](std::size_t start_index) -> std::size_t {
    const auto& tuples = option_indices.at(start_index);
    if (tuples.size() > 1) {
      std::string list;
      for (const Tuple& t : tuples) list += (list.empty() ? "" : ", ") + t.option_string;
      fail(nullptr, "ambiguous option: " + args[start_index] + " could match " + list);
    }
    Tuple tu = tuples[0];
    struct Pending {
      const Opt* opt;
      std::vector<std::string> values;
    };
    std::vector<Pending> actions;
    std::size_t stop = start_index + 1;
    while (true) {
      if (tu.opt < 0) {
        extras.push_back(args[start_index]);
        return start_index + 1;
      }
      const Opt& opt = options()[static_cast<std::size_t>(tu.opt)];
      if (tu.explicit_arg.has_value()) {
        std::size_t arg_count = match_argument(opt, "A");
        if (arg_count == 0 && tu.option_string[1] != '-' && !tu.explicit_arg->empty()) {
          // single-dash flag with a tail (only -h exists)
          if (tu.has_sep && !tu.sep.empty()) fail(&opt, "ignored explicit argument " + repr_str(*tu.explicit_arg));
          if ((*tu.explicit_arg)[0] == '-') fail(&opt, "ignored explicit argument " + repr_str(*tu.explicit_arg));
          actions.push_back({&opt, {}});
          std::string next = std::string("-") + (*tu.explicit_arg)[0];
          int idx = find_option(next);
          if (idx >= 0) {
            tu.opt = idx;
            tu.option_string = next;
            std::string rest = tu.explicit_arg->substr(1);
            if (rest.empty()) {
              tu.explicit_arg.reset();
              tu.sep.clear();
            } else if (rest[0] == '=') {
              tu.sep = "=";
              tu.explicit_arg = rest.substr(1);
            } else {
              tu.sep = "";
              tu.explicit_arg = rest;
            }
            if (!tu.explicit_arg.has_value()) {
              // loop continues: match without explicit argument
              stop = start_index + 1;
              std::size_t count = match_argument(options()[static_cast<std::size_t>(tu.opt)], pattern.substr(start_index + 1));
              actions.push_back({&options()[static_cast<std::size_t>(tu.opt)],
                                 std::vector<std::string>(args.begin() + static_cast<long>(start_index + 1),
                                                          args.begin() + static_cast<long>(start_index + 1 + count))});
              stop = start_index + 1 + count;
              break;
            }
            continue;
          }
          extras.push_back(std::string("-") + *tu.explicit_arg);
          stop = start_index + 1;
          break;
        } else if (arg_count == 1) {
          stop = start_index + 1;
          actions.push_back({&opt, {*tu.explicit_arg}});
          break;
        } else {
          fail(&opt, "ignored explicit argument " + repr_str(*tu.explicit_arg));
        }
      } else {
        std::size_t begin = start_index + 1;
        std::size_t count = match_argument(opt, pattern.substr(begin));
        stop = begin + count;
        actions.push_back({&opt, std::vector<std::string>(args.begin() + static_cast<long>(begin),
                                                          args.begin() + static_cast<long>(stop))});
        break;
      }
    }
    for (const Pending& p : actions) convert_and_store(*p.opt, p.values, ns);
    return stop;
  };
  while (static_cast<long long>(start) <= max_option) {
    std::size_t next = start;
    while (option_indices.find(next) == option_indices.end()) ++next;
    if (option_indices.find(start) == option_indices.end()) {
      for (std::size_t k = start; k < next; ++k) extras.push_back(args[k]);
      start = next;
    }
    start = consume_optional(start);
  }
  for (std::size_t k = start; k < args.size(); ++k) extras.push_back(args[k]);
  return extras;
}

template <class T>
int narrow(long long v) {
  if (v > INT_MAX || v < INT_MIN) throw std::runtime_error("integer argument exceeds the supported 32-bit range");
  return static_cast<int>(v);
}

}  // namespace

CliOutcome parse_cli(const std::vector<std::string>& argv, const std::string& prog) {
  CliOutcome outcome;
  auto replace_prog = [&](std::string text) {
    if (prog == "topcc") return text;
    std::size_t pos = 0;
    while ((pos = text.find("topcc", pos)) != std::string::npos && pos < 12) {
      text.replace(pos, 5, prog);
      pos += prog.size();
    }
    return text;
  };
  auto parser_error = [&](const std::string& message) {
    outcome.run = false;
    outcome.exit_code = 2;
    outcome.err = replace_prog(CLI_USAGE) + prog + ": error: " + message + "\n";
    return outcome;
  };
  Namespace ns;
  std::vector<std::string> extras;
  try {
    extras = parse_known(argv, ns);
  } catch (const ArgError& e) {
    return parser_error(e.message);
  } catch (const HelpRequested&) {
    outcome.run = false;
    outcome.exit_code = 0;
    outcome.out = replace_prog(CLI_HELP);
    return outcome;
  }
  if (!extras.empty()) {
    std::string joined;
    for (const auto& e : extras) joined += (joined.empty() ? "" : " ") + e;
    return parser_error("unrecognized arguments: " + joined);
  }

  auto geti = [&](const char* dest, long long def) { return ns.ints.count(dest) ? ns.ints[dest][0] : def; };
  auto getf = [&](const char* dest, double def) { return ns.floats.count(dest) ? ns.floats[dest][0] : def; };
  auto flag = [&](const char* dest) { return ns.flags.count(dest) != 0; };
  Config c;
  c.structural_decoder = flag("structural_decoder") || flag("route_only");
  if (ns.strs.count("objective_mode")) c.objective_mode = ns.strs["objective_mode"];
  c.route_only = flag("route_only");
  c.seed = geti("seed", 42);
  c.evaluation_cache_size = narrow<int>(geti("evaluation_cache_size", 4096));
  c.route_cache_size = narrow<int>(geti("route_cache_size", 4096));
  c.incremental_evaluation = !flag("disable_incremental_evaluation");
  c.verify_incremental = flag("verify_incremental");
  c.max_seconds = getf("max_seconds", 30.0);
  if (ns.floats.count("max_cpu_seconds")) c.max_cpu_seconds = ns.floats["max_cpu_seconds"][0];
  c.shake_duplicate_retries = narrow<int>(geti("shake_duplicate_retries", 0));
  if (ns.ints.count("max_neighbors_per_iteration"))
    c.max_neighbors_per_iteration = narrow<int>(ns.ints["max_neighbors_per_iteration"][0]);
  if (ns.strs.count("reconstruction_policy")) c.reconstruction_policy = ns.strs["reconstruction_policy"];
  c.elite_reward_stagnation = flag("elite_reward_stagnation");
  c.max_evaluations = geti("max_evaluations", 2000);
  c.max_iterations = geti("max_iterations", 100);
  c.initialization_budget_fraction = getf("initialization_budget_fraction", 0.2);
  c.neighborhood_hv_tau = getf("neighborhood_hv_tau", 0.0);
  c.neighborhood_max_passes = narrow<int>(geti("neighborhood_max_passes", 3));
  c.archive_size = narrow<int>(geti("archive_size", 100));
  c.eps_reward = getf("eps_reward", 1.0);
  c.eps_time = getf("eps_time", 0.1);
  c.headings = narrow<int>(geti("headings", 8));
  if (ns.floats.count("speed_fractions")) c.speed_fractions = ns.floats["speed_fractions"];
  if (ns.ints.count("velocity_segment_lengths")) {
    c.velocity_segment_lengths.clear();
    for (long long v : ns.ints["velocity_segment_lengths"]) c.velocity_segment_lengths.push_back(narrow<int>(v));
  }
  if (ns.given.count("disable")) c.disabled = ns.given["disable"];
  c.kinematic_refinement_interval = narrow<int>(geti("kinematic_refinement_interval", 3));
  c.comm_range = getf("comm_range", 2.0);
  if (ns.floats.count("rssi_threshold")) c.rssi_threshold = ns.floats["rssi_threshold"][0];
  c.recurrence_bound = getf("recurrence_bound", 5.0);
  if (ns.strs.count("relay_policy")) c.relay_policy = ns.strs["relay_policy"];
  if (ns.strs.count("contact_kernel")) c.contact_kernel = ns.strs["contact_kernel"];
  c.free_moves_enabled = !(flag("disable_free_moves") || flag("route_only"));
  c.optimize_velocities = !flag("fixed_velocities");
  c.dominated_archive_size = narrow<int>(geti("dominated_archive_size", 100));
  c.communication_repair_rounds = narrow<int>(geti("communication_repair_rounds", 3));
  c.communication_repair_enabled = !flag("disable_communication_repair");
  c.ruin_recreate_enabled = !flag("disable_ruin_recreate");
  c.pool_enabled = !flag("disable_pool");
  c.elite_selection_probability = getf("elite_selection_probability", 0.3);
  c.pool_selection_probability = getf("pool_selection_probability", 0.3);
  c.elite_cooldown_after = narrow<int>(geti("elite_cooldown_after", 3));
  c.elite_cooldown_iterations = narrow<int>(geti("elite_cooldown_iterations", 3));
  if (ns.floats.count("waypoint_workspace")) {
    const auto& w = ns.floats["waypoint_workspace"];
    c.waypoint_workspace = std::array<double, 4>{w[0], w[1], w[2], w[3]};
  }
  if (ns.floats.count("waypoint_steps")) c.waypoint_steps = ns.floats["waypoint_steps"];
  c.neighborhood_candidates = narrow<int>(geti("neighborhood_candidates", 120));
  if (ns.floats.count("free_segment_radius")) c.free_segment_radius = ns.floats["free_segment_radius"][0];
  try {
    c.finalize();
  } catch (const ValueError& e) {
    return parser_error(e.what());
  }
  outcome.run = true;
  outcome.args.config = c;
  outcome.args.campaign_output = flag("campaign_output");
  if (ns.strs.count("instance")) outcome.args.instance = ns.strs["instance"];
  if (ns.strs.count("output")) outcome.args.output = ns.strs["output"];
  outcome.args.speed_fractions_default_int = !ns.floats.count("speed_fractions");
  if (ns.strs.count("record_mode")) {
    const std::string& mode = ns.strs["record_mode"];
    outcome.args.record_mode = mode == "minimal" ? RecordMode::Minimal : mode == "check" ? RecordMode::Check : RecordMode::Full;
  }
  return outcome;
}

int run_main(int argc, char** argv) {
  std::vector<std::string> args;
  for (int i = 1; i < argc; ++i) args.emplace_back(argv[i]);
  CliOutcome outcome;
  try {
    outcome = parse_cli(args, "topcc");
  } catch (const std::exception& e) {
    std::cerr << "topcc: " << e.what() << "\n";
    return 1;
  }
  if (!outcome.run) {
    std::cout << outcome.out << std::flush;
    std::cerr << outcome.err << std::flush;
    return outcome.exit_code;
  }
  auto parser_error = [&](const std::string& message) {
    std::cerr << CLI_USAGE << "topcc: error: " << message << "\n";
    return 2;
  };
  try {
    const CliArgs& a = outcome.args;
    Problem problem;
    if (!a.instance.empty()) {
      if (path_suffix(a.instance) != ".json")
        throw ValueError("Legacy text maps require explicit conversion to a seconds-budget JSON instance");
      std::ifstream in(a.instance, std::ios::binary);
      if (!in) throw std::runtime_error("[Errno 2] No such file or directory: " + repr_str(a.instance));
      std::stringstream buffer;
      buffer << in.rdbuf();
      Json data;
      try {
        data = Json::parse(buffer.str());
      } catch (const std::runtime_error& e) {
        throw ValueError(std::string("Invalid instance JSON: ") + e.what());
      }
      problem = Problem::from_json(data);
    } else {
      problem = smoke_problem(2);
    }
    RunResult result = run_optimization(problem, a.config, a.record_mode);
    if (!a.output.empty()) {
      ResultOptions options;
      options.speed_fractions_default_int = a.speed_fractions_default_int;
      if (a.record_mode == RecordMode::Minimal) {
        save_minimal_record(minimal_record(result, options), a.output);
      } else if (a.record_mode == RecordMode::Check) {
        Json record = minimal_record(result, options);
        save_result(result, a.output, a.campaign_output, options, &record);
      } else {
        save_result(result, a.output, a.campaign_output, options);
      }
    }
    Json summary = Json::object();
    summary.set("status", Json(result.status));
    summary.set("elapsed_seconds", Json(result.elapsed_seconds));
    const Json* evaluated = result.statistics.find("evaluated");
    summary.set("evaluations", evaluated ? *evaluated : Json(0LL));
    summary.set("profiling", result.statistics.at("profiling"));
    const Json* inc = result.statistics.find("incremental_evaluation");
    summary.set("incremental_evaluation", inc ? *inc : Json::object());
    Json front = Json::array();
    for (const Solution& s : result.front) {
      front.push_back(objectives_json(*s.evaluation));
    }
    summary.set("front", std::move(front));
    std::cout << json_dumps(summary, 2, true) << "\n" << std::flush;
    return result.front.empty() ? 1 : 0;
  } catch (const ValueError& e) {
    return parser_error(e.what());
  } catch (const std::exception& e) {
    std::cerr << "Traceback (most recent call last):\n  " << e.what() << "\n";
    return 1;
  }
}

}  // namespace topcc
