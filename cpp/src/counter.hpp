// collections.Counter replacement: insertion-ordered, int/float aware (exported as JSON like Python).
#pragma once
#include <string>
#include <unordered_map>
#include <vector>

#include "json.hpp"

namespace top_icc {

class Counter {
 public:
  void inc(const std::string& key, long long n = 1) {  // counter[key] += n   (int)
    Entry& e = entry(key);
    if (e.is_float) e.d += static_cast<double>(n);
    else e.i += n;
  }
  void add(const std::string& key, double v) {  // counter[key] += v   (float)
    Entry& e = entry(key);
    if (!e.is_float) { e.d = static_cast<double>(e.i); e.is_float = true; }
    e.d += v;
  }
  void set(const std::string& key, long long v) { Entry& e = entry(key); e.is_float = false; e.i = v; }
  void set_float(const std::string& key, double v) { Entry& e = entry(key); e.is_float = true; e.d = v; }
  double get(const std::string& key) const {
    auto it = map_.find(key);
    if (it == map_.end()) return 0.0;
    return it->second.is_float ? it->second.d : static_cast<double>(it->second.i);
  }
  long long geti(const std::string& key) const {
    auto it = map_.find(key);
    if (it == map_.end()) return 0;
    return it->second.is_float ? static_cast<long long>(it->second.d) : it->second.i;
  }
  bool has(const std::string& key) const { return map_.count(key) != 0; }
  const std::vector<std::string>& keys() const { return order_; }
  Json to_json() const {
    Json o = Json::object();
    for (const auto& k : order_) {
      const Entry& e = map_.at(k);
      o.set(k, e.is_float ? Json(e.d) : Json(static_cast<long long>(e.i)));
    }
    return o;
  }

 private:
  struct Entry { bool is_float = false; long long i = 0; double d = 0.0; };
  Entry& entry(const std::string& key) {
    auto it = map_.find(key);
    if (it != map_.end()) return it->second;
    order_.push_back(key);
    return map_[key];
  }
  std::vector<std::string> order_;
  std::unordered_map<std::string, Entry> map_;
};

}  // namespace top_icc
