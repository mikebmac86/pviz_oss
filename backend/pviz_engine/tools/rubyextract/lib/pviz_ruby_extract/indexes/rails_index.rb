# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/indexes/rails_index.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module Indexes 
        module RailsIndex 
            module_function 
            
            def build(parsed_files, rails_context) 
                roles_by_file = {} 
                by_role = Hash.new { |h, k| h[k] = [] } 
                associations = {} 
                callbacks = {} 
                validations = {} 
                scopes = {} 
                routes = {} 
                parsed_files.each do |rel, rec| 
                    role = rec.dig("rails", "role") || "unknown" 
                    roles_by_file[rel] = role 
                    by_role[role] << rel 
                    
                    dsl = rec.dig("rails", "dsl") || {} 
                    associations[rel] = dsl["associations"] if dsl["associations"] 
                    callbacks[rel] = dsl["callbacks"] if dsl["callbacks"] 
                    validations[rel] = dsl["validations"] if dsl["validations"] 
                    scopes[rel] = dsl["scopes"] if dsl["scopes"] 
                    routes[rel] = dsl["routes"] if dsl["routes"] 
                end 
                
                { 
                    "rails_detected" => !!rails_context["rails_detected"], 
                    "signals" => Array(rails_context["signals"]), 
                    "autoload_roots" => Array(rails_context["autoload_roots"]), 
                    "roles" => { 
                        "by_file" => roles_by_file.sort.to_h, 
                        "by_role" => by_role.transform_values { |v| v.uniq.sort 
                    }.sort.to_h }, 
                    "associations" => associations.sort.to_h, 
                    "callbacks" => callbacks.sort.to_h, 
                    "validations" => validations.sort.to_h, 
                    "scopes" => scopes.sort.to_h, 
                    "routes" => routes.sort.to_h 
                } 
            end 
        end 
    end 
end