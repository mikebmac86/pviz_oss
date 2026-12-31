# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/cli.rb 
# frozen_string_literal: true

require "json"
require "optparse"

module PVizRubyExtract
    class CLI
        def self.run(argv)
            new(argv).run
        rescue SystemExit
            raise 
        rescue StandardError => e
            warn "[pviz-ruby-extract] #{e.class}: #{e.message}"
            warn e.backtrace.first(8).join("\n") if ENV["PVIZ_RUBY_EXTRACT_DEBUG"]
            1
        end

        def initialize(argv) 
            @argv = argv.dup 
            @repo_root = nil 
            @files_json = nil 
            @out = nil 
        end

        def run 
            parse_args! 
            
            request = load_request(@files_json) 
            repo_root = File.expand_path(@repo_root || request["repo_root"].to_s) 
            
            result = AnalysisBuilder.new( 
                repo_root: repo_root, 
                request: request 
            ).build 
            
            # Engine patch 0040 (ENGINE-CORE-03 R2): the result is read once by the engine (json.loads) and kept
            # as ruby_analysis.json; compact JSON (no indentation) is the same content in far fewer bytes.
            JsonWriter.write_json(@out, result, compact: true) 
            0 
        end

        private 
        
        def parse_args! 
            parser = OptionParser.new do |opts| 
                opts.banner = "Usage: pviz-ruby-extract --repo-root PATH --files-json PATH --out PATH" 
                
                opts.on("--repo-root PATH", "Repository root") do |v| 
                    @repo_root = v 
                end 
                
                opts.on("--files-json PATH", "Ruby analysis request JSON") do |v| 
                    @files_json = v 
                end 
                
                opts.on("--out PATH", "Output ruby_analysis@v1 JSON path") do |v| 
                    @out = v 
                end 
                
                opts.on("--version", "Print version") do 
                    puts VERSION 
                    exit 0 
                end 
                
                opts.on("-h", "--help", "Show help") do 
                    puts opts 
                    exit 0 
                end 
            end

            parser.parse!(@argv) 
            
            raise ArgumentError, "--files-json is required" if blank?(@files_json) 
            raise ArgumentError, "--out is required" if blank?(@out) 
        end 
        
        def load_request(path) 
            data = JSON.parse(File.read(path)) 
            raise ArgumentError, "request JSON must be an object" unless data.is_a?(Hash) 
            
            schema = data["schema_version"].to_s 
            unless schema == "ruby_analysis_request@v1" 
                raise ArgumentError, "unexpected request schema_version: #{schema.inspect}" 
            end 
            
            data 
        end 
        
        def blank?(value) 
            value.nil? || value.to_s.strip.empty? 
        end 
    end 
end