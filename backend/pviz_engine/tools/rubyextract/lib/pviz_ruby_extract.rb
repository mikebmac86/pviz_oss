# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract.rb 
# frozen_string_literal: true 

require_relative "pviz_ruby_extract/version"
require_relative "pviz_ruby_extract/ast_helpers"
require_relative "pviz_ruby_extract/path_utils" 
require_relative "pviz_ruby_extract/json_writer" 
require_relative "pviz_ruby_extract/file_metrics" 
require_relative "pviz_ruby_extract/project_detector" 
require_relative "pviz_ruby_extract/rails_path" 
require_relative "pviz_ruby_extract/zeitwerk_mapper" 
require_relative "pviz_ruby_extract/models" 
require_relative "pviz_ruby_extract/extractor" 
require_relative "pviz_ruby_extract/require_extractor" 
require_relative "pviz_ruby_extract/declaration_extractor" 
require_relative "pviz_ruby_extract/ancestry_extractor"
require_relative "pviz_ruby_extract/method_extractor"
require_relative "pviz_ruby_extract/producer_extractor"
require_relative "pviz_ruby_extract/http_client_extractor"
require_relative "pviz_ruby_extract/call_extractor"
require_relative "pviz_ruby_extract/receiver_bind_extractor"
require_relative "pviz_ruby_extract/core_typing"
require_relative "pviz_ruby_extract/reference_extractor" 
require_relative "pviz_ruby_extract/rails_dsl_extractor" 
require_relative "pviz_ruby_extract/bundler_extractor" 
require_relative "pviz_ruby_extract/indexes/constant_index" 
require_relative "pviz_ruby_extract/indexes/method_index" 
require_relative "pviz_ruby_extract/indexes/call_index" 
require_relative "pviz_ruby_extract/indexes/require_index" 
require_relative "pviz_ruby_extract/indexes/rails_index" 
require_relative "pviz_ruby_extract/analysis_builder" 
require_relative "pviz_ruby_extract/cli" 

module PVizRubyExtract 
end