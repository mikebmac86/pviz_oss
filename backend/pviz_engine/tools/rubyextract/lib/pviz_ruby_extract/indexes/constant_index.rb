# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/indexes/constant_index.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module Indexes 
        module ConstantIndex 
            module_function 
            
            def build(parsed_files) 
                declared = {} 
                expected = {} 
                by_file = {} 
                ambiguous = {} 

                parsed_files.each do |rel, rec| 
                    decls = Array(rec["declarations"]).filter_map { |d| d["fq_name"] if %w[class module constant].include?(d["kind"]) } 
                    exps = Array(rec.dig("rails", "expected_constants")) 
                    
                    decls.each { |name| (declared[name] ||= []) << rel } 
                    exps.each { |name| (expected[name] ||= []) << rel } 
                    
                    by_file[rel] = { 
                        "declared" => decls.uniq.sort, 
                        "expected" => exps.uniq.sort, 
                        "status" => match_status(decls, exps) 
                    } 
                end 
                
                declared.each do |name, files| 
                    ambiguous[name] = files.uniq.sort if files.uniq.length > 1 
                end 
                
                { 
                    "declared" => sort_hash_arrays(declared), 
                    "expected" => sort_hash_arrays(expected), 
                    "by_file" => by_file.sort.to_h, 
                    "ambiguous" => ambiguous.sort.to_h, 
                    "missing_expected" => missing_expected(by_file), 
                    "mismatched_files" => mismatched_files(by_file) 
                } 
            end 
            
            def match_status(declared, expected) 
                d = declared.uniq 
                e = expected.uniq 
                
                return "not_applicable" if e.empty? 
                return "missing_expected_constant" if d.empty? 
                return "matches_convention" if (e - d).empty? 
                return "multiple_constants" if d.length > 1 
                
                "namespace_mismatch" 
            end 
            
            def missing_expected(by_file) 
                by_file.select { |_rel, rec| rec["status"] == "missing_expected_constant" } 
            end 
            
            def mismatched_files(by_file) 
                by_file.select { |_rel, rec| %w[namespace_mismatch multiple_constants].include?(rec["status"]) } 
            end 
            
            def sort_hash_arrays(h) 
                h.transform_values { |v| v.uniq.sort }.sort.to_h 
            end 
        end 
    end 
end