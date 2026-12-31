# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/file_metrics.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module FileMetrics 
        module_function 
        
        def calculate(text) 
            loc = 0 
            sloc = 0 
            comment_lines = 0 
            blank_lines = 0 
            in_block_comment = false 
            text.each_line do |line| 
                loc += 1 
                stripped = line.strip 
                
                if stripped.empty? 
                    blank_lines += 1 
                    next 
                end 
                
                if in_block_comment 
                    comment_lines += 1 
                    in_block_comment = false if stripped.include?("=end") 
                    next 
                end 
                
                if stripped.start_with?("=begin") 
                    comment_lines += 1 
                    in_block_comment = true unless stripped.include?("=end") 
                    next 
                end 
                
                if stripped.start_with?("#") 
                    comment_lines += 1 
                    next 
                end 
                
                sloc += 1 
            end 
            
            { 
                "loc" => loc, 
                "sloc" => sloc, 
                "comment_lines" => comment_lines, 
                "blank_lines" => blank_lines, 
                "comment_pct" => loc.positive? ? comment_lines.to_f / loc : nil 
            } 
        end 
    end 
end