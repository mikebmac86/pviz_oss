# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/models.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module Models 
        module_function 
        
        def parsed_file( 
            ok:, 
            parse_status:, 
            file_path:, 
            metrics: {}, 
            requires: [], 
            declarations: [], 
            references: [], 
            methods: [], 
            dynamic_method_defs: nil, 
            calls: nil, 
            receiver_binds: nil, 
            ancestry: nil, 
            ivar_writes: nil,
            rails: {}, 
            problems: [], 
            error: nil 
        ) 
            { 
                "ok" => ok, 
                "parse_status" => parse_status, 
                "file_path" => file_path, 
                "loc" => metrics["loc"], 
                "sloc" => metrics["sloc"], 
                "comment_lines" => metrics["comment_lines"], 
                "blank_lines" => metrics["blank_lines"], 
                "comment_pct" => metrics["comment_pct"], 
                "size_bytes" => metrics["size_bytes"], 
                "requires" => requires, 
                "declarations" => declarations, 
                "references" => references, 
                "methods" => methods, 
                "dynamic_method_defs" => dynamic_method_defs, 
                "calls" => calls, 
                "receiver_binds" => receiver_binds, 
                "ancestry" => ancestry, 
                "ivar_writes" => ivar_writes,
                "rails" => rails, 
                "problems" => problems,
                "error" => error 
            }.compact 
        end 
    end 
end