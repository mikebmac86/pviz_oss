# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/method_extractor.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module MethodExtractor 
        module_function 
        
        # PVIZ-040 (PASS-39): class-body calls that define methods without a
        # `def`. Only recorded as conflict evidence -- never as declarations.
        DYNAMIC_DEFINERS = %w[
            define_method define_singleton_method alias_method
            attr attr_reader attr_writer attr_accessor
        ].freeze
        
        def extract(root) 
            extract_with_dynamic_defs(root).first 
        end 
        
        # Returns [methods, dynamic_method_defs].
        def extract_with_dynamic_defs(root) 
            out = [] 
            dyn = [] 
            walk_methods(root, [], "public", out, false, dyn) 
            [out, dyn] 
        end 
        
        # `singleton` is true inside `class << self`. Prism has no
        # SingletonMethodNode: `def self.x` is a DefNode whose receiver is a
        # SelfNode, so the def receiver decides the method context.
        #
        # PVIZ-142 (PASS-42): returns the visibility section state for the
        # node's following siblings. A bare `private`/`protected`/`public`
        # (no receiver, no arguments) switches the section for every later
        # sibling def until changed; `private def x` / `private :x` style
        # calls with arguments do not change the section. New class/module/
        # `class << self` scopes start public, and the state never leaks out
        # of the statement list it was set in.
        def walk_methods(node, owner_stack, visibility, out, singleton = false, dyn = []) 
            return visibility unless node 
            
            case AstHelpers.node_type(node) 
            when "ClassNode", "ModuleNode" 
                owner = declaration_owner_name(node, owner_stack) 
                body = AstHelpers.safe_call(node, :body) 
                walk_methods(body, owner ? owner_stack + [owner] : owner_stack, "public", out, false, dyn) 
                return visibility 
            when "SingletonClassNode" 
                # Only `class << self` re-targets defs to the enclosing owner's
                # singleton; `class << obj` defines methods on another object.
                expr = AstHelpers.safe_call(node, :expression) 
                return visibility unless AstHelpers.node_type?(expr, "SelfNode") && owner_stack.any? 
                
                walk_methods(AstHelpers.safe_call(node, :body), owner_stack, "public", out, true, dyn) 
                return visibility 
            when "DefNode" 
                context = def_context(node, owner_stack.last, singleton) 
                kind = context == "singleton" ? "singleton_method" : "instance_method" 
                out << method_hash(node, owner_stack.last, kind, visibility, context, owner_stack)
                return visibility 
            when "SingletonMethodNode" 
                out << method_hash(node, owner_stack.last, "singleton_method", visibility, "singleton", owner_stack)
                return visibility 
            when "AliasMethodNode" 
                new_name = AstHelpers.value_to_s(AstHelpers.safe_call(AstHelpers.safe_call(node, :new_name), :unescaped)) 
                record_dynamic_def(dyn, owner_stack.last, singleton, "alias", [new_name]) 
            when "CallNode" 
                call_name = AstHelpers.call_name(node) 
                child_visibility = visibility 
                if %w[private protected public].include?(call_name) && AstHelpers.safe_call(node, :receiver).nil? 
                    return call_name if visibility_section_call?(node) 
                    
                    apply_named_visibility(node, call_name, owner_stack.last, singleton, out) 
                    child_visibility = call_name 
                end 
                if DYNAMIC_DEFINERS.include?(call_name) && self_or_no_receiver?(node) 
                    record_dynamic_def(dyn, owner_stack.last, singleton, call_name, dynamic_def_names(node, call_name)) 
                end 
                if class_methods_block?(node, call_name, owner_stack, singleton)
                    walk_class_methods_block(node, owner_stack, out, dyn)
                    return visibility
                end
                AstHelpers.each_child(node) do |child| 
                    walk_methods(child, owner_stack, child_visibility, out, singleton, dyn) 
                end 
                return visibility 
            end 
            
            section = visibility 
            AstHelpers.each_child(node) do |child| 
                section = walk_methods(child, owner_stack, section, out, singleton, dyn) 
            end 
            visibility 
        end 
        
        # PVIZ-223 (PASS-83): ActiveSupport::Concern `class_methods do ... end`
        # (receiver-less, argument-less, with a literal block) in a
        # class/module body.
        def class_methods_block?(node, call_name, owner_stack, singleton)
            call_name == "class_methods" && !singleton && owner_stack.any? &&
                AstHelpers.safe_call(node, :receiver).nil? &&
                Array(AstHelpers.safe_call(AstHelpers.safe_call(node, :arguments), :arguments)).empty? &&
                AstHelpers.node_type?(AstHelpers.safe_call(node, :block), "BlockNode")
        end

        # The block body is module_eval'd into `<owner>::ClassMethods`
        # (created when absent), so its direct defs are instance methods of
        # that module -- not of the concern itself (before PASS-83 they were
        # recorded as `<owner>#m`). The block opens no cref: constant lookup
        # nesting stays the concern's. Visibility sections apply as usual.
        def walk_class_methods_block(node, owner_stack, out, dyn)
            block = AstHelpers.safe_call(node, :block)
            body = AstHelpers.safe_call(block, :body)
            stmts = if AstHelpers.node_type?(body, "StatementsNode")
                        Array(AstHelpers.safe_call(body, :body)).compact
                    else
                        [body].compact
                    end
            cm_owner = "#{owner_stack.last}::ClassMethods"
            section = "public"
            stmts.each do |stmt|
                if AstHelpers.node_type?(stmt, "DefNode") && AstHelpers.safe_call(stmt, :receiver).nil?
                    out << method_hash(stmt, cm_owner, "instance_method", section, "instance", owner_stack)
                elsif AstHelpers.node_type?(stmt, "CallNode") && %w[private protected public].include?(AstHelpers.call_name(stmt)) &&
                      AstHelpers.safe_call(stmt, :receiver).nil? && visibility_section_call?(stmt)
                    section = AstHelpers.call_name(stmt)
                else
                    walk_methods(stmt, owner_stack, "public", out, false, dyn)
                end
            end
        end

        # `private :a, "b"`: re-marks the named methods this scope (same owner,
        # same instance/singleton context) already defined. Names defined
        # later are not affected, as in Ruby.
        def apply_named_visibility(node, visibility, owner, singleton, out) 
            args = Array(AstHelpers.safe_call(AstHelpers.safe_call(node, :arguments), :arguments)) 
            names = args.filter_map do |arg| 
                next unless %w[SymbolNode StringNode].include?(AstHelpers.node_type(arg)) 
                
                AstHelpers.value_to_s(AstHelpers.safe_call(arg, :unescaped)) 
            end 
            return if names.empty? || owner.nil? 
            
            context = singleton ? "singleton" : "instance" 
            out.each do |m| 
                next unless m["owner"] == owner && m["owner_context"] == context && names.include?(m["name"]) 
                
                m["visibility"] = visibility 
            end 
        end 
        
        # Bare `private` / `protected` / `public`: no arguments and no block.
        def visibility_section_call?(node) 
            args = Array(AstHelpers.safe_call(AstHelpers.safe_call(node, :arguments), :arguments)) 
            args.empty? && AstHelpers.safe_call(node, :block).nil? 
        end 
        
        # "instance" | "singleton" | "foreign" (def on another object) |
        # "toplevel" (no lexical owner).
        def def_context(node, owner, singleton) 
            return "toplevel" unless owner 
            
            receiver = AstHelpers.safe_call(node, :receiver) 
            return(singleton ? "singleton" : "instance") if receiver.nil? 
            return "singleton" if AstHelpers.node_type?(receiver, "SelfNode") 
            
            name = AstHelpers.constant_name(receiver) 
            if name && (name == owner || name == owner.split("::").last) && 
               %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(receiver)) 
                return "singleton" 
            end 
            
            "foreign" 
        end 
        
        def self_or_no_receiver?(node) 
            receiver = AstHelpers.safe_call(node, :receiver) 
            receiver.nil? || AstHelpers.node_type?(receiver, "SelfNode") 
        end 
        
        # Literal symbol/string names only; nil marks a non-literal name.
        def dynamic_def_names(node, call_name) 
            args = Array(AstHelpers.safe_call(AstHelpers.safe_call(node, :arguments), :arguments)) 
            args = args.first(1) if %w[define_method define_singleton_method alias_method].include?(call_name) 
            names = args.map do |arg| 
                if %w[SymbolNode StringNode].include?(AstHelpers.node_type(arg)) 
                    AstHelpers.value_to_s(AstHelpers.safe_call(arg, :unescaped)) 
                end 
            end 
            names = [nil] if names.empty? 
            return names unless %w[attr_writer attr_accessor].include?(call_name) 
            
            writers = names.compact.map { |n| "#{n}=" } 
            call_name == "attr_writer" ? writers + names.select(&:nil?) : names + writers 
        end 
        
        def record_dynamic_def(dyn, owner, singleton, via, names) 
            return unless owner 
            
            context = singleton || via == "define_singleton_method" ? "singleton" : "instance" 
            names.each do |name| 
                dyn << { 
                    "owner" => owner, 
                    "name" => name, 
                    "context" => context, 
                    "via" => via, 
                    "dynamic_name" => name.nil? ? true : nil 
                }.compact 
            end 
        end 
        
        def declaration_owner_name(node, owner_stack) 
            raw = AstHelpers.constant_name(AstHelpers.safe_call(node, :constant_path)) 
            raw ||= AstHelpers.constant_name(AstHelpers.safe_call(node, :name)) 
            return nil unless raw 
            
            return raw if raw.include?("::") || owner_stack.empty? 
            
            "#{owner_stack.last}::#{raw}" 
        end 
        
        # PVIZ-223 (PASS-83): `owner_stack` is the lexical nesting AS WRITTEN
        # (`module A; class B` -> ["A", "A::B"]; `class A::B` -> ["A::B"]).
        def method_hash(node, owner, kind, visibility, context = nil, owner_stack = [])
            name = AstHelpers.value_to_s(AstHelpers.safe_call(node, :name)) 
            body = AstHelpers.safe_call(node, :body) 
            
            fq = if owner 
                    kind == "singleton_method" ? "#{owner}.#{name}" : "#{owner}##{name}" 
                else 
                    name 
                end 
                
            {
                "name" => name,
                "fq_name" => fq,
                "owner" => owner,
                "kind" => kind,
                "owner_context" => context,
                # PVIZ-143 (PASS-66): the constant a foreign `def Const.x`
                # is defined on, as written (AnalysisBuilder re-keys it when
                # the spelling resolves to exactly one declared owner).
                "def_receiver" => context == "foreign" ? CallExtractor.static_constant_path(AstHelpers.safe_call(node, :receiver)) : nil,
                # PVIZ-223 (PASS-83): Ruby's cref list for constant lookup
                # (`Module.nesting`), innermost first, and the def's own
                # `super` sites.
                "lexical_nesting" => owner_stack.empty? ? nil : owner_stack.reverse,
                "super_calls" => (sites = CallExtractor.extract_super_sites(body)).empty? ? nil : sites,
                "visibility" => visibility,
                "calls" => CallExtractor.extract_from_method_body(body, block_param: CallExtractor.block_param_name(AstHelpers.safe_call(node, :parameters), body),
                                                                  core_env: CoreTyping.local_env(body, AstHelpers.safe_call(node, :parameters))),
                "producer" => ProducerExtractor.extract_from_method_body(body, AstHelpers.safe_call(node, :parameters)),
                "receiver_binds" => (seq = ReceiverBindExtractor.extract_from_method_body(body)) + ReceiverBindExtractor.extract_flow(body, AstHelpers.safe_call(node, :parameters), seq),
                "returns" => ReceiverBindExtractor.return_identity(body, AstHelpers.safe_call(node, :parameters)),
                "loc" => AstHelpers.loc(node)
            }.compact
        end 
    end 
end