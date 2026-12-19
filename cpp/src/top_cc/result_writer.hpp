// Result file output: plain text and gzip (system gzip via pipe, optional zlib, stored-block fallback).
#pragma once
#include <string>

namespace top_icc::cc {

void write_text_atomic(const std::string& path, const std::string& text);

// Writes `text` gzip-compressed to `path` (via a temporary file and rename). Deterministic output (no mtime/name).
void write_gzip_atomic(const std::string& path, const std::string& text);

}  // namespace top_icc::cc
