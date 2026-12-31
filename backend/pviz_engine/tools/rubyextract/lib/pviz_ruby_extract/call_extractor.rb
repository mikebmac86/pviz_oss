# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/call_extractor.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module CallExtractor 
        module_function 
        
        IGNORE_CALLS = %w[ 
            require require_relative load autoload gem 
            class module def if unless while until case when begin end 
            include extend prepend attr_reader attr_writer attr_accessor 
        ].freeze 
        
        DYNAMIC_CALLS = %w[send public_send __send__ method_missing const_get constantize safe_constantize].freeze 
        
        # PVIZ-040 (PASS-39): blocks passed to these calls may run with a
        # different `self` (instance_eval-style DSLs, class bodies built at
        # runtime), so bare/self calls inside them do not name the caller's
        # own owner.
        SELF_REBINDING_CALLS = %w[
            instance_eval instance_exec class_eval class_exec module_eval module_exec
            define_method define_singleton_method
        ].freeze
        SELF_REBINDING_CONSTRUCTORS = {
            "Class" => %w[new], "Module" => %w[new], "Struct" => %w[new], "Data" => %w[define]
        }.freeze
        NESTED_SCOPE_NODES = %w[DefNode ClassNode ModuleNode SingletonClassNode].freeze
        
        # PVIZ-180 (PASS-56): script-scope calls of a file -- the top-level
        # statements outside every def/class/module/`class << x` body (those
        # scopes are pruned, not flagged: their calls belong to the methods
        # MethodExtractor records, or to class bodies, which are not script
        # scope).
        def extract_top_level(root) 
            return [] unless root 
            
            statements = AstHelpers.node_type?(root, "ProgramNode") ? AstHelpers.safe_call(root, :statements) : root
            extract_from_method_body(statements, prune_scopes: true, core_env: CoreTyping.local_env(statements, nil))
        end 
        
        # accuracy overhaul (DYNAMIC calls, 2026-12-11): the name of a def's `&blk` parameter when the body neither
        # writes that name nor declares a parameter of the same name in a nested block (`|blk|`) -- then every
        # `blk.call(..)` / `blk.(..)` in the body invokes the block the caller passed. nil otherwise.
        def block_param_name(params_node, body_node)
            blk = AstHelpers.safe_call(params_node, :block)
            return nil unless AstHelpers.node_type?(blk, "BlockParameterNode")

            name = AstHelpers.value_to_s(AstHelpers.safe_call(blk, :name))
            return nil if name.nil? || name.empty?
            return nil if body_node && ReceiverBindExtractor.rewrites_name?(body_node, name)

            shadow = {}
            ReceiverBindExtractor.collect_param_names(body_node, shadow)
            shadow[name] ? nil : name
        end

        def extract_from_method_body(body_node, prune_scopes: false, block_param: nil, core_env: nil)
            calls = []
            return calls unless body_node
            
            # Iterative walk (same DFS order as AstHelpers.walk) that carries a
            # "self is rebound here" flag down into rebinding blocks and
            # nested def/class scopes.
            # accuracy overhaul (2026-12-11): the third element says the node sits directly in an RSpec example-group body
            # (see rspec_group_call?); a def, a lambda and any other block reset it.
            group_extends = []
            stack = [[body_node, false, false]]
            until stack.empty?
                node, rebound, group = stack.pop
                next if prune_scopes && NESTED_SCOPE_NODES.include?(AstHelpers.node_type(node))
                child_rebound = rebound || NESTED_SCOPE_NODES.include?(AstHelpers.node_type(node))
                child_group = group && !NESTED_SCOPE_NODES.include?(AstHelpers.node_type(node)) &&
                    !AstHelpers.node_type?(node, "LambdaNode")
                block_node = nil

                if AstHelpers.node_type?(node, "CallNode")
                    block_node = AstHelpers.safe_call(node, :block)
                    call = call_record(node, rebound, block_param, core_env)
                    call["rspec_group"] = true if call && group && AstHelpers.safe_call(node, :receiver).nil?
                    if group && AstHelpers.call_name(node) == "extend" && AstHelpers.safe_call(node, :receiver).nil?
                        # a group-level `extend M` adds M's methods to the group body: the analyzer keeps the group rule only
                        # for modules Ruby itself ships (`Forwardable`); "?" stands for an argument that is not a constant
                        args = AstHelpers.arguments_nodes(node)
                        group_extends.concat(args.empty? ? ["?"] : args.map { |a| static_constant_path(a) || "?" })
                    end
                    calls << call if call
                end

                children = node.respond_to?(:child_nodes) ? node.child_nodes.compact : []
                children.reverse_each do |child|
                    flag = child_rebound
                    flag = true if block_node && child.equal?(block_node) && self_rebinding_call?(node)
                    in_group = child_group
                    in_group = rspec_group_call?(node, group) if block_node && child.equal?(block_node)
                    stack.push([child, flag, in_group])
                end
            end
            unless group_extends.empty?
                exts = group_extends.uniq.sort
                calls.each { |c| c["rspec_group_extends"] = exts if c["rspec_group"] }
            end

            dedupe(calls) 
        end 
        
        def call_record(node, rebound, block_param = nil, core_env = nil)
            name = AstHelpers.call_name(node)
            return nil if name.nil? || IGNORE_CALLS.include?(name)

            receiver_node = AstHelpers.safe_call(node, :receiver)
            dynamic = DYNAMIC_CALLS.include?(name)
            block_call = block_param && name == "call" && AstHelpers.node_type?(receiver_node, "LocalVariableReadNode") &&
                AstHelpers.value_to_s(AstHelpers.safe_call(receiver_node, :name)) == block_param
            
            { 
                "receiver" => AstHelpers.receiver_name(receiver_node), 
                "method" => name, 
                "receiver_kind" => AstHelpers.receiver_kind(receiver_node),
                # 2026-12-03 (review): `::Worker.perform_async`: the receiver is root-anchored (the name alone loses it)
                "receiver_absolute" => (static_constant_path(receiver_node).to_s.start_with?("::") ? true : nil), 
                "call_form" => call_form(receiver_node, name, dynamic), 
                "receiver_constructed" => receiver_constructed(receiver_node), 
                "dynamic" => dynamic, 
                "self_rebound" => rebound ? true : nil,
                "receiver_block_param" => block_call ? true : nil,
                # accuracy overhaul (Ruby core typing): the core class the receiver holds, {"root", "chain"} (core_typing.rb)
                "core_recv" => receiver_node && !dynamic ? CoreTyping.receiver_record(receiver_node, core_env) : nil,
                "raw" => dynamic ? AstHelpers.source(node) : nil, 
                # Phase 7 (cross-talk clients): the readable arguments of a call named like an HTTP request
                "env" => HttpClientExtractor.env_name(node, name),
                "http" => HttpClientExtractor.payload(node, name),
                "loc" => AstHelpers.loc(node) 
            }.compact 
        end 
        
        # PVIZ-178 (PASS-56): the receiver is itself a direct construction --
        # `Const.new(...)` names the constant as written; a bare `new(...)` or
        # `self.new(...)` yields "self" (whether that is the caller's own class
        # depends on the caller's context, decided in Python). Anything else
        # (`obj.new`, `build(x).new`, factory calls) is not a construction.
        def receiver_constructed(receiver_node) 
            return nil unless AstHelpers.node_type?(receiver_node, "CallNode") 
            return nil unless AstHelpers.call_name(receiver_node) == "new" 
            
            inner = AstHelpers.safe_call(receiver_node, :receiver) 
            return "self" if inner.nil? || AstHelpers.node_type?(inner, "SelfNode") 
            
            static_constant_path(inner) 
        end 
        
        # `A::B` as written, `::A::B` for a root-anchored path; nil when any
        # segment's parent is not itself a constant (`obj::B`, `x.y::B`).
        def static_constant_path(node) 
            case AstHelpers.node_type(node) 
            when "ConstantReadNode" 
                AstHelpers.value_to_s(AstHelpers.safe_call(node, :name)) 
            when "ConstantPathNode" 
                name = AstHelpers.value_to_s(AstHelpers.safe_call(node, :name)) 
                return nil unless name 
                
                parent = AstHelpers.safe_call(node, :parent) 
                return "::#{name}" if parent.nil? 
                
                prefix = static_constant_path(parent) 
                prefix ? "#{prefix}::#{name}" : nil 
            end 
        end 
        
        RSPEC_GROUP_CALLS = %w[
            describe context feature shared_examples shared_examples_for shared_context example_group
            xdescribe fdescribe xcontext fcontext
        ].freeze

        # Does the block of this call run as an RSpec example-group body? `RSpec.describe X do`, or a receiverless
        # `describe` / `context` / `shared_examples` .. made directly in another group body.
        def rspec_group_call?(node, in_group)
            name = AstHelpers.call_name(node)
            return false unless RSPEC_GROUP_CALLS.include?(name)

            recv = AstHelpers.safe_call(node, :receiver)
            return in_group if recv.nil?

            %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(recv)) &&
                AstHelpers.constant_name(recv).to_s.sub(/\A::/, "") == "RSpec"
        end

        def self_rebinding_call?(node)
            name = AstHelpers.call_name(node) 
            return true if SELF_REBINDING_CALLS.include?(name) 
            
            receiver = AstHelpers.safe_call(node, :receiver) 
            return false unless receiver && %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(receiver)) 
            
            Array(SELF_REBINDING_CONSTRUCTORS[AstHelpers.constant_name(receiver).to_s.sub(/\A::/, "")]).include?(name) 
        end 
        
        def call_form(receiver_node, name, dynamic) 
            return name if dynamic 
            return "bare_call" unless receiver_node 
            
            case AstHelpers.receiver_kind(receiver_node) 
            when "constant" 
                "constant_receiver" 
            when "self" 
                "self_receiver" 
            when "ivar" 
                "ivar_receiver" 
            when "local" 
                "local_receiver" 
            when "call_result" 
                "chained_call" 
            else 
                "receiver_call" 
            end 
        end 
        
        SUPER_NODES = %w[SuperNode ForwardingSuperNode].freeze

        # PVIZ-223 (PASS-83): `super` / `super(...)` sites of a def body that
        # refer to THIS def (Prism SuperNode / ForwardingSuperNode). Sites
        # inside nested def/class/module scopes or inside self-rebinding
        # blocks (define_method, instance_eval, class_eval, ...) name another
        # method and are dropped; ordinary blocks keep the def's `super`.
        # Kept apart from `calls`, so no bare-call consumer mistakes a
        # `super` site for a self call.
        def extract_super_sites(body_node)
            sites = []
            return sites unless body_node

            stack = [[body_node, false]]
            until stack.empty?
                node, rebound = stack.pop
                type = AstHelpers.node_type(node)
                next if NESTED_SCOPE_NODES.include?(type)

                if SUPER_NODES.include?(type)
                    unless rebound
                        sites << {
                            "forwarding" => type == "ForwardingSuperNode" ? true : nil,
                            "loc" => AstHelpers.loc(node)
                        }.compact
                    end
                end
                block_node = AstHelpers.node_type?(node, "CallNode") ? AstHelpers.safe_call(node, :block) : nil
                children = node.respond_to?(:child_nodes) ? node.child_nodes.compact : []
                children.reverse_each do |child|
                    flag = rebound || (block_node && child.equal?(block_node) && self_rebinding_call?(node))
                    stack.push([child, flag])
                end
            end
            sites
        end

        def dedupe(calls) 
            seen = {} 
            calls.each_with_object([]) do |call, out| 
                key = [ 
                    call["receiver"], 
                    call["method"], 
                    call["call_form"], 
                    call.dig("loc", "line"), 
                    call.dig("loc", "col") 
                ] 
                next if seen[key] 
                
                seen[key] = true 
                out << call 
            end 
        end 
    end 
end