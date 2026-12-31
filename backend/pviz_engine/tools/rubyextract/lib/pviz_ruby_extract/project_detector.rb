# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/project_detector.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module ProjectDetector 
        module_function 
        
        def detect(repo_root) 
            signals = [] 
            signals << "config/application.rb" if File.file?(File.join(repo_root, "config", "application.rb")) 
            signals << "config/routes.rb" if File.file?(File.join(repo_root, "config", "routes.rb")) 
            signals << "config/environment.rb" if File.file?(File.join(repo_root, "config", "environment.rb")) 
            signals << "bin/rails" if File.file?(File.join(repo_root, "bin", "rails")) 
            signals << "app/models" if Dir.exist?(File.join(repo_root, "app", "models")) 
            signals << "app/controllers" if Dir.exist?(File.join(repo_root, "app", "controllers")) 
            
            gemfile = File.join(repo_root, "Gemfile") 
            if File.file?(gemfile) 
                text = File.read(gemfile) 
                signals << "Gemfile:rails" if text.match?(/^\s*gem\s+["']rails["']/) 
            end 
            
            { 
                "rails_detected" => signals.any?, 
                "signals" => signals 
            } 
        end 
        
        def safe_read(path)
            File.read(path, mode: "r:bom|utf-8") 
        rescue StandardError 
            "" 
        end
    end 
end