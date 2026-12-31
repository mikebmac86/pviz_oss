# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/require_extractor.rb 
# frozen_string_literal: true 

module PVizRubyExtract
    module RequireExtractor 
        module_function 
        
        DIRECT_LOAD_METHODS = %w[require require_relative load].freeze 
        
        def extract(root) 
            out = [] 
            
            AstHelpers.walk(root) do |node| 
                next unless AstHelpers.node_type?(node, "CallNode") 
                
                name = AstHelpers.call_name(node) 
                next unless name 
                
                if DIRECT_LOAD_METHODS.include?(name)
                    # fork patch 0116: only Kernel's own require / require_relative / load
                    out << extract_direct_load(node, name) if file_load_call?(node)
                elsif name == "autoload" 
                    out << extract_autoload(node) 
                elsif name == "gem" 
                    out << extract_gem(node) 
                end 
            end 
            
            out.compact 
        end 
        
        # Fork patch 0116: require / require_relative / load name a file only when they are
        # Kernel's: called without a receiver (or on Kernel itself) and not with a symbol. Any
        # other method of that name (params.require(:user), YAML.load(text), Marshal.load(data))
        # is an ordinary call; it used to become a require record, and a matching file name
        # (user.rb) an import edge at confidence 1.0.
        def file_load_call?(node)
            recv = AstHelpers.safe_call(node, :receiver)
            unless recv.nil?
                kernel = %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(recv)) &&
                    AstHelpers.constant_name(recv) == "Kernel"
                return false unless kernel
            end
            arg = AstHelpers.first_argument(node)
            !(arg && AstHelpers.node_type?(arg, "SymbolNode"))
        end

        def extract_direct_load(node, name) 
            arg = AstHelpers.first_argument(node) 
            
            if AstHelpers.dynamic_string?(arg) 
                return { 
                    "kind" => name, 
                    "spec" => nil, 
                    "raw" => AstHelpers.source(node), 
                    "dynamic" => true, 
                    "loc" => AstHelpers.loc(node) 
                } 
            end 
            
            spec = AstHelpers.string_literal(arg) 
            
            { 
                "kind" => name, 
                "spec" => spec, 
                "raw" => spec ? nil : AstHelpers.source(node), 
                "dynamic" => spec.nil?, 
                "loc" => AstHelpers.loc(node) 
            }.compact 
        end 
        
        def extract_autoload(node) 
            args = AstHelpers.arguments_nodes(node) 
            symbol = AstHelpers.string_literal(args[0]) 
            spec = AstHelpers.string_literal(args[1]) 
            
            { 
                "kind" => "autoload", 
                "symbol" => symbol, 
                "spec" => spec, 
                "raw" => spec ? nil : AstHelpers.source(node), 
                "dynamic" => spec.nil?, 
                "loc" => AstHelpers.loc(node) 
            }.compact 
        end 
        
        def extract_gem(node) 
            spec = AstHelpers.string_literal(AstHelpers.first_argument(node)) 
            
            { 
                "kind" => "gem", 
                "spec" => spec, 
                "raw" => spec ? nil : AstHelpers.source(node), 
                "dynamic" => spec.nil?, 
                "loc" => AstHelpers.loc(node) 
            }.compact 
        end 
    end 
end