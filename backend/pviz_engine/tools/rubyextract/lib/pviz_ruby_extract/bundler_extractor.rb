# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/bundler_extractor.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module BundlerExtractor 
        module_function 
        
        GEM_RE = /^\s*gem\s+["']([^"']+)["']/.freeze 
        LOCK_SPEC_RE = /^\s{4}([A-Za-z0-9_.-]+)\s+\(([^)]+)\)/.freeze 
        GEMSPEC_DEP_RE = /^\s*s\.add_(?:runtime_|development_)?dependency\s+["']([^"']+)["']/.freeze 
        
        def extract(repo_root) 
            { 
                "declared_gems" => declared_gems(repo_root), 
                "locked_gems" => locked_gems(repo_root), 
                "gemspec_dependencies" => gemspec_dependencies(repo_root) 
            } 
        end 
        
        def declared_gems(repo_root) 
            path = File.join(repo_root, "Gemfile") 
            return [] unless File.file?(path) 
            
            File.readlines(path, chomp: true).filter_map do |line| 
                m = AstHelpers.strip_comment(line).match(GEM_RE) 
                m && m[1] 
            end.uniq.sort 
        rescue StandardError 
            [] 
        end 
        
        def locked_gems(repo_root) 
            path = File.join(repo_root, "Gemfile.lock") 
            return [] unless File.file?(path) 
            
            File.readlines(path, chomp: true).filter_map do |line| 
                m = line.match(LOCK_SPEC_RE) 
                m && m[1] 
            end.uniq.sort 
        rescue StandardError 
            [] 
        end 
        
        def gemspec_dependencies(repo_root) 
            Dir.glob(File.join(repo_root, "*.gemspec")).flat_map do |path| 
                File.readlines(path, chomp: true).filter_map do |line| 
                    m = AstHelpers.strip_comment(line).match(GEMSPEC_DEP_RE) 
                    m && m[1] 
                end 
            end.uniq.sort 
        rescue StandardError 
            [] 
        end 
    end 
end