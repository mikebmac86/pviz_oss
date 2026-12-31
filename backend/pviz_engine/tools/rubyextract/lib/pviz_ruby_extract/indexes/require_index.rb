# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/indexes/require_index.rb
# frozen_string_literal: true

module PVizRubyExtract
  module Indexes
    module RequireIndex
      module_function

      # +repo_root+ is needed to resolve require_relative specs to canonical
      # relative paths so they can be joined against other by_file keys.
      def build(parsed_files, repo_root = nil)
        by_file             = {}
        by_spec             = {}
        by_provider         = {}
        dynamic             = {}
        unresolved_relative = {}

        parsed_files.each do |rel, rec|
          requires = Array(rec["requires"])
          next if requires.empty?

          by_file[rel] = requires

          requires.each do |req|
            if req["dynamic"]
              (dynamic[rel] ||= []) << req
              next
            end

            spec = req["spec"]
            next unless spec

            case req["kind"]
            when "require_relative"
              resolved = resolve_relative(rel, spec, repo_root, parsed_files)
              if resolved
                # by_spec: target_path -> [requiring files]  (existing shape)
                (by_spec[resolved] ||= []) << rel
                # by_provider: spec -> [providing files]
                (by_provider[spec] ||= []) << resolved
              else
                (unresolved_relative[spec] ||= []) << rel
              end

            else
              # "require" and "load" — use spec verbatim as the by_spec key
              # (preserves existing shape: spec_string -> [requiring files]).
              (by_spec[spec] ||= []) << rel

              # by_provider: resolve the spec to the file that *provides* it,
              # so consumers can do spec -> provider rather than getting all
              # the files that issue the require.
              resolved = resolve_bare(spec, parsed_files)
              (by_provider[spec] ||= []) << resolved if resolved
            end
          end
        end

        result = {
          "by_file"     => by_file.sort.to_h,
          "by_spec"     => by_spec.transform_values  { |v| v.uniq.sort }.sort.to_h,
          "by_provider" => by_provider.transform_values { |v| v.uniq.sort }.sort.to_h,
          "dynamic"     => dynamic.sort.to_h,
        }
        result["unresolved_relative"] = unresolved_relative.sort.to_h unless unresolved_relative.empty?
        result
      end

      # ---------------------------------------------------------------------------
      # resolve_relative
      # ---------------------------------------------------------------------------
      # Resolve a require_relative spec from +source_rel+ to a canonical
      # repo-relative path.
      #
      # Strategy:
      #  1. Expand the spec relative to the directory of +source_rel+.
      #  2. Append ".rb" if needed.
      #  3. Check whether the result exists in +parsed_files+ (cheapest).
      #  4. If repo_root is available, confirm the file exists on disk.
      #
      # Returns a canonical rel_path string, or nil if unresolvable.
      def resolve_relative(source_rel, spec, repo_root, parsed_files)
        return nil if spec.to_s.empty?

        source_dir = File.dirname(source_rel.to_s.tr("\\", "/"))
        raw_joined = File.join(source_dir, spec).tr("\\", "/")

        # Normalize away any ".." segments without touching the filesystem.
        parts = []
        raw_joined.split("/").each do |segment|
          if segment == ".."
            parts.pop unless parts.empty?
          elsif segment != "."
            parts << segment
          end
        end
        normalized = parts.join("/")

        candidates = [normalized, "#{normalized}.rb"]

        # Prefer a candidate that is already a known parsed file.
        candidates.each { |c| return c if parsed_files.key?(c) }

        # Fall back to filesystem check when repo_root is available.
        if repo_root
          candidates.each do |candidate|
            abs = File.expand_path(candidate, repo_root)
            return candidate if File.file?(abs)
          end
        end

        nil
      end

      # ---------------------------------------------------------------------------
      # resolve_bare
      # ---------------------------------------------------------------------------
      # Given a bare require spec (e.g. "sinatra/base", "sinatra/version"),
      # find the internal file that *provides* that spec by matching the spec
      # against the tail of known file paths.
      #
      # "sinatra/base"    -> "sinatra-main/lib/sinatra/base.rb"
      # "sinatra/version" -> "sinatra-main/lib/sinatra/version.rb"
      #
      # Returns the first matching rel_path, or nil if none found.
      def resolve_bare(spec, parsed_files)
        return nil if spec.to_s.empty?

        norm = spec.to_s.tr("\\", "/")
        norm = norm[0..-4] if norm.end_with?(".rb")

        # Build the two suffix candidates we'll match against.
        suffix_rb   = "/#{norm}.rb"
        suffix_bare = "/#{norm}"

        parsed_files.each_key do |rel|
          r = rel.to_s.tr("\\", "/")
          return rel if r.end_with?(suffix_rb) || r.end_with?(suffix_bare) || r == "#{norm}.rb" || r == norm
        end

        nil
      end
    end
  end
end