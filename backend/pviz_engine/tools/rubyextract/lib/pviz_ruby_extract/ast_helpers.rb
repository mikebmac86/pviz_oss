# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/ast_helpers.rb
# frozen_string_literal: true

module PVizRubyExtract
    module AstHelpers
        module_function

        def prism_available?
            require "prism"
            true
        rescue LoadError
            false
        end

        def parse_file(path)
            require "prism"

            result = Prism.parse_file(path)
            errors = result.respond_to?(:errors) ? result.errors.map(&:message) : []
            warnings = result.respond_to?(:warnings) ? result.warnings.map(&:message) : []

            {
                "available" => true,
                "ok" => errors.empty?,
                "errors" => errors,
                "warnings" => warnings,
                "result" => result,
                "root" => result.respond_to?(:value) ? result.value : nil
            }
        rescue LoadError
            {
                "available" => false,
                "ok" => false,
                "errors" => ["prism_unavailable"],
                "warnings" => [],
                "result" => nil,
                "root" => nil
            }
        rescue StandardError => e
            {
                "available" => true,
                "ok" => false,
                "errors" => ["#{e.class}:#{e.message}"],
                "warnings" => [],
                "result" => nil,
                "root" => nil
            }
        end

        # Iterative walk to avoid stack overflow on deeply nested ASTs.
        def walk(node, &block)
            return unless node

            stack = [node]
            until stack.empty?
                current = stack.pop
                yield current

                children = if current.respond_to?(:child_nodes)
                               current.child_nodes
                           else
                               []
                           end
                # Push in reverse so left-to-right DFS order is preserved.
                children.compact.reverse_each { |child| stack.push(child) }
            end
        end

        def each_child(node)
            return enum_for(:each_child, node) unless block_given?
            return unless node && node.respond_to?(:child_nodes)

            node.child_nodes.compact.each { |child| yield child }
        end

        def node_type(node)
            node.class.name.split("::").last
        rescue StandardError
            node.class.to_s
        end

        def node_type?(node, suffix)
            node_type(node) == suffix.to_s
        end

        def loc(node)
            l = node.respond_to?(:location) ? node.location : nil
            return {} unless l

            start_line = safe_call(l, :start_line)
            start_col  = safe_call(l, :start_column)
            end_line   = safe_call(l, :end_line)
            end_col    = safe_call(l, :end_column)

            {
                "line"     => start_line,
                "col"      => start_col,
                "end_line" => end_line,
                "end_col"  => end_col
            }.compact
        end

        def start_line(node)
            loc(node)["line"]
        end

        def source(node)
            node.respond_to?(:slice) ? node.slice : nil
        rescue StandardError
            nil
        end

        def safe_call(obj, method_name)
            obj.respond_to?(method_name) ? obj.public_send(method_name) : nil
        rescue StandardError
            nil
        end

        def compact_hash(h)
            h.reject { |_k, v| v.nil? || (v.respond_to?(:empty?) && v.empty?) }
        end

        def constant_name(node)
            return nil unless node

            case node_type(node)
            when "ConstantReadNode", "ConstantWriteNode", "ConstantTargetNode"
                value_to_s(safe_call(node, :name))
            when "ConstantPathNode", "ConstantPathWriteNode", "ConstantPathTargetNode"
                parent = safe_call(node, :parent)
                name   = value_to_s(safe_call(node, :name))
                prefix = constant_name(parent)
                [prefix, name].compact.reject(&:empty?).join("::")
            when "SelfNode"
                "self"
            else
                if node.respond_to?(:constant_path)
                    constant_name(node.constant_path)
                elsif node.respond_to?(:name)
                    value_to_s(node.name)
                else
                    nil
                end
            end
        end

        def receiver_name(node)
            return nil unless node

            case node_type(node)
            when "SelfNode"
                "self"
            when "ConstantReadNode", "ConstantPathNode"
                constant_name(node)
            when "InstanceVariableReadNode"
                value_to_s(safe_call(node, :name))
            when "LocalVariableReadNode"
                value_to_s(safe_call(node, :name))
            when "CallNode"
                call_name = value_to_s(safe_call(node, :name))
                recv      = receiver_name(safe_call(node, :receiver))
                recv ? "#{recv}.#{call_name}" : call_name
            else
                constant_name(node) || value_to_s(safe_call(node, :name))
            end
        end

        def receiver_kind(node)
            return nil unless node

            case node_type(node)
            when "SelfNode"               then "self"
            when "ConstantReadNode",
                 "ConstantPathNode"       then "constant"
            when "InstanceVariableReadNode" then "ivar"
            when "LocalVariableReadNode"  then "local"
            when "CallNode"               then "call_result"
            else                               "unknown"
            end
        end

        def value_to_s(value)
            return nil if value.nil?

            s = value.to_s
            s.empty? ? nil : s
        end

        def string_literal(node)
            return nil unless node

            case node_type(node)
            when "StringNode"
                value_to_s(safe_call(node, :unescaped)) ||
                    value_to_s(safe_call(node, :content)) ||
                    strip_quotes(source(node))
            when "SymbolNode"
                value_to_s(safe_call(node, :unescaped)) ||
                    value_to_s(safe_call(node, :value)) ||
                    strip_symbol(source(node))
            else
                nil
            end
        end

        def dynamic_string?(node)
            return false unless node
            %w[
                InterpolatedStringNode
                InterpolatedSymbolNode
                EmbeddedStatementsNode
                EmbeddedVariableNode
            ].include?(node_type(node))
        end

        def arguments_nodes(call_node)
            args = safe_call(call_node, :arguments)
            return [] unless args

            if args.respond_to?(:arguments)
                Array(args.arguments)
            elsif args.respond_to?(:child_nodes)
                args.child_nodes.compact
            else
                []
            end
        end

        def first_argument(call_node)
            arguments_nodes(call_node).first
        end

        def call_name(node)
            value_to_s(safe_call(node, :name))
        end

        def owner_for(fq_name)
            parts = fq_name.to_s.split("::")
            return nil if parts.length <= 1
            parts[0...-1].join("::")
        end

        def strip_quotes(src)
            return nil unless src
            s = src.to_s.strip
            if (s.start_with?('"') && s.end_with?('"')) || (s.start_with?("'") && s.end_with?("'"))
                s[1...-1]
            else
                s
            end
        end

        def strip_symbol(src)
            return nil unless src
            s = src.to_s.strip
            s = s[1..] if s.start_with?(":")
            strip_quotes(s)
        end

        # Strip a Ruby line comment from a source line.
        # Handles the common case of `# comment` appearing outside a string literal.
        # This is intentionally simple: it does not parse string state fully, but
        # it is sufficient for Gemfile / gemspec comment stripping where interpolated
        # strings containing `#` are vanishingly rare.
        def strip_comment(line)
            result = +""
            in_single = false
            in_double = false
            i = 0
            chars = line.chars
            while i < chars.length
                c = chars[i]
                if c == "'" && !in_double
                    in_single = !in_single
                    result << c
                elsif c == '"' && !in_single
                    in_double = !in_double
                    result << c
                elsif c == "\\" && (in_single || in_double) && i + 1 < chars.length
                    # consume escape sequence whole so \" doesn't close the string
                    result << c << chars[i + 1]
                    i += 1
                elsif c == "#" && !in_single && !in_double
                    break
                else
                    result << c
                end
                i += 1
            end
            result
        end
    end
end