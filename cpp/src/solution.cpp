#include "solution.hpp"

#include <cstring>

namespace top_icc {

namespace {
void put_double(std::string& out, double v) {
  if (v == 0.0) v = 0.0;  // -0.0 == 0.0 in Python tuple equality
  char b[8];
  std::memcpy(b, &v, 8);
  out.append(b, 8);
}
}  // namespace

std::string solution_key(const Routes& routes) {
  std::string out;
  for (const auto& route : routes) {
    out.push_back('R');
    unsigned n = static_cast<unsigned>(route.size());
    out.append(reinterpret_cast<const char*>(&n), sizeof n);
    for (const auto& v : route) {
      out.push_back(static_cast<char>(v.kind));
      put_double(out, v.position[0]);
      put_double(out, v.position[1]);
      put_double(out, v.velocity[0]);
      put_double(out, v.velocity[1]);
      if (v.has_task_id) {
        out.push_back('T');
        unsigned len = static_cast<unsigned>(v.task_id.size());
        out.append(reinterpret_cast<const char*>(&len), sizeof len);
        out += v.task_id;
      } else {
        out.push_back('N');
      }
    }
  }
  return out;
}

Solution::Solution(Routes r)
    : routes(std::make_shared<const Routes>(std::move(r))), key(solution_key(*routes)) {}

bool Solution::dominates(const Solution& other) const {
  if (!evaluation || !other.evaluation) return false;
  const auto& a = evaluation->objectives;
  const auto& b = other.evaluation->objectives;
  bool all_le = true, any_lt = false;
  for (std::size_t i = 0; i < a.size() && i < b.size(); ++i) {
    if (!(a[i] <= b[i])) all_le = false;
    if (a[i] < b[i]) any_lt = true;
  }
  return all_le && any_lt;
}

}  // namespace top_icc
