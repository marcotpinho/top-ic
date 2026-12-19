#include "result_writer.hpp"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <vector>

#ifdef TOPCC_USE_ZLIB
#include <zlib.h>
#endif

namespace top_icc::cc {

namespace {

void write_file(const std::string& path, const std::string& bytes) {
  std::ofstream out(path, std::ios::binary | std::ios::trunc);
  if (!out) throw std::runtime_error("cannot write " + path);
  out.write(bytes.data(), static_cast<std::streamsize>(bytes.size()));
  out.close();
  if (!out) throw std::runtime_error("write failed for " + path);
}

std::uint32_t crc32_bytes(const std::string& data) {
  static std::uint32_t table[256];
  static bool ready = false;
  if (!ready) {
    for (std::uint32_t i = 0; i < 256; ++i) {
      std::uint32_t c = i;
      for (int k = 0; k < 8; ++k) c = (c & 1) ? 0xEDB88320U ^ (c >> 1) : (c >> 1);
      table[i] = c;
    }
    ready = true;
  }
  std::uint32_t crc = 0xFFFFFFFFU;
  for (unsigned char ch : data) crc = table[(crc ^ ch) & 0xFFU] ^ (crc >> 8);
  return crc ^ 0xFFFFFFFFU;
}

void le32(std::string& s, std::uint32_t v) {
  for (int i = 0; i < 4; ++i) s.push_back(static_cast<char>((v >> (8 * i)) & 0xFFU));
}

// Valid gzip member made of stored (uncompressed) deflate blocks.
std::string gzip_stored(const std::string& text) {
  std::string out("\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff", 10);
  std::size_t pos = 0;
  do {
    std::size_t n = std::min<std::size_t>(65535, text.size() - pos);
    bool last = pos + n >= text.size();
    out.push_back(last ? 1 : 0);
    out.push_back(static_cast<char>(n & 0xFF));
    out.push_back(static_cast<char>((n >> 8) & 0xFF));
    out.push_back(static_cast<char>(~n & 0xFF));
    out.push_back(static_cast<char>((~n >> 8) & 0xFF));
    out.append(text, pos, n);
    pos += n;
  } while (pos < text.size());
  le32(out, crc32_bytes(text));
  le32(out, static_cast<std::uint32_t>(text.size()));
  return out;
}

#ifdef TOPCC_USE_ZLIB
bool gzip_zlib(const std::string& text, std::string& out) {
  z_stream zs{};
  if (deflateInit2(&zs, 6, Z_DEFLATED, 15 + 16, 8, Z_DEFAULT_STRATEGY) != Z_OK) return false;
  out.resize(deflateBound(&zs, static_cast<uLong>(text.size())) + 64);
  zs.next_in = reinterpret_cast<Bytef*>(const_cast<char*>(text.data()));
  zs.avail_in = static_cast<uInt>(text.size());
  zs.next_out = reinterpret_cast<Bytef*>(out.data());
  zs.avail_out = static_cast<uInt>(out.size());
  int rc = deflate(&zs, Z_FINISH);
  out.resize(zs.total_out);
  deflateEnd(&zs);
  return rc == Z_STREAM_END;
}
#endif

bool gzip_subprocess(const std::string& text, const std::string& dest) {
  std::string quoted = "'";
  for (char c : dest) {
    if (c == '\'') quoted += "'\\''";
    else quoted.push_back(c);
  }
  quoted += "'";
  std::string cmd = "gzip -n -6 -c 2>/dev/null > " + quoted;
  FILE* pipe = popen(cmd.c_str(), "w");
  if (!pipe) return false;
  bool ok = std::fwrite(text.data(), 1, text.size(), pipe) == text.size();
  int rc = pclose(pipe);
  return ok && rc == 0;
}

}  // namespace

void write_text_atomic(const std::string& path, const std::string& text) {
  std::string tmp = path + ".tmp";
  write_file(tmp, text);
  std::filesystem::rename(tmp, path);
}

void write_gzip_atomic(const std::string& path, const std::string& text) {
  std::string tmp = path + ".tmp";
#ifdef TOPCC_USE_ZLIB
  std::string packed;
  if (gzip_zlib(text, packed)) {
    write_file(tmp, packed);
    std::filesystem::rename(tmp, path);
    return;
  }
#endif
  if (!gzip_subprocess(text, tmp)) write_file(tmp, gzip_stored(text));
  std::filesystem::rename(tmp, path);
}

}  // namespace top_icc::cc
