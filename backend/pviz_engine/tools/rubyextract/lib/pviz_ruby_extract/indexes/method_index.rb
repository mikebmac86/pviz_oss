# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/indexes/method_index.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module Indexes 
        module MethodIndex 
            module_function 
            
            def build(parsed_files) 
                declared = {} 
                by_file = {} 
                by_owner = {} 
                parsed_files.each do |rel, rec| 
                    methods = Array(rec["methods"]) 
                    by_file[rel] = [] 
                    
                    methods.each do |m| 
                        fq = m["fq_name"] || m["name"] 
                        next if fq.to_s.empty? 
                        
                        entry = { 
                            "file" => rel, 
                            "line" => m.dig("loc", "line"), 
                            "visibility" => m["visibility"], 
                            "kind" => m["kind"], 
                            "owner" => m["owner"] 
                        }.compact 
                        
                        (declared[fq] ||= []) << entry 
                        by_file[rel] << fq 
                        
                        owner = m["owner"] 
                        (by_owner[owner] ||= []) << fq if owner 
                    end 
                    
                    by_file[rel].uniq! 
                    by_file[rel].sort! 
                end 
                
                { 
                    "declared" => sort_hash_entry_arrays(declared), 
                    "by_file" => by_file.sort.to_h, 
                    "by_owner" => by_owner.transform_values { |v| v.uniq.sort }.sort.to_h 
                } 
            end 
            
            def sort_hash_entry_arrays(h) 
                h.transform_values { |v| v.sort_by { |e| [e["file"].to_s, e["line"].to_i] } }.sort.to_h 
            end 
        end 
    end 
end