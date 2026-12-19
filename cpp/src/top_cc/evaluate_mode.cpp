#include "evaluate_mode.hpp"

#include <cmath>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

#include "harness.hpp"
#include "matched_variant.hpp"
#include "result_writer.hpp"

namespace top_icc::cc {

namespace {

Json doubles(const std::vector<double>& v) {
  Json a = Json::array();
  for (double d : v) a.push_back(Json(d));
  return a;
}

}  // namespace

int evaluate_solutions_main(int argc, char** argv) {
  std::string input, output;
  for (int i = 1; i < argc; ++i) {
    std::string a = argv[i];
    if (a == "--evaluate-solutions" && i + 1 < argc) input = argv[++i];
    else if (a == "--output" && i + 1 < argc) output = argv[++i];
    else throw std::invalid_argument("unexpected argument with --evaluate-solutions: " + a);
  }
  const Json spec = Json::parse_file(input);
  Options options;
  options.instance = spec.at("instance").as_string();
  options.comm_range = spec.at("comm_range").as_double();
  options.speed = spec.at("speed").as_double();
  options.matched = spec.at("matched").as_bool();
  options.reward_only = spec.at("reward_only").as_bool();
  Instance inst = load_instance(options.instance, options.speed);

  Variant native;
  MatchedVariant matched(options.reward_only);
  Variant& variant = options.matched ? static_cast<Variant&>(matched) : native;
  std::unique_ptr<EvaluatorBase> evaluator = variant.make_evaluator(inst, options);

  const Json& list = spec.at("solutions");
  Json results = Json::array();
  for (std::size_t k = 0; k < list.size(); ++k) {
    const Json& rows = list[k];
    std::vector<double> paths;
    for (std::size_t a = 0; a < rows.size(); ++a)
      for (std::size_t t = 0; t < rows[a].size(); ++t) paths.push_back(rows[a][t].as_double());
    Solution s(&inst.ctx, inst.env.tasks, std::move(paths));
    evaluator->evaluate_one(s);
    Metrics m = compute_metrics(s, inst, options.comm_range);
    variant.adjust_metrics(s, m, *evaluator);
    Json r = Json::object();
    r.set("score", doubles(s.score));
    if (options.matched) r.set("cv", std::isfinite(s.constraint_violation) ? Json(s.constraint_violation) : Json());
    r.set("reward", Json(m.reward));
    r.set("path_lengths", doubles(m.path_lengths));
    r.set("budget_valid", Json(m.budget_valid));
    r.set("constant_connected", Json(m.constant_connected));
    r.set("mean_completion_time", Json(m.mean_completion_time));
    results.push_back(std::move(r));
  }
  const std::string text = results.dump();
  if (output.empty()) std::cout << text << std::endl;
  else write_text_atomic(output, text);
  return 0;
}

}  // namespace top_icc::cc
