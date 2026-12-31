# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/core_typing.rb
# frozen_string_literal: true

module PVizRubyExtract
    # Accuracy overhaul (Ruby core typing, 2026-12-11): which Ruby core class a receiver holds, as an identity
    # [root, chain] -- the core class at the root (a literal, `String.new` / `Hash.new` / .., or a local typed below) and the
    # names of the calls made on it since (`x.to_s.strip` with x a String: ["String", ["to_s", "strip"]]). The Python side walks
    # the chain through the core pack's return classes (analyzer/ruby/ruby_core_api.json); nothing here knows the pack.
    #
    # A local is typed when EVERY write of it in the body has the same identity, it is no parameter of the method or of any block
    # in it, and no write is a destructuring / operator / rescue target. Anything else is nil (unknown): never a guess.
    module CoreTyping
        module_function

        LITERALS = {
            "StringNode" => "String", "InterpolatedStringNode" => "String", "XStringNode" => "String",
            "InterpolatedXStringNode" => "String", "SymbolNode" => "Symbol", "InterpolatedSymbolNode" => "Symbol",
            "IntegerNode" => "Integer", "FloatNode" => "Float", "RationalNode" => "Rational", "ImaginaryNode" => "Complex",
            "ArrayNode" => "Array", "HashNode" => "Hash", "RegularExpressionNode" => "Regexp",
            "InterpolatedRegularExpressionNode" => "Regexp", "RangeNode" => "Range", "NilNode" => "NilClass",
            "TrueNode" => "TrueClass", "FalseNode" => "FalseClass"
        }.freeze
        # `X.new(..)` of these core classes is an X (Python drops the identity when the repository declares a constant X)
        CONSTRUCTIBLE = %w[String Array Hash Regexp Range Set].freeze
        SCOPE_NODES = %w[DefNode ClassNode ModuleNode SingletonClassNode].freeze
        SIMPLE_WRITES = %w[LocalVariableWriteNode LocalVariableOrWriteNode].freeze
        OPAQUE_WRITES = %w[LocalVariableOperatorWriteNode LocalVariableAndWriteNode LocalVariableTargetNode].freeze

        def identity(node, env)
            return nil unless node

            type = AstHelpers.node_type(node)
            lit = LITERALS[type]
            return [lit, [], nil] if lit

            case type
            when "ParenthesesNode"
                body = AstHelpers.safe_call(node, :body)
                stmts = body && AstHelpers.node_type?(body, "StatementsNode") ? Array(AstHelpers.safe_call(body, :body)) : [body].compact
                stmts.length == 1 ? identity(stmts.first, env) : nil
            when "LocalVariableReadNode"
                env[AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))]
            when "CallNode"
                return nil if safe_navigation?(node)

                name = AstHelpers.call_name(node)
                recv = AstHelpers.safe_call(node, :receiver)
                return nil if name.nil? || recv.nil?

                if name == "new" && AstHelpers.node_type?(recv, "ConstantReadNode")
                    const = AstHelpers.value_to_s(AstHelpers.safe_call(recv, :name))
                    return CONSTRUCTIBLE.include?(const) ? [const, [], "new"] : nil
                end
                base = identity(recv, env)
                base ? [base[0], base[1] + [name], base[2]] : nil
            end
        end

        def safe_navigation?(node)
            node.respond_to?(:safe_navigation?) && node.safe_navigation?
        end

        # name -> identity for the locals of `body` (see the module comment); `params_node` are the def's parameters
        def local_env(body, params_node)
            return {} unless body

            shadow = {}
            ReceiverBindExtractor.collect_param_names(params_node, shadow)
            ReceiverBindExtractor.collect_param_names(body, shadow) # block parameters anywhere in the body
            writes = Hash.new { |h, k| h[k] = [] }
            collect(body, writes)
            env = {}
            3.times do # locals written from other typed locals (`b = a.strip` after `a = ""`)
                changed = false
                writes.each do |name, values|
                    next if shadow[name] || env.key?(name)

                    ids = values.map { |v| v == :opaque ? nil : identity(v, env) }
                    next if ids.empty? || ids.any?(&:nil?) || ids.uniq.length != 1

                    env[name] = ids.first
                    changed = true
                end
                break unless changed
            end
            env
        end

        def collect(node, writes)
            return unless node

            type = AstHelpers.node_type(node)
            return if SCOPE_NODES.include?(type)

            if SIMPLE_WRITES.include?(type)
                writes[AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))] << AstHelpers.safe_call(node, :value)
            elsif OPAQUE_WRITES.include?(type)
                writes[AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))] << :opaque
            end
            AstHelpers.each_child(node) { |c| collect(c, writes) }
        end

        # the call record field for a receiver, or nil
        def receiver_record(receiver_node, env)
            id = identity(receiver_node, env || {})
            return nil unless id

            rec = { "root" => id[0], "chain" => id[1] }
            rec["via"] = id[2] if id[2]
            rec
        end
    end
end
