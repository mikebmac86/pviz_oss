# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/path_utils.rb
# frozen_string_literal: true

module PVizRubyExtract
    module PathUtils
        module_function

        RUBY_EXTENSIONLESS = %w[Gemfile Rakefile Capfile Guardfile Vagrantfile config.ru].freeze
        RUBY_EXTENSIONS    = %w[.rb .rake .gemspec .ru].freeze

        def posix(path)
            path.to_s.tr("\\", "/")
        end

        def clean_rel(path)
            posix(path).strip.sub(%r{\A\./}, "")
        end

        def safe_rel?(path)
            s = clean_rel(path)
            return false if s.empty?
            return false if s.start_with?("/")
            return false if s == ".." || s.start_with?("../") || s.include?("/../")

            true
        end

        def abs_for(repo_root, rel)
            File.expand_path(clean_rel(rel), repo_root)
        end

        def inside_root?(repo_root, abs_path)
            root = File.expand_path(repo_root)
            path = File.expand_path(abs_path)
            path == root || path.start_with?(root + File::SEPARATOR)
        end

        # Returns true when +rel+ is a Ruby source file by extension or by
        # well-known extensionless filename (Gemfile, Rakefile, etc.).
        def ruby_file?(rel)
            base = File.basename(clean_rel(rel))
            return true if RUBY_EXTENSIONLESS.include?(base)

            ext = File.extname(base)
            RUBY_EXTENSIONS.include?(ext)
        end

        def requested_files(repo_root, request)
            files = request.fetch("files", [])
            return [] unless files.is_a?(Array)

            files.filter_map do |rel|
                # PVIZ-RELAUNCH-013 (patch 0007): a file name that is not valid UTF-8
                # cannot be opened under the name the request carries; it is listed
                # by invalid_path_requests and reported, never an exception here.
                next unless rel.is_a?(String) && rel.valid_encoding?

                rel = clean_rel(rel)
                next unless safe_rel?(rel)
                next unless ruby_file?(rel)

                abs = abs_for(repo_root, rel)
                next unless inside_root?(repo_root, abs)
                next unless File.file?(abs)

                rel
            end.uniq.sort
        end

        # Requested names that are not valid UTF-8 (skipped by requested_files).
        def invalid_path_requests(request)
            files = request.fetch("files", [])
            return [] unless files.is_a?(Array)

            files.select { |rel| rel.is_a?(String) && !rel.valid_encoding? }
        end
    end
end