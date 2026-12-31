# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/producer_extractor.rb
# frozen_string_literal: true

# PVIZ-067 (PASS-19) / PVIZ-070 (PASS-65): structurally-proven
# factory/producer evidence.
#
# A producer is a method whose body provably constructs and returns exactly
# one concrete type on every reachable path. Only a literal
# `Constant.new(...)` call expression counts as a construction; the method's
# own name is never used as evidence.
#
# PASS-65 replaces the PASS-19 1-/2-statement shapes with a general but
# still syntactic return-flow collector (no CFG/SSA):
#
# * every explicit `return expr` in the method body is a value site. A
#   `return` inside a block or lambda makes the method unknown (proc
#   `return` exits the method from a deferred, possibly-not-run context);
#   nested `def`/`class`/`module` bodies are separate scopes and skipped;
# * the implicit value of the body's final expression is a value site,
#   followed through `if`/`elsif`/`else`, `unless`/`else`, ternaries,
#   `case`/`when`/`else`, `case`/`in`/`else`, parentheses, `begin`/`rescue`/
#   `else` and `expr rescue expr`. A branch without `else`, an empty branch,
#   or a final expression of any other shape makes the method unknown; a
#   tail `return ...`/`raise ...` diverges and contributes no value;
# * a local `x` is followed to its initializer only when the method has
#   exactly ONE plain `x = <init>` write, outside any block, and `x` is
#   never written any other way (`x += ...`, `x ||= ...`, multiple
#   assignment, `rescue => x`, `for x in`) and never bound as a method or
#   block parameter. Writes inside blocks count (blocks can rebind outer
#   locals). The write must itself be a statement of a statement list that
#   also contains the read, after the write -- so it has executed before
#   the read (`s = X.new if c` / a write in an earlier branch leaves `s`
#   possibly nil). This is flow-insensitive on purpose: any doubt means
#   unknown.
#
# `binding`/`eval`-family/`local_variable_set` calls anywhere in the body (outside
# nested defs) makes the method unknown. All value sites must agree on one
# constant (agree-or-drop).
#
# PVIZ-222 (PASS-83) relaxations, each still exact:
#
# * a `return expr` inside an ordinary block (a proc: `each do ... end`,
#   `proc { }`) exits the METHOD with that value when it runs, so it is one
#   more value site instead of aborting; a `return` inside a lambda
#   (`->`/`lambda { }`) or a `define_method`/`define_singleton_method`
#   block belongs to that callable and is ignored;
# * a local with SEVERAL plain `x = <init>` writes is followed when at least
#   one of them dominates the read (the rule above) -- every write, in any
#   block, is then a value site of the read (all must agree). Any other
#   write form or binding still makes it unknown.
#
# PVIZ-222 (PASS-93) relaxations:
#
# * a receiver-less `loop do ... end` (literal block, no arguments) in value
#   position has the values of the `break v`s of its own block (not of a
#   nested block, lambda or while/until/for loop); without any `break` it
#   diverges. A bare `break` (nil), `redo`/`retry`, or a syntactic
#   StopIteration source in the block (a `StopIteration` constant, a
#   receiver `.next`/`.peek`/`.next_values`/`.peek_values` call -- Kernel#loop
#   returns StopIteration's result) makes it unknown. The hint is marked
#   `kernel_loop`: Python drops it when the repository defines a `loop`
#   method (it would not be Kernel#loop);
# * an `@x ||= <value>` tail has the values of <value> plus the current
#   value of `@x` when truthy. The hint lists `@x` in `ivar_guard`; Python
#   keeps it only when every write of `@x` in the repository (file-wide
#   `ivar_writes` facts below) assigns the same class or a nil/false
#   literal, no `instance_variable_set` / attr writer can write it, and the
#   owner's ancestry is closed (see ruby_producer_guards). Only constructed
#   (`X.new`) values qualify, never producer-call chains.
#
# PVIZ-207 (PASS-75): a value site may also be a producer call -- the
# ReceiverBindExtractor producer-call shapes only (a bare `make` or a
# constant-qualified `Factory.build`; never `self.`/ivar/local receivers,
# dynamic sends, or `new` itself). Such a method yields a `producer_chain`
# hint with its `value_sites` instead of a type; ruby_call_graph proves it
# (every call resolves through the exact ancestry lookup to a proven
# producer and every site agrees on one class) or drops it.
module PVizRubyExtract
    module ProducerExtractor
        module_function

        MAX_DEPTH = 64
        DIVERGING_CALLS = %w[raise fail].freeze
        LOCAL_REBINDING_CALLS = %w[
            binding eval instance_eval class_eval module_eval local_variable_set
        ].freeze
        SCOPE_NODES = %w[DefNode ClassNode ModuleNode SingletonClassNode].freeze
        BLOCK_NODES = %w[BlockNode LambdaNode].freeze
        # PVIZ-222 (PASS-83): calls whose block is its own return target.
        FOREIGN_RETURN_BLOCK_CALLS = %w[lambda define_method define_singleton_method].freeze
        OTHER_LOCAL_WRITES = %w[
            LocalVariableOperatorWriteNode LocalVariableOrWriteNode LocalVariableAndWriteNode
            LocalVariableTargetNode BlockLocalVariableNode
        ].freeze

        # Flow-insensitive facts about one method body.
        class BodyFacts
            attr_reader :returns, :writes, :other_bindings, :ivar_guards
            attr_accessor :abort, :kernel_loop

            def initialize
                @returns = []
                @writes = Hash.new { |h, k| h[k] = [] }
                @other_bindings = {}
                @abort = false
                # PVIZ-222 (PASS-93)
                @ivar_guards = []
                @kernel_loop = false
            end
        end

        # PVIZ-222 (PASS-93): `loop do` block barriers and StopIteration sources.
        LOOP_BARRIERS = %w[WhileNode UntilNode ForNode BlockNode LambdaNode].freeze
        STOP_ITERATION_CALLS = %w[next peek next_values peek_values].freeze
        IVAR_WRITE_KINDS = {
            "InstanceVariableWriteNode" => "write",
            "InstanceVariableOrWriteNode" => "or_write",
            "InstanceVariableAndWriteNode" => "and_write",
            "InstanceVariableOperatorWriteNode" => "op_write",
            "InstanceVariableTargetNode" => "target"
        }.freeze
        SEND_CALLS = %w[send public_send __send__].freeze

        def extract_from_method_body(body_node, parameters_node = nil)
            return nil unless body_node

            facts = collect_facts(body_node, parameters_node)
            return nil if facts.abort

            leaves = []
            facts.returns.each do |ret|
                args = AstHelpers.arguments_nodes(ret)
                return nil unless args.length == 1
                return nil unless value_leaves(args.first, facts, :direct, leaves, [], 0)
            end
            return nil unless value_leaves(body_node, facts, :direct, leaves, [], 0)

            types = leaves.reject { |leaf| leaf == :diverges }
            return nil if types.empty?
            # PVIZ-222 (PASS-93): guarded ivar tails need constructed values.
            return nil if facts.ivar_guards.any? && types.any? { |leaf| leaf.first == :call }
            if types.any? { |leaf| leaf.first == :call }
                sites = types.map do |leaf|
                    if leaf.first == :call
                        { "kind" => "call", "receiver" => leaf[1], "method" => leaf[2] }
                    else
                        { "kind" => "new", "type_simple" => leaf.first }
                    end
                end
                hint = { "evidence_kind" => "producer_chain", "value_sites" => sites.uniq }
                hint["kernel_loop"] = true if facts.kernel_loop
                return hint
            end
            return nil unless types.map(&:first).uniq.length == 1

            kind = if types.length > 1
                       "branch_agreement"
                   elsif types.first.last == :local
                       "local_constructed_return"
                   else
                       "direct_return"
                   end
            hint = { "type_simple" => types.first.first, "evidence_kind" => kind }
            hint["kernel_loop"] = true if facts.kernel_loop
            hint["ivar_guard"] = facts.ivar_guards.uniq unless facts.ivar_guards.empty?
            hint
        end

        def body_statements(body_node)
            return [] unless body_node

            if AstHelpers.node_type?(body_node, "StatementsNode")
                Array(AstHelpers.safe_call(body_node, :body)).compact
            else
                [body_node]
            end
        end

        # `Constant.new(...)` / `A::B.new(...)` only -- never a bare call,
        # never `send`/`const_get`/`method_missing`, never a receiver that
        # isn't a literal constant path.
        def new_call_type(node)
            return nil unless node && AstHelpers.node_type?(node, "CallNode")
            return nil unless AstHelpers.call_name(node) == "new"

            receiver = AstHelpers.safe_call(node, :receiver)
            return nil unless receiver
            return nil unless %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(receiver))

            AstHelpers.constant_name(receiver)
        end

        # PVIZ-207 (PASS-75): `[receiver_constant_or_nil, method]` of a
        # producer-chain call value site, or nil.
        def chain_call_identity(node)
            identity = ReceiverBindExtractor.producer_call_identity(node)
            return nil unless identity && identity[1] != "new"

            identity
        end

        def local_name(node)
            AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))
        end

        # One explicit-stack walk over the body. Nested scopes are skipped;
        # block/lambda nesting is tracked so their `return`s abort and their
        # writes never become a tracked binding's initializer.
        def collect_facts(body_node, parameters_node)
            facts = BodyFacts.new
            AstHelpers.walk(parameters_node) do |node|
                type = AstHelpers.node_type(node)
                facts.other_bindings[local_name(node)] = true if type.end_with?("ParameterNode")
            end

            stack = [[body_node, 0, nil, false]]
            until stack.empty?
                node, block_depth, parent, foreign = stack.pop
                type = AstHelpers.node_type(node)
                next if SCOPE_NODES.include?(type)

                case type
                when "ReturnNode"
                    # PVIZ-222 (PASS-83): see the header (before PASS-83 any
                    # block-nested return aborted).
                    facts.returns << node unless foreign
                when "LocalVariableWriteNode"
                    scope = parent if parent && AstHelpers.node_type?(parent, "StatementsNode")
                    facts.writes[local_name(node)] << [node, block_depth, scope]
                when "CallNode"
                    facts.abort = true if LOCAL_REBINDING_CALLS.include?(AstHelpers.call_name(node))
                else
                    if OTHER_LOCAL_WRITES.include?(type) || type.end_with?("ParameterNode")
                        facts.other_bindings[local_name(node)] = true
                    end
                end

                child_depth = BLOCK_NODES.include?(type) ? block_depth + 1 : block_depth
                child_foreign = foreign || foreign_return_scope?(node, type, parent)
                AstHelpers.each_child(node) { |child| stack.push([child, child_depth, node, child_foreign]) }
            end
            facts
        end

        # PVIZ-222 (PASS-83): a lambda literal, or the block of `lambda` /
        # `define_method` / `define_singleton_method`.
        def foreign_return_scope?(node, type, parent)
            return true if type == "LambdaNode"
            return false unless type == "BlockNode" && parent && AstHelpers.node_type?(parent, "CallNode")

            FOREIGN_RETURN_BLOCK_CALLS.include?(AstHelpers.call_name(parent))
        end

        def else_statements(node, *accessors)
            accessors.each do |acc|
                value = AstHelpers.safe_call(node, acc)
                return value if value
            end
            nil
        end

        # Appends value leaves (`[type, :direct|:local]` or `:diverges`) for
        # every value `node` can evaluate to; false = some value is unknown.
        def value_leaves(node, facts, via, out, following, depth)
            return false if node.nil? || depth > MAX_DEPTH

            case AstHelpers.node_type(node)
            when "StatementsNode"
                last = body_statements(node).last
                return value_leaves(last, facts, via, out, following, depth + 1)
            when "ParenthesesNode"
                return value_leaves(AstHelpers.safe_call(node, :body), facts, via, out, following, depth + 1)
            when "ReturnNode"
                out << :diverges
                return true
            when "CallNode"
                if AstHelpers.safe_call(node, :receiver).nil? && DIVERGING_CALLS.include?(AstHelpers.call_name(node))
                    out << :diverges
                    return true
                end
                return loop_leaves(node, facts, via, out, following, depth) if kernel_loop_call?(node)
                type_name = new_call_type(node)
                if type_name
                    out << [type_name, via]
                    return true
                end
                identity = chain_call_identity(node)
                return false unless identity

                out << [:call, identity[0], identity[1], via]
                return true
            when "LocalVariableWriteNode", "InstanceVariableWriteNode"
                return value_leaves(AstHelpers.safe_call(node, :value), facts, via, out, following, depth + 1)
            when "InstanceVariableOrWriteNode"
                # PVIZ-222 (PASS-93): see the header (`ivar_guard`).
                facts.ivar_guards << local_name(node)
                return value_leaves(AstHelpers.safe_call(node, :value), facts, via, out, following, depth + 1)
            when "LocalVariableReadNode"
                return local_leaves(node, facts, out, following, depth)
            when "IfNode"
                alt = else_statements(node, :subsequent, :consequent)
                return false unless alt

                return value_leaves(AstHelpers.safe_call(node, :statements), facts, via, out, following, depth + 1) &&
                       value_leaves(alt, facts, via, out, following, depth + 1)
            when "UnlessNode"
                alt = else_statements(node, :else_clause, :consequent)
                return false unless alt

                return value_leaves(AstHelpers.safe_call(node, :statements), facts, via, out, following, depth + 1) &&
                       value_leaves(alt, facts, via, out, following, depth + 1)
            when "ElseNode"
                return value_leaves(AstHelpers.safe_call(node, :statements), facts, via, out, following, depth + 1)
            when "CaseNode", "CaseMatchNode"
                alt = else_statements(node, :else_clause, :consequent)
                conditions = Array(AstHelpers.safe_call(node, :conditions))
                return false unless alt && !conditions.empty?

                conditions.each do |cond|
                    return false unless value_leaves(AstHelpers.safe_call(cond, :statements), facts, via, out, following, depth + 1)
                end
                return value_leaves(alt, facts, via, out, following, depth + 1)
            when "BeginNode"
                return begin_leaves(node, facts, via, out, following, depth)
            when "RescueModifierNode"
                return value_leaves(AstHelpers.safe_call(node, :expression), facts, via, out, following, depth + 1) &&
                       value_leaves(AstHelpers.safe_call(node, :rescue_expression), facts, via, out, following, depth + 1)
            end
            false
        end

        # `begin ... rescue ... else ... ensure ... end` (or a def body with
        # rescue): the value is the else clause's (when present) or the main
        # statements', plus every rescue clause's. `ensure` never supplies
        # the value (an explicit `return` there is already a return site).
        def begin_leaves(node, facts, via, out, following, depth)
            else_clause = AstHelpers.safe_call(node, :else_clause)
            main = else_clause || AstHelpers.safe_call(node, :statements)
            return false unless value_leaves(main, facts, via, out, following, depth + 1)

            rescue_clause = AstHelpers.safe_call(node, :rescue_clause)
            guard = 0
            while rescue_clause
                return false if (guard += 1) > MAX_DEPTH
                return false unless value_leaves(AstHelpers.safe_call(rescue_clause, :statements), facts, via, out, following, depth + 1)

                rescue_clause = else_statements(rescue_clause, :subsequent, :consequent)
            end
            true
        end

        def local_leaves(read_node, facts, out, following, depth)
            name = local_name(read_node)
            return false if name.empty? || following.include?(name) || facts.other_bindings[name]

            writes = facts.writes.fetch(name, [])
            # PVIZ-222 (PASS-83): one dominating write suffices; every write
            # is then a value site (before PASS-83: exactly one write).
            return false unless writes.any? do |write_node, block_depth, scope|
                block_depth.zero? && scope && dominates?(write_node, scope, read_node)
            end

            following.push(name)
            ok = writes.all? do |write_node, _block_depth, _scope|
                value_leaves(AstHelpers.safe_call(write_node, :value), facts, :local, out, following, depth + 1)
            end
            following.pop
            ok
        end

        # PVIZ-222 (PASS-93): receiver-less `loop do ... end` with a literal
        # block and no arguments.
        def kernel_loop_call?(node)
            AstHelpers.call_name(node) == "loop" && AstHelpers.safe_call(node, :receiver).nil? &&
                AstHelpers.arguments_nodes(node).empty? &&
                AstHelpers.node_type?(AstHelpers.safe_call(node, :block), "BlockNode")
        end

        def loop_leaves(node, facts, via, out, following, depth)
            body = AstHelpers.safe_call(AstHelpers.safe_call(node, :block), :body)
            return false unless stop_iteration_free?(body)

            breaks = []
            loop_breaks(body, breaks)
            facts.kernel_loop = true
            if breaks.empty?
                out << :diverges
                return true
            end
            breaks.all? do |brk|
                args = AstHelpers.arguments_nodes(brk)
                args.length == 1 && value_leaves(args.first, facts, via, out, following, depth + 1)
            end
        end

        # No StopIteration source / `redo` / `retry` anywhere in the block
        # (nested scopes excluded).
        def stop_iteration_free?(body)
            return true unless body

            stack = [body]
            until stack.empty?
                node = stack.pop
                type = AstHelpers.node_type(node)
                next if SCOPE_NODES.include?(type)
                return false if %w[RedoNode RetryNode].include?(type)
                if %w[ConstantReadNode ConstantPathNode].include?(type) &&
                   AstHelpers.constant_name(node).to_s.split("::").last == "StopIteration"
                    return false
                end
                if type == "CallNode" && STOP_ITERATION_CALLS.include?(AstHelpers.call_name(node)) &&
                   AstHelpers.safe_call(node, :receiver)
                    return false
                end
                AstHelpers.each_child(node) { |child| stack.push(child) }
            end
            true
        end

        # The `break`s that leave the loop block itself.
        def loop_breaks(body, breaks)
            return unless body

            stack = [body]
            until stack.empty?
                node = stack.pop
                type = AstHelpers.node_type(node)
                next if SCOPE_NODES.include?(type) || LOOP_BARRIERS.include?(type)

                breaks << node if type == "BreakNode"
                AstHelpers.each_child(node) { |child| stack.push(child) }
            end
        end

        # PVIZ-222 (PASS-93): every instance-variable write of a file (any
        # scope: methods, class bodies, blocks, top level) with its lexical
        # owner, and every `instance_variable_set` (direct or through a
        # literal `send(:instance_variable_set, ...)`): name or nil when not
        # a literal. Values: `X.new` -> {"kind" => "new"}, nil/false ->
        # {"kind" => "falsy"}, anything else absent (unknown).
        def ivar_writes(root)
            out = []
            return out unless root

            stack = [[root, [], nil]]
            until stack.empty?
                node, owners, env = stack.pop
                type = AstHelpers.node_type(node)
                child_owners = owners
                # accuracy overhaul: the names the enclosing method types, for `@user = user`
                if %w[DefNode SingletonMethodNode].include?(type)
                    env = ReceiverBindExtractor.flow_typed(AstHelpers.safe_call(node, :body), AstHelpers.safe_call(node, :parameters))
                elsif %w[ClassNode ModuleNode].include?(type)
                    env = nil
                end
                if %w[ClassNode ModuleNode].include?(type)
                    fq = DeclarationExtractor.declaration_name(node, owners)
                    child_owners = owners + [fq] if fq
                end
                kind = IVAR_WRITE_KINDS[type]
                if kind
                    out << {
                        "name" => local_name(node),
                        "kind" => kind,
                        "value" => ivar_value(node, kind),
                        "finder" => ivar_finder(node, kind, env),
                        "owner" => owners.last,
                        "line" => AstHelpers.start_line(node)
                    }.compact
                elsif type == "CallNode"
                    target = ivar_set_target(node)
                    if target
                        out << {
                            "kind" => "ivar_set", "name" => target == :dynamic ? nil : target,
                            "line" => AstHelpers.start_line(node)
                        }.compact
                    end
                end
                AstHelpers.each_child(node) { |child| stack.push([child, child_owners, env]) }
            end
            out.sort_by { |w| [w["line"] || 0, w["name"].to_s, w["kind"]] }
        end

        # accuracy overhaul (Ruby local typing): `@story = Story.find(..)` / `@story ||= Story.where(..).first` -- the constant, the last
        # call and the plain calls between, for the class-wide typing of the ivar (the resolver decides what kind of producer it is)
        def ivar_finder(node, kind, env = nil)
            return nil unless %w[write or_write].include?(kind)

            value = AstHelpers.safe_call(node, :value)
            idents = ReceiverBindExtractor.value_identities(value, env)
            return nil if idents.nil? || idents.empty?

            h = ReceiverBindExtractor.identity_hash(idents[0]) # a bare call (`@story = find_story`) has no receiver
            alts = idents[1..-1].uniq.map { |a| ReceiverBindExtractor.identity_hash(a) }
            h["alts"] = alts unless alts.empty?
            h
        end

        def ivar_value(node, kind)
            return nil unless %w[write or_write and_write].include?(kind)

            value = AstHelpers.safe_call(node, :value)
            type_name = new_call_type(value)
            return { "kind" => "new", "type_simple" => type_name } if type_name
            return { "kind" => "falsy" } if %w[NilNode FalseNode].include?(AstHelpers.node_type(value))

            nil
        end

        def ivar_set_target(node)
            args = AstHelpers.arguments_nodes(node)
            name = AstHelpers.call_name(node)
            if SEND_CALLS.include?(name)
                return nil unless AstHelpers.node_type?(args[0], "SymbolNode") &&
                                  AstHelpers.string_literal(args[0]) == "instance_variable_set"

                args = args[1..] || []
            elsif name != "instance_variable_set"
                return nil
            end
            first = args[0]
            return :dynamic unless %w[SymbolNode StringNode].include?(AstHelpers.node_type(first))

            AstHelpers.string_literal(first) || :dynamic
        end

        def dominates?(write_node, scope, read_node)
            w = AstHelpers.safe_call(write_node, :location)
            sc = AstHelpers.safe_call(scope, :location)
            r = AstHelpers.safe_call(read_node, :location)
            return false unless w && sc && r

            sc.start_offset <= r.start_offset && r.end_offset <= sc.end_offset && w.end_offset <= r.start_offset
        end
    end
end
