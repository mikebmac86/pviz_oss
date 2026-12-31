# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/json_writer.rb 
# frozen_string_literal: true 

require "json" 
require "fileutils" 

module PVizRubyExtract
    # PVIZ-RELAUNCH-013 (engine patch 0007): every string the extractor emits is
    # valid UTF-8. Source text is not always: a file may declare another encoding
    # (`# encoding: iso-8859-1`), contain bytes that are invalid in its encoding,
    # or spell a string literal with escapes that make an invalid UTF-8 value
    # (`require "x\xff"`). Such strings used to reach the indexes (ArgumentError)
    # or the JSON writer (JSON::GeneratorError) and abort the whole extraction.
    #
    # A string in a valid non-UTF-8 encoding is transcoded (its meaning is kept).
    # Bytes that are invalid in the string's encoding are written as the literal
    # text `\xNN` (deterministic, visible, never a silent replacement character),
    # and every such string is counted so the file and the run disclose it.
    module TextSafety
        module_function

        # Returns [value, escaped_count]: a deep copy in which every String is valid UTF-8.
        def utf8_deep(value)
            count = 0
            out = walk(value) { count += 1 }
            [out, count]
        end

        def walk(value, &on_escape)
            case value
            when String
                utf8(value, &on_escape)
            when Array
                value.map { |v| walk(v, &on_escape) }
            when Hash
                value.each_with_object({}) { |(k, v), h| h[walk(k, &on_escape)] = walk(v, &on_escape) }
            else
                value
            end
        end

        def utf8(str)
            return str if str.encoding == Encoding::UTF_8 && str.valid_encoding?

            if str.valid_encoding? && str.encoding != Encoding::BINARY
                begin
                    return str.encode(Encoding::UTF_8)
                rescue EncodingError
                    # not representable: fall through to byte escapes
                end
            end
            src = str.dup.force_encoding(Encoding::UTF_8)
            return src if src.valid_encoding? && str.encoding == Encoding::BINARY

            yield if block_given?
            src.scrub { |bytes| bytes.unpack("C*").map { |b| format("\\x%02X", b) }.join }
        end
    end

    # Engine patch 0016 (ENGINE-EFFICIENCY-01): writes exactly the text of
    # JSON.pretty_generate(TextSafety.utf8_deep(obj).first) to an IO, without the deep copy of the
    # whole result or the whole document as one string. Hashes and arrays down to STREAM_LEVELS are
    # written entry by entry; every deeper value is made valid UTF-8 and generated on its own by a
    # pretty-generation state that starts at the value's depth (the generator's own indentation).
    # A hash whose keys would collide once made valid UTF-8 is generated whole, as before.
    # Engine patch 0040 (ENGINE-CORE-03 R2): compact: true writes exactly the text of
    # JSON.generate(TextSafety.utf8_deep(obj).first) instead (no indentation or newlines), streamed the same way.
    module StreamWriter
        module_function

        INDENT = "  "
        STREAM_LEVELS = 4

        def write(io, value, depth = 0, levels = STREAM_LEVELS, compact = false)
            nl = compact ? "" : "\n"
            ind = compact ? "" : INDENT
            if levels.positive? && value.is_a?(Hash) && !value.empty?
                keys = value.keys.map { |k| TextSafety.walk(k) {} }
                return leaf(io, value, depth, compact) if keys.uniq.length != keys.length

                io.write("{#{nl}")
                value.each_value.with_index do |v, i|
                    io.write(",#{nl}") if i.positive?
                    io.write(ind * (depth + 1))
                    io.write(JSON.generate(keys[i].to_s))
                    io.write(compact ? ":" : ": ")
                    write(io, v, depth + 1, levels - 1, compact)
                end
                io.write("#{nl}#{ind * depth}}")
            elsif levels.positive? && value.is_a?(Array) && !value.empty?
                io.write("[#{nl}")
                value.each_with_index do |v, i|
                    io.write(",#{nl}") if i.positive?
                    io.write(ind * (depth + 1))
                    write(io, v, depth + 1, levels - 1, compact)
                end
                io.write("#{nl}#{ind * depth}]")
            else
                leaf(io, value, depth, compact)
            end
        end

        def leaf(io, value, depth, compact = false)
            return io.write(JSON.generate(TextSafety.utf8_deep(value).first)) if compact

            states = (@states ||= {})
            state = states[depth] ||= JSON::State.new(
                indent: INDENT, space: " ", object_nl: "\n", array_nl: "\n", depth: depth
            )
            io.write(state.generate(TextSafety.utf8_deep(value).first))
        end
    end
end

module PVizRubyExtract 
    module JsonWriter 
        module_function 
        
        def write_json(path, obj, compact: false) 
            path = File.expand_path(path) 
            FileUtils.mkdir_p(File.dirname(path)) 
            
            tmp = "#{path}.tmp.#{$$}" 
            # Engine patch 0016: streamed, same bytes as File.write(tmp, JSON.pretty_generate(TextSafety.utf8_deep(obj).first))
            # Engine patch 0040: compact: true -> same bytes as JSON.generate(TextSafety.utf8_deep(obj).first)
            File.open(tmp, "w") { |io| StreamWriter.write(io, obj, 0, StreamWriter::STREAM_LEVELS, compact) } 
            File.rename(tmp, path) 
        ensure 
            File.delete(tmp) if defined?(tmp) && tmp && File.exist?(tmp) 
        end 
    end 
end