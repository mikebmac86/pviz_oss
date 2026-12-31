# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/declaration_extractor.rb
# frozen_string_literal: true

module PVizRubyExtract
    module DeclarationExtractor
        module_function

        def extract(root)
            out = []
            walk_declarations(root, [], out)
            out
        end

        def walk_declarations(node, namespace_stack, out)
            return unless node

            case AstHelpers.node_type(node)
            when "ClassNode"
                fq         = declaration_name(node, namespace_stack)
                superclass = AstHelpers.constant_name(AstHelpers.safe_call(node, :superclass))
                if fq
                    out << declaration_hash("class", fq, node, superclass: superclass)
                    walk_body(node, namespace_stack + [fq], out)
                    attach_mixins!(out, fq, node)
                    return
                end
            when "ModuleNode"
                fq = declaration_name(node, namespace_stack)
                if fq
                    out << declaration_hash("module", fq, node)
                    walk_body(node, namespace_stack + [fq], out)
                    attach_mixins!(out, fq, node)
                    return
                end
            when "ConstantWriteNode", "ConstantPathWriteNode"
                fq = constant_write_name(node, namespace_stack)
                if fq
                    out << {
                        "kind"    => "constant",
                        "name"    => fq.split("::").last,
                        "fq_name" => fq,
                        "owner"   => AstHelpers.owner_for(fq),
                        "loc"     => AstHelpers.loc(node)
                    }.compact
                end
            end

            AstHelpers.each_child(node) do |child|
                walk_declarations(child, namespace_stack, out)
            end
        end

        def walk_body(node, namespace_stack, out)
            body = AstHelpers.safe_call(node, :body)
            return unless body

            AstHelpers.each_child(body) do |child|
                walk_declarations(child, namespace_stack, out)
            end
        end

        def declaration_name(node, namespace_stack)
            raw = AstHelpers.constant_name(AstHelpers.safe_call(node, :constant_path))
            raw ||= AstHelpers.constant_name(AstHelpers.safe_call(node, :name))
            return nil unless raw

            qualify(raw, namespace_stack)
        end

        def constant_write_name(node, namespace_stack)
            raw = AstHelpers.constant_name(node)
            return nil unless raw

            qualify(raw, namespace_stack)
        end

        def qualify(name, namespace_stack)
            return name if name.include?("::")
            return name if namespace_stack.empty?

            "#{namespace_stack.last}::#{name}"
        end

        def declaration_hash(kind, fq, node, superclass: nil)
            {
                "kind"       => kind,
                "name"       => fq.split("::").last,
                "fq_name"    => fq,
                "owner"      => AstHelpers.owner_for(fq),
                "superclass" => superclass,
                "includes"   => [],
                "extends"    => [],
                "prepends"   => [],
                "loc"        => AstHelpers.loc(node)
            }.compact
        end

        def attach_mixins!(out, fq, node)
            decl = out.reverse.find { |d| d["fq_name"] == fq && %w[class module].include?(d["kind"]) }
            return unless decl

            body = AstHelpers.safe_call(node, :body)
            return unless body

            AstHelpers.walk(body) do |child|
                next unless AstHelpers.node_type?(child, "CallNode")

                name = AstHelpers.call_name(child)
                next unless %w[include extend prepend].include?(name)

                target = AstHelpers.constant_name(AstHelpers.first_argument(child))
                next unless target

                key = case name
                      when "include" then "includes"
                      when "extend"  then "extends"
                      when "prepend" then "prepends"
                      end

                decl[key] ||= []
                decl[key] << target
                decl[key].uniq!
            end
        end
    end
end