# SPDX-License-Identifier: AGPL-3.0-only
# tests/helpers/rubyextract/line_coverage.rb - line coverage of the Ruby extractor under its native tests (Ruby's
# standard Coverage module, no gem). All test files run in one process; the per-file table and a summary line
# (RUBY_EXTRACT_COVERAGE) are printed after Minitest. Run with PVIZ_RUBY_COVERAGE=1 tests/helpers/rubyextract/run.sh.
# frozen_string_literal: true

require "coverage"
Coverage.start(lines: true)
at_exit do
  res = Coverage.result
  tot = hit = 0
  rows = []
  res.each do |f, d|
    next unless f.start_with?("/rubyextract/lib/")
    lines = d[:lines].compact
    n = lines.size; h = lines.count { |x| x > 0 }
    tot += n; hit += h
    rows << [f.sub("/rubyextract/lib/", ""), n, h]
  end
  rows.sort_by { |r| -(r[1] - r[2]) }.each { |f, n, h| printf("%-55s %5d %5d %5.1f%%\n", f, n, h, 100.0 * h / [n, 1].max) }
  printf("RUBY_EXTRACT_COVERAGE files=%d lines=%d executed=%d pct=%.1f\n", rows.size, tot, hit, 100.0 * hit / [tot, 1].max)
end
Dir["/t/test_*.rb"].sort.each { |f| require f }
