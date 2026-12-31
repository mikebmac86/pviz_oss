# SPDX-License-Identifier: AGPL-3.0-only
# tests/helpers/rubyextract/helper.rb
#
# Native tests of the Ruby extractor (backend/pviz_engine/tools/rubyextract): Minitest (bundled with Ruby, no new
# dependency), run in the backend image, which has the extractor's Ruby and its pinned prism gem. Each test
# writes a small source file, runs the extractor's per-file Extractor on it, and checks the facts it emits; the
# Python engine reads exactly these facts. Run with tests/helpers/rubyextract/run.sh <backend image>.
# frozen_string_literal: true

require "minitest/autorun"
require "tmpdir"
require "fileutils"

LIB = ENV.fetch("PVIZ_RUBY_EXTRACT_LIB") { File.expand_path("../../../backend/pviz_engine/tools/rubyextract/lib", __dir__) }
$LOAD_PATH.unshift(LIB)
require "pviz_ruby_extract"

module ExtractHelpers
  # The extractor's record of one file (a Hash, as the CLI writes it). `files` adds other files of the repository
  # (an app/ directory makes a Rails app root for routes files).
  def extract(source, path: "lib/subject.rb", files: {}, rails_context: {})
    Dir.mktmpdir("rbx") do |root|
      { path => source }.merge(files).each do |rel, text|
        full = File.join(root, rel)
        FileUtils.mkdir_p(File.dirname(full))
        File.write(full, text)
      end
      PVizRubyExtract::Extractor.new(repo_root: root, rel_path: path, options: {}, rails_context: rails_context).extract
    end
  end

  # The calls of method `fq` (e.g. "Client#go", "Client.build"); the file's top-level calls for nil.
  def calls_of(record, fq = nil)
    return record["calls"] if fq.nil?

    method = record["methods"].find { |m| m["fq_name"] == fq }
    raise "no method #{fq}: #{record['methods'].map { |m| m['fq_name'] }}" unless method

    method["calls"]
  end

  # The one call named `name` on `line` of method `fq`.
  def call_at(record, fq, name, line)
    hits = calls_of(record, fq).select { |c| c["method"] == name && c.dig("loc", "line") == line }
    assert_equal 1, hits.size, "calls named #{name} on line #{line}: #{calls_of(record, fq).map { |c| [c['method'], c.dig('loc', 'line')] }}"
    hits.first
  end

  # 1-based line of the source line ending with `# MARKER`.
  def line_of(source, marker)
    source.lines.index { |l| l.rstrip.end_with?("# #{marker}") }&.+(1) || raise("no marker #{marker}")
  end
end

class Minitest::Test
  include ExtractHelpers
end
