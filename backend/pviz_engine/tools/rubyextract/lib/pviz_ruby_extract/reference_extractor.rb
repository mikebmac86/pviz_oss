# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/reference_extractor.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module ReferenceExtractor 
        module_function 
        
        IGNORE = %w[ 
            String Integer Float Numeric Array Hash Set Symbol Object Class Module BasicObject 
            TrueClass FalseClass NilClass StandardError RuntimeError ArgumentError NameError 
        ].freeze 
        
        def extract(root) 
            refs = [] 
            
            AstHelpers.walk(root) do |node| 
                type = AstHelpers.node_type(node) 
                
                next unless %w[ 
                    ConstantReadNode 
                    ConstantPathNode 
                    ConstantWriteNode 
                    ConstantPathWriteNode 
                ].include?(type) 
                
                name = AstHelpers.constant_name(node) 
                next if name.nil? || name.empty? 
                next if IGNORE.include?(name) 
                
                refs << { 
                    "kind" => "constant_ref", 
                    "name" => name, 
                    "fq_name" => name, 
                    "context" => context_for(node), 
                    "loc" => AstHelpers.loc(node) 
                }.compact 
            end 
            
            dedupe(refs) 
        end 
        
        def context_for(node) 
            parent_type = infer_parent_context(node) 
            return parent_type if parent_type 
            
            case AstHelpers.node_type(node) 
            when "ConstantWriteNode", "ConstantPathWriteNode" 
                "declaration" 
            else 
                "body" 
            end 
        end 
        
        def infer_parent_context(_node) 
            nil 
        end 
        
        def dedupe(refs)
        counts = Hash.new(0)
        refs.each { |ref| counts[ref["fq_name"]] += 1 }
        counts.map { |fq_name, count| { "fq_name" => fq_name, "count" => count } }
                .sort_by { |r| r["fq_name"] }
        end
    end 
end