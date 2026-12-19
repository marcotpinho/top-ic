// Minimal JSON value, parser and writer matching Python's json module behaviour.
#pragma once
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace top_icc {

class Json;

// Array whose rows are converted to Json on demand (typed history rows; only materialized while writing).
struct LazyRows {
  virtual ~LazyRows() = default;
  virtual std::size_t size() const = 0;
  virtual Json row(std::size_t i) const = 0;
};

class Json {
 public:
  enum class Type { Null, Bool, Int, Double, String, Array, Object };

  Json() = default;
  Json(std::nullptr_t) {}
  Json(bool v) : type_(Type::Bool), i_(v) {}
  Json(int v) : type_(Type::Int), i_(v) {}
  Json(long v) : type_(Type::Int), i_(v) {}
  Json(long long v) : type_(Type::Int), i_(v) {}
  Json(unsigned long v) : type_(Type::Int), i_(static_cast<std::int64_t>(v)) {}
  Json(double v) : type_(Type::Double), d_(v) {}
  Json(const char* v) : type_(Type::String), s_(v) {}
  Json(std::string v) : type_(Type::String), s_(std::move(v)) {}

  static Json array() { Json j; j.type_ = Type::Array; return j; }
  static Json object() { Json j; j.type_ = Type::Object; return j; }
  static Json lazy_array(std::shared_ptr<const LazyRows> rows) {
    Json j;
    j.type_ = Type::Array;
    j.lazy_ = std::move(rows);
    return j;
  }
  bool is_lazy() const { return lazy_ != nullptr; }
  Json item(std::size_t i) const;  // by value; works for lazy arrays

  Type type() const { return type_; }
  bool is_null() const { return type_ == Type::Null; }
  bool is_number() const { return type_ == Type::Int || type_ == Type::Double; }
  bool is_string() const { return type_ == Type::String; }
  bool is_array() const { return type_ == Type::Array; }
  bool is_object() const { return type_ == Type::Object; }

  bool as_bool() const;
  std::int64_t as_int() const;
  double as_double() const;
  const std::string& as_string() const;

  std::size_t size() const {
    return type_ == Type::Object ? vals_.size() : lazy_ ? lazy_->size() : items_.size();
  }
  const std::vector<Json>& items() const { return items_; }
  std::vector<Json>& items() { return items_; }
  const Json& operator[](std::size_t i) const { return items_.at(i); }
  void push_back(Json v) { items_.push_back(std::move(v)); }

  bool has(const std::string& key) const;
  const Json& at(const std::string& key) const;
  const Json* find(const std::string& key) const;
  void set(const std::string& key, Json v);
  const std::vector<std::string>& keys() const { return keys_; }
  const std::vector<Json>& values() const { return vals_; }

  static Json parse(const std::string& text);
  static Json parse_file(const std::string& path);
  std::string dump(int indent = -1) const;

 private:
  Type type_ = Type::Null;
  std::int64_t i_ = 0;
  double d_ = 0.0;
  std::string s_;
  std::vector<Json> items_;
  std::vector<std::string> keys_;
  std::vector<Json> vals_;
  std::shared_ptr<const LazyRows> lazy_;

  void dump_to(std::string& out, int indent, int level) const;
};

std::string format_double(double v);  // Python repr(float) / json.dumps spelling

}  // namespace top_icc
