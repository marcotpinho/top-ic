#include "json.hpp"

#include <charconv>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>

namespace top_icc {

bool Json::as_bool() const {
  if (type_ != Type::Bool) throw std::runtime_error("JSON value is not a boolean");
  return i_ != 0;
}
std::int64_t Json::as_int() const {
  if (type_ == Type::Int) return i_;
  if (type_ == Type::Double) return static_cast<std::int64_t>(d_);
  throw std::runtime_error("JSON value is not a number");
}
double Json::as_double() const {
  if (type_ == Type::Double) return d_;
  if (type_ == Type::Int) return static_cast<double>(i_);
  throw std::runtime_error("JSON value is not a number");
}
const std::string& Json::as_string() const {
  if (type_ != Type::String) throw std::runtime_error("JSON value is not a string");
  return s_;
}

Json Json::item(std::size_t i) const { return lazy_ ? lazy_->row(i) : items_.at(i); }

const Json* Json::find(const std::string& key) const {
  for (std::size_t i = 0; i < keys_.size(); ++i)
    if (keys_[i] == key) return &vals_[i];
  return nullptr;
}
bool Json::has(const std::string& key) const { return find(key) != nullptr; }
const Json& Json::at(const std::string& key) const {
  const Json* p = find(key);
  if (!p) throw std::runtime_error("Missing JSON key: " + key);
  return *p;
}
void Json::set(const std::string& key, Json v) {
  for (std::size_t i = 0; i < keys_.size(); ++i)
    if (keys_[i] == key) { vals_[i] = std::move(v); return; }
  keys_.push_back(key);
  vals_.push_back(std::move(v));
}

namespace {

struct Parser {
  const std::string& t;
  std::size_t p = 0;
  explicit Parser(const std::string& text) : t(text) {}

  [[noreturn]] void fail(const char* msg) const {
    throw std::runtime_error(std::string("JSON parse error: ") + msg + " at " + std::to_string(p));
  }
  void ws() { while (p < t.size() && (t[p] == ' ' || t[p] == '\n' || t[p] == '\t' || t[p] == '\r')) ++p; }
  bool eat(const char* lit) {
    std::size_t n = std::char_traits<char>::length(lit);
    if (t.compare(p, n, lit) == 0) { p += n; return true; }
    return false;
  }

  Json value() {
    ws();
    if (p >= t.size()) fail("unexpected end");
    char c = t[p];
    if (c == '{') return object();
    if (c == '[') return array();
    if (c == '"') return Json(string());
    if (eat("true")) return Json(true);
    if (eat("false")) return Json(false);
    if (eat("null")) return Json();
    if (eat("NaN")) return Json(NAN);
    if (eat("Infinity")) return Json(INFINITY);
    if (eat("-Infinity")) return Json(-INFINITY);
    return number();
  }

  Json number() {
    std::size_t s = p;
    bool real = false;
    if (t[p] == '-') ++p;
    while (p < t.size()) {
      char c = t[p];
      if (c >= '0' && c <= '9') ++p;
      else if (c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') { real = true; ++p; }
      else break;
    }
    if (p == s) fail("bad value");
    std::string tok = t.substr(s, p - s);
    if (!real) {
      errno = 0;
      char* end = nullptr;
      long long v = std::strtoll(tok.c_str(), &end, 10);
      if (errno == 0 && end && *end == '\0') return Json(v);
    }
    return Json(std::strtod(tok.c_str(), nullptr));
  }

  static void utf8(std::string& out, unsigned cp) {
    if (cp < 0x80) out += char(cp);
    else if (cp < 0x800) { out += char(0xC0 | (cp >> 6)); out += char(0x80 | (cp & 0x3F)); }
    else if (cp < 0x10000) { out += char(0xE0 | (cp >> 12)); out += char(0x80 | ((cp >> 6) & 0x3F)); out += char(0x80 | (cp & 0x3F)); }
    else { out += char(0xF0 | (cp >> 18)); out += char(0x80 | ((cp >> 12) & 0x3F)); out += char(0x80 | ((cp >> 6) & 0x3F)); out += char(0x80 | (cp & 0x3F)); }
  }

  std::string string() {
    std::string out;
    ++p;
    while (true) {
      if (p >= t.size()) fail("unterminated string");
      char c = t[p++];
      if (c == '"') break;
      if (c != '\\') { out += c; continue; }
      if (p >= t.size()) fail("bad escape");
      char e = t[p++];
      switch (e) {
        case '"': out += '"'; break;
        case '\\': out += '\\'; break;
        case '/': out += '/'; break;
        case 'b': out += '\b'; break;
        case 'f': out += '\f'; break;
        case 'n': out += '\n'; break;
        case 'r': out += '\r'; break;
        case 't': out += '\t'; break;
        case 'u': {
          auto hex4 = [&]() {
            if (p + 4 > t.size()) fail("bad unicode escape");
            unsigned v = std::strtoul(t.substr(p, 4).c_str(), nullptr, 16);
            p += 4;
            return v;
          };
          unsigned cp = hex4();
          if (cp >= 0xD800 && cp < 0xDC00 && t.compare(p, 2, "\\u") == 0) {
            p += 2;
            unsigned lo = hex4();
            cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
          }
          utf8(out, cp);
          break;
        }
        default: fail("bad escape");
      }
    }
    return out;
  }

  Json array() {
    Json a = Json::array();
    ++p;
    ws();
    if (p < t.size() && t[p] == ']') { ++p; return a; }
    while (true) {
      a.push_back(value());
      ws();
      if (p >= t.size()) fail("unterminated array");
      if (t[p] == ',') { ++p; continue; }
      if (t[p] == ']') { ++p; break; }
      fail("expected , or ]");
    }
    return a;
  }

  Json object() {
    Json o = Json::object();
    ++p;
    ws();
    if (p < t.size() && t[p] == '}') { ++p; return o; }
    while (true) {
      ws();
      if (p >= t.size() || t[p] != '"') fail("expected key");
      std::string k = string();
      ws();
      if (p >= t.size() || t[p] != ':') fail("expected :");
      ++p;
      o.set(k, value());
      ws();
      if (p >= t.size()) fail("unterminated object");
      if (t[p] == ',') { ++p; continue; }
      if (t[p] == '}') { ++p; break; }
      fail("expected , or }");
    }
    return o;
  }
};

void escape(std::string& out, const std::string& s) {
  out += '"';
  for (unsigned char c : s) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      case '\b': out += "\\b"; break;
      case '\f': out += "\\f"; break;
      default:
        if (c < 0x20) { char b[8]; std::snprintf(b, sizeof b, "\\u%04x", c); out += b; }
        else out += char(c);
    }
  }
  out += '"';
}

}  // namespace

Json Json::parse(const std::string& text) {
  Parser ps(text);
  Json v = ps.value();
  ps.ws();
  if (ps.p != text.size()) ps.fail("trailing data");
  return v;
}

Json Json::parse_file(const std::string& path) {
  std::ifstream in(path, std::ios::binary);
  if (!in) throw std::runtime_error("Cannot open " + path);
  std::stringstream ss;
  ss << in.rdbuf();
  return parse(ss.str());
}

std::string format_double(double v) {
  if (std::isnan(v)) return "NaN";
  if (std::isinf(v)) return v > 0 ? "Infinity" : "-Infinity";
  char buf[64];
  auto r = std::to_chars(buf, buf + sizeof buf, v, std::chars_format::scientific);
  std::string sci(buf, r.ptr);  // d.ddde[+-]XX, shortest round-trip digits
  bool neg = sci[0] == '-';
  if (neg) sci.erase(0, 1);
  std::size_t epos = sci.find('e');
  std::string mant = sci.substr(0, epos);
  int exp10 = std::atoi(sci.c_str() + epos + 1);
  std::string digits;
  for (char c : mant) if (c != '.') digits += c;
  int decpt = exp10 + 1;  // position of the decimal point relative to digits
  std::string out;
  if (-4 < decpt && decpt <= 16) {
    if (decpt <= 0) out = "0." + std::string(-decpt, '0') + digits;
    else if (std::size_t(decpt) >= digits.size()) out = digits + std::string(decpt - digits.size(), '0') + ".0";
    else out = digits.substr(0, decpt) + "." + digits.substr(decpt);
  } else {
    out = digits.substr(0, 1);
    if (digits.size() > 1) out += "." + digits.substr(1);
    int e = decpt - 1;
    char eb[16];
    std::snprintf(eb, sizeof eb, "e%c%02d", e < 0 ? '-' : '+', e < 0 ? -e : e);
    out += eb;
  }
  return neg ? "-" + out : out;
}

void Json::dump_to(std::string& out, int indent, int level) const {
  auto nl = [&](int lv) {
    if (indent >= 0) { out += '\n'; out.append(std::size_t(indent) * lv, ' '); }
  };
  switch (type_) {
    case Type::Null: out += "null"; break;
    case Type::Bool: out += i_ ? "true" : "false"; break;
    case Type::Int: out += std::to_string(i_); break;
    case Type::Double: out += format_double(d_); break;
    case Type::String: escape(out, s_); break;
    case Type::Array:
      if (size() == 0) { out += "[]"; break; }
      out += '[';
      for (std::size_t i = 0; i < size(); ++i) {
        if (i) out += indent >= 0 ? "," : ", ";
        nl(level + 1);
        if (lazy_) item(i).dump_to(out, indent, level + 1);
        else items_[i].dump_to(out, indent, level + 1);
      }
      nl(level);
      out += ']';
      break;
    case Type::Object:
      if (keys_.empty()) { out += "{}"; break; }
      out += '{';
      for (std::size_t i = 0; i < keys_.size(); ++i) {
        if (i) out += indent >= 0 ? "," : ", ";
        nl(level + 1);
        escape(out, keys_[i]);
        out += ": ";
        vals_[i].dump_to(out, indent, level + 1);
      }
      nl(level);
      out += '}';
      break;
  }
}

std::string Json::dump(int indent) const {
  std::string out;
  dump_to(out, indent, 0);
  return out;
}

}  // namespace top_icc
