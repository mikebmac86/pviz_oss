# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/analysis_builder.rb
# frozen_string_literal: true

require "time"

module PVizRubyExtract
    class AnalysisBuilder
        def initialize(repo_root:, request:)
            @repo_root = File.expand_path(repo_root)
            @request   = request
            @options   = request.fetch("options", {})
        end

        def build
            started = Time.now.utc
            project = ProjectDetector.detect(@repo_root)
            roots   = ZeitwerkMapper.autoload_roots(@repo_root)

            rails_context = {
                "rails_detected" => project["rails_detected"],
                "signals"        => project["signals"],
                "autoload_roots" => roots
            }

            files        = PathUtils.requested_files(@repo_root, @request)
            invalid_paths = PathUtils.invalid_path_requests(@request)
            parsed_files = {}

            files_escaped   = 0
            strings_escaped = 0
            files.each do |rel|
                rec = Extractor.new(
                    repo_root:     @repo_root,
                    rel_path:      rel,
                    options:       @options,
                    rails_context: rails_context
                ).extract
                # PVIZ-RELAUNCH-013 (patch 0007): valid UTF-8 before any index or
                # the JSON writer sees the record (TextSafety).
                rec, escaped = TextSafety.utf8_deep(rec)
                if escaped.positive?
                    files_escaped   += 1
                    strings_escaped += escaped
                    rec["problems"] = Array(rec["problems"]) + ["non_utf8_text_escaped:#{escaped}"]
                end
                parsed_files[rel] = rec
            end

            rekey_foreign_defs!(parsed_files)
            indexes    = build_indexes(parsed_files, rails_context)
            files_error = parsed_files.values.count { |rec| rec["parse_status"] != "ok" }

            {
                "schema_version" => "ruby_analysis@v1",
                "meta"           => {
                    "tool"           => "pviz-ruby-extract",
                    "version"        => VERSION,
                    "parser"         => AstHelpers.prism_available? ? "prism_static_hybrid" : "static_regex_fallback",
                    "created"        => started.iso8601,
                    "repo_root"      => @repo_root,
                    "rails_detected" => project["rails_detected"],
                    "rails_signals"  => project["signals"],
                    "autoload_roots" => roots,
                    "files_in"       => files.length,
                    "files_parsed"   => parsed_files.length - files_error,
                    "files_error"    => files_error,
                    "files_with_escaped_text" => files_escaped,
                    "strings_escaped"         => strings_escaped,
                    "files_invalid_path"      => invalid_paths.length
                },
                "files"    => parsed_files,
                "indexes"  => indexes,
                "problems" => invalid_paths.map { |rel| "invalid_path_encoding:#{TextSafety.utf8(rel)}" }
            }
        end

        private

        # PVIZ-143 (PASS-66): `def Const.x` written inside another owner is
        # a singleton method of Const. It is re-keyed to `R.x` (owner R,
        # singleton context, `foreign_def` marker) only when the spelling
        # resolves to exactly ONE declared class/module of the analyzed
        # files: `::A::B` root-anchored, otherwise the enclosing namespaces
        # of the lexical owner innermost first, then the root. Unknown,
        # shadowed or non-module constants keep the legacy `Owner#x` fq.
        def rekey_foreign_defs!(parsed_files)
            kinds = Hash.new { |h, k| h[k] = [] }
            parsed_files.each_value do |rec|
                Array(rec["declarations"]).each do |d|
                    fq = d["fq_name"] || d["name"]
                    kinds[fq] |= [d["kind"]] if fq
                end
            end

            parsed_files.each_value do |rec|
                Array(rec["methods"]).each do |m|
                    next unless m["owner_context"] == "foreign" && m["def_receiver"]

                    target = resolve_owner_constant(m["def_receiver"], m["owner"], kinds)
                    next unless target

                    m["owner"]         = target
                    m["fq_name"]       = "#{target}.#{m["name"]}"
                    m["kind"]          = "singleton_method"
                    m["owner_context"] = "singleton"
                    m["foreign_def"]   = true
                end
            end
        end

        def resolve_owner_constant(text, owner, kinds)
            hits = []
            if text.start_with?("::")
                hits << text[2..]
            else
                parts = owner.to_s.split("::").reject(&:empty?)
                parts.length.downto(1) do |i|
                    hits << "#{parts[0...i].join("::")}::#{text}"
                end
                hits << text
            end
            hits = hits.select { |c| kinds.key?(c) }.uniq
            return nil unless hits.length == 1
            return nil unless [["class"], ["module"]].include?(kinds[hits.first])

            hits.first
        end

        def build_indexes(parsed_files, rails_context)
            # Build method_index once and pass it into call_index so the latter
            # does not have to rebuild it internally (avoiding a full second pass).
            method_index = Indexes::MethodIndex.build(parsed_files)

            {
                "constants" => Indexes::ConstantIndex.build(parsed_files),
                "methods"   => method_index,
                "calls"     => Indexes::CallIndex.build(parsed_files, method_index: method_index),
                "requires"  => Indexes::RequireIndex.build(parsed_files, @repo_root),
                "rails"     => Indexes::RailsIndex.build(parsed_files, rails_context),
                "bundler"   => BundlerExtractor.extract(@repo_root)
            }
        end
    end
end