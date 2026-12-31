# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/rails_path.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module RailsPath 
        module_function 
        ROLE_PREFIXES = [ 
            ["app/models/concerns/", "concern"], 
            ["app/controllers/concerns/", "concern"], 
            ["app/models/", "model"], 
            ["app/controllers/", "controller"], 
            ["app/jobs/", "job"], 
            ["app/mailers/", "mailer"], 
            ["app/channels/", "channel"], 
            ["app/helpers/", "helper"], 
            ["app/services/", "service"], 
            ["app/policies/", "policy"], 
            ["app/forms/", "form"], 
            ["app/queries/", "query"], 
            ["app/interactors/", "interactor"], 
            ["config/initializers/", "initializer"], 
            ["db/migrate/", "migration"], 
            ["lib/tasks/", "rake_task"] 
        ].freeze 
        
        def role_for(rel) 
            rel = rel.to_s.tr("\\", "/") 
            
            return "route_config" if rel == "config/routes.rb" 
            return "schema" if rel == "db/schema.rb" 
            return "rake_task" if rel.end_with?(".rake") 
            return "rack_config" if rel == "config.ru" 
            return "gemfile" if File.basename(rel) == "Gemfile" 
            return "rakefile" if File.basename(rel) == "Rakefile"
            
            found = ROLE_PREFIXES.find { |prefix, _role| rel.start_with?(prefix) } 
            found ? found[1] : "unknown" 
        end 
    end 
end