# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/receiver_bind_extractor.rb
# frozen_string_literal: true

# PVIZ-071 (PASS-21): bounded local receiver-binding evidence.
#
# For every `local.method(...)` call site whose receiver, at that point in
# the enclosing method body, is unambiguously bound (direct assignment,
# simple alias, or agreeing if/else branches -- never an ivar/parameter/
# container) to the result of exactly one top-level call expression, emits
# one entry:
#
#   { "line" => .., "receiver_name" => "s", "method" => "save",
#     "producer_receiver" => nil_or_"Constant", "producer_method" => "make" }
#
# `producer_receiver`/`producer_method` describe how the PRODUCER call
# itself was invoked -- the SAME `receiver`/`method` shape CallExtractor
# already captures (bare call: receiver nil; constant-qualified call:
# receiver is the constant's name) -- so Python can resolve it through the
# identical bare-call/constant-receiver cascade `ruby_call_index.py`
# already builds, never a second identity scheme. Whether that resolved
# method is actually a PROVEN producer (checked against the canonical
# `producer` evidence ProducerExtractor emits) is decided entirely in
# Python.
#
# Mirrors goextract's walkGoBinds / javaparser_cli's walkJavaBinds /
# KotlinExtractor.kt's collectReceiverBinds / rustparser_cli's
# rust_collect_receiver_binds: sequential statements update `env` in
# place; `if`/`else` branches are evaluated on independent clones and
# merged back with agree-or-drop; anything else (loops, case/when,
# begin/rescue, blocks) is scanned for receiver-call evidence against a
# throwaway snapshot without propagating new bindings back to the outer
# scope; block/lambda bodies are never descended into for binding purposes
# (no closure capture).
module PVizRubyExtract
    module ReceiverBindExtractor
        module_function

        def extract_from_method_body(body_node)
            out = []
            return out unless body_node

            walk(ProducerExtractor.body_statements(body_node), {}, out)
            out
        end

        # `(producer_receiver, producer_method)` identity of a single
        # expression, if (and only if) it is a direct bare call
        # (`make_store`) or a constant-qualified call (`Store.build`) --
        # never a `self.*`, ivar, local-receiver, or dynamic
        # (send/public_send/method_missing/const_get) call, matching
        # CallExtractor's own resolvable-receiver set for producers.
        def producer_call_identity(node)
            return nil unless node && AstHelpers.node_type?(node, "CallNode")

            name = AstHelpers.call_name(node)
            return nil if name.nil? || CallExtractor::DYNAMIC_CALLS.include?(name)

            receiver = AstHelpers.safe_call(node, :receiver)
            return [nil, name] unless receiver

            kind = AstHelpers.receiver_kind(receiver)
            return nil unless kind == "constant"

            constant = AstHelpers.constant_name(receiver)
            return nil unless constant

            [constant, name]
        end

        # Emits a bind entry if `node` is itself a direct top-level
        # `local.method(...)` call whose receiver is currently bound in
        # `env` -- bounded exactly like the Go/Java/Kotlin/Rust
        # equivalents: only the call's OWN receiver is checked, never a
        # recursive descent into nested argument sub-expressions.
        def emit_if_matches(node, env, out)
            return unless node && AstHelpers.node_type?(node, "CallNode")

            receiver = AstHelpers.safe_call(node, :receiver)
            return unless receiver && AstHelpers.node_type?(receiver, "LocalVariableReadNode")

            recv_name = AstHelpers.value_to_s(AstHelpers.safe_call(receiver, :name))
            return unless recv_name

            binding = env[recv_name]
            return unless binding

            name = AstHelpers.call_name(node)
            return unless name

            producer_receiver, producer_method = binding
            out << {
                "line" => AstHelpers.start_line(node),
                "receiver_name" => recv_name,
                "method" => name,
                "producer_receiver" => producer_receiver,
                "producer_method" => producer_method
            }.compact
        end

        def update_env(env, name, rhs)
            return if name.nil? || name.empty?

            identity = producer_call_identity(rhs)
            if identity
                env[name] = identity
                return
            end

            if rhs && AstHelpers.node_type?(rhs, "LocalVariableReadNode")
                alias_name = AstHelpers.value_to_s(AstHelpers.safe_call(rhs, :name))
                existing = alias_name ? env[alias_name] : nil
                if existing
                    env[name] = existing
                    return
                end
            end

            env.delete(name)
        end

        def walk(stmts, env, out)
            Array(stmts).each do |stmt|
                case AstHelpers.node_type(stmt)
                when "LocalVariableWriteNode"
                    name = AstHelpers.value_to_s(AstHelpers.safe_call(stmt, :name))
                    value = AstHelpers.safe_call(stmt, :value)
                    emit_if_matches(value, env, out)
                    update_env(env, name, value)
                when "CallNode"
                    emit_if_matches(stmt, env, out)
                when "ReturnNode"
                    args = AstHelpers.arguments_nodes(stmt)
                    emit_if_matches(args.first, env, out) if args.length == 1
                when "IfNode"
                    then_env = env.dup
                    walk(ProducerExtractor.body_statements(AstHelpers.safe_call(stmt, :statements)), then_env, out)

                    else_node = AstHelpers.safe_call(stmt, :subsequent)
                    else_env = env.dup
                    if else_node && AstHelpers.node_type?(else_node, "ElseNode")
                        walk(ProducerExtractor.body_statements(AstHelpers.safe_call(else_node, :statements)), else_env, out)
                    elsif else_node && AstHelpers.node_type?(else_node, "IfNode")
                        walk([else_node], else_env, out)
                    end

                    env.clear
                    (then_env.keys | else_env.keys).each do |k|
                        tv = then_env[k]
                        ev = else_env[k]
                        env[k] = tv if tv && ev && tv == ev
                    end
                when "StatementsNode"
                    walk(ProducerExtractor.body_statements(stmt), env, out)
                else
                    # Loops, case/when, begin/rescue, etc.: throwaway scan
                    # only, snapshot env, no bindings propagate out. Never
                    # descends into a block/lambda/nested-def's own
                    # independent scope -- no closure capture.
                    snapshot = env.dup
                    scan_for_receiver_calls(stmt, snapshot, out)
                end
            end
        end

        # Accuracy overhaul (Ruby local typing): the same bind entries for the receivers the sequential walk above never reaches --
        # a call in a condition, an argument, an interpolation or a block, and an instance variable. Flow-insensitive and bounded:
        # a name (local or `@ivar`) is typed in a method body when EVERY write of it in that body (outside nested defs and classes)
        # is a direct producer call of the same identity (`Const.m` or a bare call), none sits inside a block, and the name is
        # neither a parameter of the method nor of any block in it. A call `name.m` at or after its first write is then bound to
        # that producer exactly as the sequential walk binds a local. Entries the sequential walk already made are not repeated.
        def flow_typed(body_node, params_node)
            shadow = {}
            collect_param_names(params_node, shadow)
            writes = {}
            collect_writes(body_node, writes, shadow, false)
            typed = {}
            writes.each do |name, sites|
                next if shadow[name]
                next if sites.any? { |w| w[:identities].nil? || w[:identities].empty? || w[:in_block] }

                # one identity, or several the resolver may find to be one class (`Comment.where(..).first` and `Comment.find(..)`)
                ids = sites.flat_map { |w| w[:identities] }.uniq
                typed[name] = [ids, sites.map { |w| w[:line] }.compact.min]
            end
            typed
        end

        def extract_flow(body_node, params_node, existing)
            out = []
            return out unless body_node

            typed = flow_typed(body_node, params_node)
            return out if typed.empty?

            seen = {}
            Array(existing).each { |b| seen[[b["line"], b["receiver_name"], b["method"]]] = true }
            collect_typed_calls(body_node, typed, seen, out)
            collect_element_calls(body_node, seen, out)
            out
        end

        # Accuracy overhaul (Ruby local typing): what a method returns, when every value it can return is one producer identity -- the last
        # statement and every `return x` (nil allowed): a producer call (`Story.where(..).first`), or a name this method types
        # (`comment = Comment.where(..).first; ..; comment`). {"receiver", "method", "chain"?}, or nil when any return is anything else.
        def return_identity(body_node, params_node)
            return nil unless body_node

            typed = flow_typed(body_node, params_node)
            exprs = []
            stmts = ProducerExtractor.body_statements(body_node)
            exprs << stmts.last if stmts && !stmts.empty?
            collect_returns(body_node, exprs)
            ids = []
            exprs.each do |e|
                next if e.nil?
                return nil if e == :unknown

                kind = AstHelpers.node_type(e)
                next if kind == "NilNode"

                idents = if %w[LocalVariableReadNode InstanceVariableReadNode].include?(kind)
                             (typed[AstHelpers.value_to_s(AstHelpers.safe_call(e, :name))] || [])[0]
                         else
                             value_identities(e)
                         end
                return nil if idents.nil?
                next if idents.empty?

                idents.each { |ident| return nil unless ident && ident[0]; ids << ident }
            end
            ids.uniq!
            return nil if ids.empty?

            h = identity_hash(ids[0])
            alts = ids[1..-1].map { |a| identity_hash(a) }
            h["alts"] = alts unless alts.empty?
            h
        end

        def identity_hash(ident)
            h = { "method" => ident[1] }
            h["receiver"] = ident[0] if ident[0]
            h["chain"] = ident[2] if ident[2] && !ident[2].empty?
            h
        end

        def collect_returns(node, exprs)
            return unless node

            type = AstHelpers.node_type(node)
            return if SCOPE_NODES.include?(type)

            if type == "ReturnNode"
                args = AstHelpers.arguments_nodes(node)
                if args.length == 1
                    exprs << args.first
                elsif args.length > 1
                    exprs << :unknown # a multi-value return is no producer
                end # a bare `return` returns nil
            end
            AstHelpers.each_child(node) { |child| collect_returns(child, exprs) }
        end

        ITERATORS = %w[each find_each each_with_index map flat_map select filter reject detect find_all filter_map group_by sort_by
                       partition index_by each_entry].freeze

        # `Const.where(..).order(..).first`: [Const, "first", ["where", "order"]] -- the constant at the root of a chain of plain calls
        # (no block, no safe navigation), the last call's name, and the calls between. Anything else is nil.
        def relation_identity(node)
            return nil unless node && AstHelpers.node_type?(node, "CallNode")

            root = relation_root(node)
            return nil unless root

            const, methods = root
            return nil if methods.length < 2

            [const, methods.last, methods[0...-1]]
        end

        # Every producer identity a written value can take: a producer call, both branches of an if / unless / ternary, both sides of `||` / `&&`,
        # a parenthesised value; nil / missing branches add none. nil (unknown) when any part is anything else.
        # `env` (optional): the names the enclosing method types (flow_typed), so `@user = user` takes the identities of the local `user`
        def value_identities(node, env = nil)
            return nil unless node

            case AstHelpers.node_type(node)
            when "NilNode"
                []
            when "LocalVariableReadNode"
                entry = env && env[AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))]
                entry ? entry[0] : nil
            when "CallNode"
                ident = producer_call_identity(node) || relation_identity(node)
                ident ? [ident] : nil
            when "ParenthesesNode"
                last_value_identities(AstHelpers.safe_call(node, :body), env)
            when "OrNode", "AndNode"
                l = value_identities(AstHelpers.safe_call(node, :left), env)
                r = value_identities(AstHelpers.safe_call(node, :right), env)
                l && r ? l + r : nil
            when "IfNode", "UnlessNode"
                then_v = last_value_identities(AstHelpers.safe_call(node, :statements), env)
                else_node = AstHelpers.safe_call(node, :subsequent) || AstHelpers.safe_call(node, :else_clause)
                else_v = if else_node.nil?
                             []
                         elsif AstHelpers.node_type?(else_node, "ElseNode")
                             last_value_identities(AstHelpers.safe_call(else_node, :statements), env)
                         else
                             value_identities(else_node, env)
                         end
                then_v && else_v ? then_v + else_v : nil
            end
        end

        def last_value_identities(stmts_node, env = nil)
            return [] unless stmts_node

            stmts = ProducerExtractor.body_statements(stmts_node)
            return [] if stmts.nil? || stmts.empty?

            value_identities(stmts.last, env)
        end

        # [constant name, [call names from the constant outwards]] of a call chain, or nil
        def relation_root(node)
            methods = []
            cur = node
            while cur && AstHelpers.node_type?(cur, "CallNode")
                return nil if AstHelpers.safe_call(cur, :block)

                name = AstHelpers.call_name(cur)
                return nil if name.nil? || CallExtractor::DYNAMIC_CALLS.include?(name)

                methods.unshift(name)
                receiver = AstHelpers.safe_call(cur, :receiver)
                return nil unless receiver

                if AstHelpers.receiver_kind(receiver) == "constant"
                    const = AstHelpers.constant_name(receiver)
                    return const ? [const, methods] : nil
                end
                cur = receiver
            end
            nil
        end

        # `Const.where(..).each { |s| s.m }` / `Const.find_each { |s| .. }`: the block's first parameter is one record of Const
        def collect_element_calls(node, seen, out)
            return unless node

            type = AstHelpers.node_type(node)
            return if SCOPE_NODES.include?(type)

            if type == "CallNode"
                block = AstHelpers.safe_call(node, :block)
                name = AstHelpers.call_name(node)
                if block && AstHelpers.node_type?(block, "BlockNode") && name && ITERATORS.include?(name)
                    root = relation_root_of_iterated(node)
                    param = first_block_param(block)
                    if root && param && !rewrites_name?(AstHelpers.safe_call(block, :body), param)
                        const, chain = root
                        emit_element_calls(AstHelpers.safe_call(block, :body), param, const, chain + [name], seen, out)
                    end
                end
            end
            AstHelpers.each_child(node) { |child| collect_element_calls(child, seen, out) }
        end

        # the root of the chain the iterator is called ON (receiver of the iterator call), with the plain calls between
        def relation_root_of_iterated(call)
            receiver = AstHelpers.safe_call(call, :receiver)
            return nil unless receiver

            if AstHelpers.receiver_kind(receiver) == "constant"
                const = AstHelpers.constant_name(receiver)
                return const ? [const, []] : nil
            end
            return nil unless AstHelpers.node_type?(receiver, "CallNode")

            relation_root(receiver)
        end

        # does a node below rewrite the local `name` (an assignment, an operator write, a destructuring target)?
        def rewrites_name?(node, name)
            return false unless node

            type = AstHelpers.node_type(node)
            return false if SCOPE_NODES.include?(type)

            if type.end_with?("WriteNode") || type.end_with?("TargetNode")
                return true if AstHelpers.value_to_s(AstHelpers.safe_call(node, :name)) == name
            end
            AstHelpers.each_child(node) { |child| return true if rewrites_name?(child, name) }
            false
        end

        def first_block_param(block)
            params = AstHelpers.safe_call(block, :parameters)
            return nil unless params

            found = nil
            walk_params = lambda do |n|
                next if found || n.nil?
                if AstHelpers.node_type?(n, "RequiredParameterNode")
                    found = AstHelpers.value_to_s(AstHelpers.safe_call(n, :name))
                else
                    AstHelpers.each_child(n) { |c| walk_params.call(c) }
                end
            end
            walk_params.call(params)
            found
        end

        def emit_element_calls(node, param, const, chain, seen, out)
            return unless node

            type = AstHelpers.node_type(node)
            return if SCOPE_NODES.include?(type)

            if %w[BlockNode LambdaNode].include?(type)
                shadow = {}
                collect_param_names(AstHelpers.safe_call(node, :parameters), shadow)
                return if shadow[param]
            end
            # a rewrite of the name inside the block ends the typing
            if type.end_with?("WriteNode") || type.end_with?("TargetNode")
                return if AstHelpers.value_to_s(AstHelpers.safe_call(node, :name)) == param
            end
            if type == "CallNode"
                receiver = AstHelpers.safe_call(node, :receiver)
                if receiver && AstHelpers.node_type?(receiver, "LocalVariableReadNode") &&
                   AstHelpers.value_to_s(AstHelpers.safe_call(receiver, :name)) == param
                    name = AstHelpers.call_name(node)
                    line = AstHelpers.start_line(node)
                    if name && line && !seen[[line, param, name]]
                        seen[[line, param, name]] = true
                        out << { "line" => line, "receiver_name" => param, "method" => name, "producer_receiver" => const,
                                 "producer_method" => "__element__", "producer_chain" => chain }
                    end
                end
            end
            AstHelpers.each_child(node) { |child| emit_element_calls(child, param, const, chain, seen, out) }
        end

        WRITE_NODES = %w[LocalVariableWriteNode InstanceVariableWriteNode LocalVariableOrWriteNode InstanceVariableOrWriteNode].freeze
        SCOPE_NODES = %w[DefNode SingletonMethodNode ClassNode ModuleNode SingletonClassNode].freeze

        def collect_param_names(node, shadow)
            return unless node

            type = AstHelpers.node_type(node)
            if type.end_with?("ParameterNode") || type == "BlockLocalVariableNode" || type.end_with?("TargetNode")
                nm = AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))
                shadow[nm] = true if nm && !nm.empty?
            end
            AstHelpers.each_child(node) { |child| collect_param_names(child, shadow) }
        end

        def collect_writes(node, writes, shadow, in_block)
            return unless node

            type = AstHelpers.node_type(node)
            return if SCOPE_NODES.include?(type)

            if WRITE_NODES.include?(type)
                name = AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))
                value = AstHelpers.safe_call(node, :value)
                (writes[name] ||= []) << { line: AstHelpers.start_line(node), identities: value_identities(value), in_block: in_block }
            elsif type.end_with?("OperatorWriteNode") || type.end_with?("AndWriteNode") || type.end_with?("TargetNode")
                name = AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))
                (writes[name] ||= []) << { line: AstHelpers.start_line(node), identities: nil, in_block: in_block } if name && !name.empty?
            elsif type == "BlockNode" || type == "LambdaNode"
                collect_param_names(AstHelpers.safe_call(node, :parameters), shadow)
                in_block = true
            end
            AstHelpers.each_child(node) { |child| collect_writes(child, writes, shadow, in_block) }
        end

        def collect_typed_calls(node, typed, seen, out)
            return unless node

            type = AstHelpers.node_type(node)
            return if SCOPE_NODES.include?(type)

            if type == "CallNode"
                receiver = AstHelpers.safe_call(node, :receiver)
                rtype = receiver ? AstHelpers.node_type(receiver) : nil
                if rtype == "LocalVariableReadNode" || rtype == "InstanceVariableReadNode"
                    recv_name = AstHelpers.value_to_s(AstHelpers.safe_call(receiver, :name))
                    name = AstHelpers.call_name(node)
                    binding = typed[recv_name]
                    line = AstHelpers.start_line(node)
                    if binding && name && line && line >= binding[1].to_i && !seen[[line, recv_name, name]]
                        seen[[line, recv_name, name]] = true
                        producer_receiver, producer_method, chain = binding[0][0]
                        entry = {
                            "line" => line, "receiver_name" => recv_name, "method" => name,
                            "producer_receiver" => producer_receiver, "producer_method" => producer_method
                        }.compact
                        entry["producer_chain"] = chain if chain && !chain.empty?
                        alts = binding[0][1..-1].map { |a| identity_hash(a) }
                        entry["producer_alts"] = alts unless alts.empty?
                        out << entry
                    end
                end
            end
            AstHelpers.each_child(node) { |child| collect_typed_calls(child, typed, seen, out) }
        end

        def scan_for_receiver_calls(node, env, out)
            return unless node

            type = AstHelpers.node_type(node)
            return if %w[BlockNode LambdaNode DefNode SingletonMethodNode ClassNode ModuleNode].include?(type)

            emit_if_matches(node, env, out) if type == "CallNode"

            AstHelpers.each_child(node) { |child| scan_for_receiver_calls(child, env, out) }
        end
    end
end
