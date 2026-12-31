# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/extractor.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    class Extractor 
        def initialize(repo_root:, rel_path:, options:, rails_context:) 
            @repo_root = repo_root
            @rel_path = rel_path 
            @options = options || {} 
            @rails_context = rails_context || {} 
            @abs_path = PathUtils.abs_for(repo_root, rel_path) 
        end 
        
        def extract 
            max_bytes = integer_option("max_bytes_per_file", 200_000_000) 
            size = File.size(@abs_path) 
            
            return skipped_file(size, max_bytes) if max_bytes.positive? && size > max_bytes 
            
            # PVIZ-RELAUNCH-013 (patch 0007): line metrics are counted on the bytes
            # (they only look at line breaks, blanks, `#` and `=begin`/`=end`, all
            # ASCII), so a file that is not valid UTF-8 no longer raises here. Prism
            # reads the file itself and honours its magic encoding comment.
            bytes = File.binread(@abs_path)
            bytes = bytes.byteslice(3, bytes.bytesize - 3) if bytes.start_with?("\xEF\xBB\xBF".b)
            metrics = FileMetrics.calculate(bytes)
            metrics["size_bytes"] = size 
            
            prism = AstHelpers.parse_file(@abs_path) 
            problems = [] 
            
            unless prism["available"] 
                problems << "prism_unavailable" 
            end 
            
            problems.concat(Array(prism["errors"]).map { |e| "prism_error:#{e}" }) 
            problems.concat(Array(prism["warnings"]).map { |w| "prism_warning:#{w}" }) 
            declared = source_encoding(prism["result"])
            unless bytes.dup.force_encoding(declared).valid_encoding?
                problems << "invalid_source_encoding:#{declared.name}"
            end
            
            root = prism["root"] 
            
            roots = @rails_context.fetch("autoload_roots", []) 
            rails = { 
                "role" => RailsPath.role_for(@rel_path), 
                "autoload_root" => roots.find { |root_path| @rel_path.start_with?(root_path + "/") }, 
                "expected_constants" => ZeitwerkMapper.expected_constants_for(@rel_path, roots), 
                "path_convention" => roots.any? ? "zeitwerk" : nil, 
                "dsl" => RailsDslExtractor.extract(root, rel_path: @rel_path, repo_root: @repo_root)
            }.compact 
            
            # Phase 7 (cross-talk clients): classes that `include HTTParty`, with their `base_uri` literal
            http_owners = root ? HttpClientExtractor.owners(root) : []
            rails["dsl"]["http_clients"] = http_owners if rails["dsl"].is_a?(Hash) && !http_owners.empty?
            # Phase 7 (2026-12-02): constant assignments, for URLs built from constants
            string_consts = root ? HttpClientExtractor.string_consts(root) : []
            rails["dsl"]["string_consts"] = string_consts if rails["dsl"].is_a?(Hash) && !string_consts.empty?
            start_blocks = root ? HttpClientExtractor.start_blocks(root) : []
            rails["dsl"]["http_start_blocks"] = start_blocks if rails["dsl"].is_a?(Hash) && !start_blocks.empty?

            declarations = DeclarationExtractor.extract(root) 
            # PVIZ-143 / PVIZ-065 (PASS-66): statement-exact ancestry and
            # class-body registration DSL facts.
            ancestry = root ? AncestryExtractor.extract(root) : nil 
            # PVIZ-222 (PASS-93): file-wide ivar writes (producer `ivar_guard`s).
            ivar_writes = root ? ProducerExtractor.ivar_writes(root) : nil
            methods, dynamic_method_defs = MethodExtractor.extract_with_dynamic_defs(root) 
            references = ReferenceExtractor.extract(root) 
            # PVIZ-180 (PASS-56): script-scope call sites and their bounded
            # local receiver bindings (caller identity `<file>` in Python).
            top_statements = root && AstHelpers.node_type?(root, "ProgramNode") ? AstHelpers.safe_call(root, :statements) : nil 
            top_calls = CallExtractor.extract_top_level(root) 
            top_binds = ReceiverBindExtractor.extract_from_method_body(top_statements) 
            requires = RequireExtractor.extract(root) 
            
            parse_error = problems.any? { |p| p.start_with?("prism_error:") } 
            invalid_text = problems.any? { |p| p.start_with?("invalid_source_encoding:") }
            
            Models.parsed_file( 
                ok: !parse_error, 
                parse_status: parse_error || invalid_text ? "warn" : "ok", 
                file_path: @rel_path, 
                metrics: metrics, 
                requires: requires, 
                declarations: declarations, 
                references: references, 
                methods: methods, 
                dynamic_method_defs: dynamic_method_defs, 
                calls: top_calls, 
                receiver_binds: top_binds, 
                ancestry: ancestry, 
                ivar_writes: ivar_writes,
                rails: rails, 
                problems: problems 
            ) 
        rescue StandardError => e 
            Models.parsed_file( 
                ok: false, 
                parse_status: "error", 
                file_path: @rel_path, 
                metrics: {}, 
                problems: [], 
                error: "#{e.class}:#{e.message}" 
            ) 
        end 
        
        private 
        
        # The encoding Prism used for the file (its magic comment, else UTF-8).
        def source_encoding(result)
            enc = result.respond_to?(:source) && result.source.respond_to?(:encoding) ? result.source.encoding : nil
            enc.is_a?(Encoding) ? enc : Encoding::UTF_8
        rescue StandardError
            Encoding::UTF_8
        end
        
        def integer_option(key, default) 
            value = @options[key] 
            value.nil? ? default : value.to_i 
        end 
        
        def skipped_file(size, max_bytes) 
            Models.parsed_file( 
                ok: false,
                parse_status: "skipped", 
                file_path: @rel_path, 
                metrics: { "size_bytes" => size }, 
                problems: ["file_too_large:#{size}:max=#{max_bytes}"], 
                error: "file_too_large" 
            ) 
        end 
    end 
end