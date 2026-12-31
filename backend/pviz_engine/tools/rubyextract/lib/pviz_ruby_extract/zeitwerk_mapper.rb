# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/zeitwerk_mapper.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module ZeitwerkMapper 
        module_function 
        DEFAULT_ROOTS = [ 
            "app/models", 
            "app/controllers", 
            "app/jobs", 
            "app/mailers", 
            "app/channels", 
            "app/helpers", 
            "app/services", 
            "app/policies", 
            "app/forms", 
            "app/queries", 
            "app/interactors", 
            "lib" 
        ].freeze 
        
        def autoload_roots(repo_root) 
            DEFAULT_ROOTS.select { |rel| Dir.exist?(File.join(repo_root, rel)) } 
        end 
        
        def expected_constants_for(rel, roots) 
            rel = rel.to_s.tr("\\", "/") 
            root = roots.find { |r| rel.start_with?(r + "/") } 
            return [] unless root 
            return [] unless rel.end_with?(".rb") 
            
            inner = rel.delete_prefix(root + "/").sub(/\.rb\z/, "") 
            return [] if inner.empty? 
            
            [camelize_path(inner)] 
        end 
        
        def camelize_path(path) 
            path.split("/").map { |part| camelize(part) }.join("::") 
        end 
        
        def camelize(snake) 
            snake.split("_").reject(&:empty?).map { |part| part[0].upcase + part[1..].to_s }.join 
        end 
    end 
end