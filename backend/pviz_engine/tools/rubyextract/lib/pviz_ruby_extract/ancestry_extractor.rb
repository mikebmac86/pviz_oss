# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/ancestry_extractor.rb
# frozen_string_literal: true

module PVizRubyExtract
    # PVIZ-143 / PVIZ-065 (PASS-66): explicit, statement-exact ancestry and
    # class-body DSL facts per class/module declaration.
    #
    # Only DIRECT statements of a class/module body count as static
    # ancestry: `include`/`prepend`/`extend` with constant-path (or `self`)
    # arguments, `module_function`, and registration DSL verbs with literal
    # symbol arguments. A mixin call anywhere else in the body (conditionals,
    # blocks, method bodies, `class << self`) or with a non-constant argument
    # marks the declaration `dynamic_mixins`; `X.include(M)`,
    # `X.send(:include, M)` and `X.class_eval { include M }` are reported as
    # foreign mixins of X. Python (analyzer/ruby/ruby_ancestry.py) resolves
    # the constant spellings and decides exactness; nothing is resolved here.
    module AncestryExtractor
        module_function

        MIXIN_OPS = %w[include prepend extend].freeze
        SEND_CALLS = %w[send public_send __send__].freeze
        EVAL_CALLS = %w[class_eval class_exec module_eval module_exec].freeze
        # `def self.<hook>` lets a module/class rewrite its includers or
        # subclasses at runtime.
        HOOK_DEFS = %w[included extended prepended inherited append_features prepend_features extend_object].freeze
        # Concern-style class-body blocks evaluated in the includer.
        INCLUDER_BLOCK_CALLS = %w[included prepended class_methods].freeze
        # Registration verbs whose literal symbol arguments name methods the
        # framework invokes (Rails controller/model callbacks, `validate`).
        HOOK_VERBS = %w[
            before_action after_action around_action
            prepend_before_action prepend_after_action prepend_around_action
            append_before_action append_after_action append_around_action
            before_validation after_validation
            before_save after_save around_save
            before_create after_create around_create
            before_update after_update around_update
            before_destroy after_destroy around_destroy
            after_commit after_rollback
            after_create_commit after_update_commit after_destroy_commit after_save_commit
            after_initialize after_find after_touch
            validate
            skip_before_action skip_after_action skip_around_action
        ].freeze
        CONDITION_KEYS = %w[if unless].freeze
        # PVIZ-209 (PASS-76): a registration restricted by any of these keys
        # is "partial" (a skip_* that does not remove the callback
        # everywhere).
        PARTIAL_KEYS = %w[only except if unless].freeze

        def extract(root)
            decls = []
            foreign = []
            scan(root, [], nil, decls, foreign)
            { "declarations" => decls, "foreign_mixins" => foreign }
        end

        # `uncond` (2026-12-03, review): the node runs whenever its file is loaded: it is a statement of the program or
        # of a class / module body, not inside a method, a block or a condition.
        UNCONDITIONAL_PARENTS = %w[ProgramNode StatementsNode ClassNode ModuleNode].freeze

        # `selfctx` (accuracy overhaul, 2026-12-11): what `self` is where the node runs, inside the declaration `rec` --
        # "class" (its body, a `def self.x`, a def in `class << self`), "singleton_class" (a `class << self` body),
        # "instance" (an instance method) or "unknown" (any block, anything else). A dynamic mixin call records
        # "<op>@<selfctx>" in `dynamic_mixin_sites`, so Python can place the hole where Ruby inserts the module.
        def scan(node, stack, rec, decls, foreign, uncond = true, selfctx = "class")
            return unless node

            type = AstHelpers.node_type(node)
            if %w[ClassNode ModuleNode].include?(type)
                fq = DeclarationExtractor.declaration_name(node, stack)
                if fq
                    child = declaration_record(node, fq, type, stack)
                    decls << child
                    process_body(node, stack + [fq], child, decls, foreign)
                    return
                end
            end

            if type == "CallNode"
                record_foreign(node, stack, foreign, uncond)
                if rec && mixin_call?(node)
                    rec["dynamic_mixins"] = true
                    (rec["dynamic_mixin_sites"] ||= []) << "#{AstHelpers.call_name(node)}@#{selfctx}"
                end
                if rec && INCLUDER_BLOCK_CALLS.include?(AstHelpers.call_name(node)) &&
                   AstHelpers.safe_call(node, :receiver).nil? && AstHelpers.safe_call(node, :block)
                    rec["includer_blocks"] = true
                end
            end

            if type == "DefNode" && rec
                recv = AstHelpers.safe_call(node, :receiver)
                name = AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))
                if AstHelpers.node_type?(recv, "SelfNode") && HOOK_DEFS.include?(name)
                    (rec["hook_defs"] ||= []) << name
                    (rec["hook_bodies"] ||= []) << hook_body(node, name)
                end
            end

            inner = uncond && UNCONDITIONAL_PARENTS.include?(type)
            child_ctx = child_self_context(node, type, selfctx)
            AstHelpers.each_child(node) { |c| scan(c, stack, rec, decls, foreign, inner, child_ctx) }
        end

        def child_self_context(node, type, selfctx)
            case type
            when "SingletonClassNode"
                AstHelpers.node_type?(AstHelpers.safe_call(node, :expression), "SelfNode") && selfctx == "class" ? "singleton_class" : "unknown"
            when "DefNode"
                recv = AstHelpers.safe_call(node, :receiver)
                if recv.nil?
                    { "class" => "instance", "singleton_class" => "class" }.fetch(selfctx, "unknown")
                elsif AstHelpers.node_type?(recv, "SelfNode") && selfctx == "class"
                    "class"
                else
                    "unknown"
                end
            when "CallNode"
                # the block of a call on another object (`extensions.each do .. end`) keeps self unless the call is a
                # rebinding one (class_eval, instance_eval, Class.new, define_method, ..); the block of a receiverless or
                # self call (`describe do`, `configure do`) is a DSL's, which may evaluate it anywhere
                recv = AstHelpers.safe_call(node, :receiver)
                if CallExtractor.self_rebinding_call?(node) || recv.nil? || AstHelpers.node_type?(recv, "SelfNode")
                    "unknown"
                else
                    selfctx
                end
            else
                selfctx
            end
        end

        # PVIZ-243 (PASS-93): `lexical_nesting` is the cref list of the body
        # as written (`Module.nesting` inside it, innermost first, like
        # MethodExtractor's); a superclass expression is evaluated in the
        # enclosing cref (the list without its first entry).
        def declaration_record(node, fq, type, stack = [])
            rec = {
                "owner" => fq,
                "kind" => type == "ClassNode" ? "class" : "module",
                "line" => AstHelpers.start_line(node),
                "lexical_nesting" => (stack + [fq]).reverse,
                "events" => [],
                "module_function" => [],
                "hooks" => []
            }
            if type == "ClassNode"
                sup = AstHelpers.safe_call(node, :superclass)
                if sup
                    rec["superclass"] = CallExtractor.static_constant_path(sup) || "<dynamic>"
                end
            end
            rec
        end

        def body_statements(node)
            body = AstHelpers.safe_call(node, :body)
            return [] unless body
            return Array(AstHelpers.safe_call(body, :body)) if AstHelpers.node_type?(body, "StatementsNode")

            if AstHelpers.node_type?(body, "BeginNode")
                stmts = AstHelpers.safe_call(body, :statements)
                return Array(AstHelpers.safe_call(stmts, :body))
            end
            [body]
        end

        def process_body(node, stack, rec, decls, foreign)
            # Superclass expressions are scanned like any other non-body code.
            scan(AstHelpers.safe_call(node, :superclass), stack[0...-1], nil, decls, foreign)
            section = false
            body_statements(node).each do |stmt|
                type = AstHelpers.node_type(stmt)
                if type == "CallNode" && direct_receiver?(stmt)
                    name = AstHelpers.call_name(stmt)
                    if MIXIN_OPS.include?(name)
                        record_mixin_events(stmt, name, rec)
                        next
                    end
                    if name == "module_function"
                        section = true if record_module_function(stmt, rec)
                        next
                    end
                    # PVIZ-209 (PASS-76): a Concern-style `included do ... end`
                    # block holding only registration verbs is not an
                    # includer-rewriting block; its verbs register on the
                    # includer.
                    # PVIZ-223 (PASS-83): a Concern `class_methods do ... end`
                    # block only defines `<module>::ClassMethods` methods
                    # (MethodExtractor re-owns its defs); it no longer marks
                    # the module's includers as rewritten.
                    if rec["kind"] == "module" && name == "class_methods" && class_methods_block?(stmt)
                        rec["class_methods_block"] = true
                        block_statements(stmt).each { |s| scan(s, stack, rec, decls, foreign, false, "unknown") }
                        next
                    end
                    if rec["kind"] == "module" && registration_only_block?(stmt)
                        hooks = { "hooks" => [] }
                        block_statements(stmt).each do |s|
                            record_hook(s, AstHelpers.call_name(s), hooks)
                        end
                        (rec["includer_hooks"] ||= []).concat(hooks["hooks"])
                        next
                    end
                    record_hook(stmt, name, rec) if HOOK_VERBS.include?(name) && AstHelpers.safe_call(stmt, :receiver).nil?
                elsif type == "DefNode" && section && AstHelpers.safe_call(stmt, :receiver).nil?
                    rec["module_function"] << AstHelpers.value_to_s(AstHelpers.safe_call(stmt, :name))
                end
                scan(stmt, stack, rec, decls, foreign)
            end
            rec["module_function"].uniq!
        end

        def block_statements(call)
            block = AstHelpers.safe_call(call, :block)
            body = block && AstHelpers.safe_call(block, :body)
            return [] unless body
            return Array(AstHelpers.safe_call(body, :body)) if AstHelpers.node_type?(body, "StatementsNode")

            [body]
        end

        def class_methods_block?(call)
            AstHelpers.safe_call(call, :receiver).nil? && AstHelpers.arguments_nodes(call).empty? &&
                AstHelpers.node_type?(AstHelpers.safe_call(call, :block), "BlockNode")
        end

        def registration_only_block?(call)
            return false unless %w[included prepended].include?(AstHelpers.call_name(call))
            return false unless AstHelpers.safe_call(call, :receiver).nil? && AstHelpers.arguments_nodes(call).empty?

            block = AstHelpers.safe_call(call, :block)
            return false unless AstHelpers.node_type?(block, "BlockNode")

            block_statements(call).all? do |s|
                AstHelpers.node_type?(s, "CallNode") && AstHelpers.safe_call(s, :receiver).nil? &&
                    HOOK_VERBS.include?(AstHelpers.call_name(s)) && AstHelpers.safe_call(s, :block).nil?
            end
        end

        def direct_receiver?(node)
            recv = AstHelpers.safe_call(node, :receiver)
            recv.nil? || AstHelpers.node_type?(recv, "SelfNode")
        end

        def mixin_call?(node)
            MIXIN_OPS.include?(AstHelpers.call_name(node)) && direct_receiver?(node)
        end

        # `include A, B` appends B first, then A (Ruby processes the
        # arguments in reverse), so events are stored in effective order.
        def record_mixin_events(node, op, rec)
            args = AstHelpers.arguments_nodes(node)
            if args.empty? || AstHelpers.safe_call(node, :block)
                rec["dynamic_mixins"] = true
                (rec["dynamic_mixin_sites"] ||= []) << "#{op}@class"
                return
            end
            line = AstHelpers.start_line(node)
            args.reverse_each do |arg|
                target = if AstHelpers.node_type?(arg, "SelfNode")
                             "self"
                         else
                             CallExtractor.static_constant_path(arg)
                         end
                if target.nil?
                    rec["dynamic_mixins"] = true
                    (rec["dynamic_mixin_sites"] ||= []) << "#{op}@class"
                    next
                end
                rec["events"] << { "op" => op, "target" => target, "line" => line }
            end
        end

        # Bare `module_function` opens a section (returns true); with
        # arguments it copies the named methods.
        def record_module_function(node, rec)
            args = AstHelpers.arguments_nodes(node)
            return true if args.empty?

            args.each do |arg|
                name = case AstHelpers.node_type(arg)
                       when "SymbolNode", "StringNode" then AstHelpers.string_literal(arg)
                       when "DefNode" then AstHelpers.value_to_s(AstHelpers.safe_call(arg, :name))
                       end
                if name
                    rec["module_function"] << name
                else
                    rec["module_function_dynamic"] = true
                end
            end
            false
        end

        def record_hook(node, verb, rec)
            names = []
            conditions = []
            partial = false
            AstHelpers.arguments_nodes(node).each do |arg|
                case AstHelpers.node_type(arg)
                when "SymbolNode", "StringNode"
                    name = AstHelpers.string_literal(arg)
                    names << name if name
                when "KeywordHashNode", "HashNode"
                    Array(AstHelpers.safe_call(arg, :elements)).each do |assoc|
                        unless AstHelpers.node_type?(assoc, "AssocNode")
                            partial = true
                            next
                        end

                        key = AstHelpers.safe_call(assoc, :key)
                        key_name = AstHelpers.node_type?(key, "SymbolNode") ? AstHelpers.string_literal(key) : nil
                        partial = true if key_name.nil? || PARTIAL_KEYS.include?(key_name)
                        next unless key_name && CONDITION_KEYS.include?(key_name)

                        conditions.concat(symbol_values(AstHelpers.safe_call(assoc, :value)))
                    end
                else
                    partial = true
                end
            end
            return if names.empty? && conditions.empty?

            rec["hooks"] << {
                "verb" => verb,
                "names" => names,
                "conditions" => conditions,
                "partial" => partial || nil,
                "line" => AstHelpers.start_line(node)
            }.reject { |_k, v| v.nil? || (v.respond_to?(:empty?) && v.empty?) }
        end

        def symbol_values(node)
            case AstHelpers.node_type(node)
            when "SymbolNode"
                [AstHelpers.string_literal(node)].compact
            when "ArrayNode"
                Array(AstHelpers.safe_call(node, :elements)).filter_map do |el|
                    AstHelpers.string_literal(el) if AstHelpers.node_type?(el, "SymbolNode")
                end
            else
                []
            end
        end

        # 2026-12-02: what a `def self.<hook>(base)` body does to the class it hooks. benign: the body cannot change
        # the hooked class; base_extends: the constants of `base.extend(X)` on the hook's first parameter (the
        # ClassMethods pattern), which is then the only change.
        #
        # 2026-12-03 (review): benign is now what the body is seen NOT to do, call by call, instead of the absence of
        # a list of changing calls. Any call on the hooked class other than a query, any call without a receiver other
        # that is handed the hooked class, and any other call that is handed the hooked class (a registry `<<` aside) can
        # change it (`base.class_attribute :events`, `setup(base)`, `Dsl.install(base)`), so the hook is not benign.
        # `base.extend(X)` counts only in `included` (the one hook whose extends Python applies), as a statement of
        # the body (not under a condition). `append_features` / `prepend_features` / `extend_object` without `super`
        # replace Ruby's own mixing-in and are never benign.
        HOOK_CHANGING = %w[include prepend extend define_method define_singleton_method class_eval class_exec
                           module_eval module_exec instance_eval instance_exec send public_send __send__
                           attr_accessor attr_reader attr_writer alias_method const_set remove_method
                           undef_method eval binding].freeze
        HOOK_BASE_QUERIES = %w[name to_s inspect is_a? kind_of? instance_of? respond_to? == != < <= ancestors
                               superclass instance_methods method_defined? const_defined? hash eql? equal? nil?].freeze
        HOOK_BARE_CALLS = %w[puts print p pp warn raise fail require require_relative block_given? lambda proc].freeze
        HOOK_COLLECTING = %w[<< push append add unshift store []= include? member? key? == != delete].freeze
        HOOK_REPLACES_MIXING = %w[append_features prepend_features extend_object].freeze

        def hook_body(defn, name)
            params = AstHelpers.safe_call(AstHelpers.safe_call(defn, :parameters), :requireds)
            base = Array(params).length >= 1 ? AstHelpers.value_to_s(AstHelpers.safe_call(params.first, :name)) : nil
            is_base = lambda do |n|
                base && AstHelpers.node_type?(n, "LocalVariableReadNode") &&
                    AstHelpers.value_to_s(AstHelpers.safe_call(n, :name)) == base
            end
            benign = true
            extends = []
            calls_super = false
            body = AstHelpers.safe_call(defn, :body)
            top = if AstHelpers.node_type?(body, "StatementsNode")
                      Array(AstHelpers.safe_call(body, :body))
                  else
                      []
                  end
            counted = []
            top.each do |stmt|
                next unless name == "included" && AstHelpers.node_type?(stmt, "CallNode") &&
                            AstHelpers.call_name(stmt) == "extend" && is_base.call(AstHelpers.safe_call(stmt, :receiver)) &&
                            AstHelpers.safe_call(stmt, :block).nil?

                args = AstHelpers.arguments_nodes(stmt)
                next if args.empty? || !args.all? { |a| CallExtractor.static_constant_path(a) }

                extends.concat(args.map { |a| CallExtractor.static_constant_path(a) })
                counted << stmt
            end
            AstHelpers.walk(body) do |n|
                type = AstHelpers.node_type(n)
                calls_super = true if %w[SuperNode ForwardingSuperNode].include?(type)
                benign = false if type == "SingletonClassNode"
                next unless type == "CallNode"
                next if counted.any? { |c| c.equal?(n) }

                cname = AstHelpers.call_name(n)
                recv = AstHelpers.safe_call(n, :receiver)
                args = AstHelpers.arguments_nodes(n)
                if HOOK_CHANGING.include?(cname)
                    benign = false
                elsif is_base.call(recv)
                    benign = false unless HOOK_BASE_QUERIES.include?(cname)
                elsif recv.nil?
                    # a reader or helper call is fine (`registry`, `log("x")`) unless it is handed the hooked class
                    benign = false if args.any? { |a| is_base.call(a) } && !HOOK_BARE_CALLS.include?(cname)
                elsif args.any? { |a| is_base.call(a) }
                    benign = false unless HOOK_COLLECTING.include?(cname)
                end
            end if body
            benign = false if HOOK_REPLACES_MIXING.include?(name) && !calls_super
            { "name" => name, "benign" => benign, "base_extends" => extends }
        end

        def record_foreign(node, stack, foreign, uncond = true)
            name = AstHelpers.call_name(node)
            recv = AstHelpers.safe_call(node, :receiver)
            return unless recv && %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(recv))

            target = CallExtractor.static_constant_path(recv)
            return unless target

            op = nil
            if MIXIN_OPS.include?(name)
                op = name
            elsif SEND_CALLS.include?(name)
                first = AstHelpers.first_argument(node)
                sym = AstHelpers.string_literal(first) if AstHelpers.node_type?(first, "SymbolNode")
                op = sym if MIXIN_OPS.include?(sym)
            elsif EVAL_CALLS.include?(name)
                block = AstHelpers.safe_call(node, :block)
                op = "class_eval" if block && contains_mixin_call?(block)
            end
            return unless op

            # 2026-12-02: the modules of a direct `X.include(M, ..)` / `X.send(:include, M)` when every one is a
            # constant: Python then adds them to X instead of leaving X open
            margs = AstHelpers.arguments_nodes(node)
            margs = margs.drop(1) if SEND_CALLS.include?(name)
            mixins = nil
            # 2026-12-03 (review): only when the call always runs. Inside a method, a block or a condition
            # (`def self.install!; Shipment.include(Patch); end`) the target stays open, as before 2026-12-02.
            if uncond && MIXIN_OPS.include?(op) && !margs.empty? && margs.all? { |a| CallExtractor.static_constant_path(a) }
                mixins = margs.map { |a| CallExtractor.static_constant_path(a) }
            end
            foreign << {
                "target" => target,
                "op" => op,
                "scope_owner" => stack.last,
                "line" => AstHelpers.start_line(node),
                "mixins" => mixins
            }.compact
        end

        def contains_mixin_call?(node)
            found = false
            AstHelpers.walk(node) do |n|
                found = true if AstHelpers.node_type?(n, "CallNode") && mixin_call?(n)
            end
            found
        end
    end
end
