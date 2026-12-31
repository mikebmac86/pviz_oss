# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/rails_dsl_extractor.rb 
# frozen_string_literal: true 

module PVizRubyExtract 
    module RailsDslExtractor 
        module_function 
        
        ASSOCIATIONS = %w[belongs_to has_many has_one has_and_belongs_to_many].freeze 
        CALLBACKS = %w[ 
            before_action after_action around_action 
            before_save after_save before_create after_create 
            before_update after_update before_destroy after_destroy 
            before_commit after_commit 
        ].freeze 
        VALIDATIONS = %w[validates validate].freeze 
        SCOPES = %w[scope].freeze 
        ROUTES = %w[get post put patch delete resources resource root mount].freeze 
        # PVIZ-224 (PASS-83): further route-file calls -- `match` (with
        # `via:`), `draw(:name)` (loads config/routes/<name>.rb in place),
        # `concerns :a` (expands `concern :a do ... end` templates).
        ROUTE_FILE_CALLS = %w[match draw concerns].freeze
        JOB_MAILER = %w[perform_later perform_async deliver_later deliver_now].freeze 
        
        # PVIZ-224 (PASS-83): the Rails app a routes file belongs to.
        # `<prefix>config/routes.rb` is a routes file and
        # `<prefix>config/routes/<name>.rb` a drawn routes file; `<prefix>`
        # (the app root, "" = scan root) must hold an `app/` directory
        # unless it is the scan root (pre-PASS-83 rule), and a drawn file
        # needs its app's `config/routes.rb`. Returns nil for other files.
        def routes_file_info(rel_path, repo_root)
            m = %r{\A(?:(.+)/)?config/routes\.rb\z}.match(rel_path)
            d = m ? nil : %r{\A(?:(.+)/)?config/routes/([a-z0-9_]+(?:/[a-z0-9_]+)*)\.rb\z}.match(rel_path)
            hit = m || d
            return nil unless hit

            prefix = hit[1] ? "#{hit[1]}/" : ""
            unless prefix.empty?
                return nil unless repo_root && Dir.exist?(File.join(repo_root, prefix, "app"))
            end
            if d
                return nil unless repo_root && File.file?(File.join(repo_root, prefix, "config", "routes.rb"))
            end
            { "app_root" => prefix, "draw_file" => d ? d[2] : nil }
        end

        def extract(root, rel_path:, repo_root: nil)
            out = { 
                "associations" => [], 
                "callbacks" => [], 
                "validations" => [], 
                "scopes" => [], 
                "routes" => [], 
                "async_invocations" => [] 
            } 
            
            # PVIZ-209 (PASS-76): scope context of every routes.rb call.
            # PVIZ-224 (PASS-83): of every routes file of any app root, and
            # of drawn route files (relative to their `draw` call).
            info = routes_file_info(rel_path, repo_root)
            contexts = info ? route_contexts(root) : {}
            AstHelpers.walk(root) do |node| 
                next unless AstHelpers.node_type?(node, "CallNode") 
                
                name = AstHelpers.call_name(node) 
                next unless name 
                
                if ASSOCIATIONS.include?(name)
                    out["associations"] << dsl_item(node, "kind" => name, "name" => first_symbol_or_string(node)) 
                elsif CALLBACKS.include?(name) 
                    out["callbacks"] << dsl_item(node, "kind" => name, "name" => first_symbol_or_string(node)) 
                elsif VALIDATIONS.include?(name) 
                    out["validations"] << dsl_item(node, "kind" => name, "name" => first_symbol_or_string(node)) 
                elsif SCOPES.include?(name) 
                    out["scopes"] << dsl_item(node, "kind" => name, "name" => first_symbol_or_string(node)) 
                elsif info && (ROUTES.include?(name) || ROUTE_FILE_CALLS.include?(name))
                    ctx = contexts[node.object_id] || OPAQUE_CONTEXT
                    item = route_item(node, name, ctx)
                    # PVIZ-244 (PASS-93): the route belongs to an engine's
                    # route set (`<Engine>.routes.draw`), resolved in Python.
                    item["engine"] = ctx["engine"] if ctx["engine"]
                    item["app_root"] = info["app_root"] unless info["app_root"].empty?
                    item["draw_file"] = info["draw_file"] if info["draw_file"]
                    out["routes"] << item
                elsif name == "inflections"
                    record_inflections(node, out)
                elsif JOB_MAILER.include?(name) 
                    out["async_invocations"] << { 
                        "kind" => name, 
                        "receiver" => AstHelpers.receiver_name(AstHelpers.safe_call(node, :receiver)), 
                        "loc" => AstHelpers.loc(node) 
                    }.compact 
                end 
            end 
            
            # PVIZ-244 (PASS-93): `class X < Rails::Engine` declarations.
            engines = engine_declarations(root)
            out["engines"] = engines unless engines.empty?
            out.reject { |_k, v| v.empty? } 
        end 
        
        def dsl_item(node, base) 
            base.merge("loc" => AstHelpers.loc(node)).compact 
        end 
        
        ROOT_CONTEXT = { "module" => [], "controller" => nil, "opaque" => false, "scoped" => false }.freeze
        OPAQUE_CONTEXT = { "module" => [], "controller" => nil, "opaque" => true, "scoped" => true }.freeze
        # Blocks that neither change nor hide the controller of their routes.
        # PVIZ-224 (PASS-83): `shallow do` only changes paths.
        TRANSPARENT_BLOCKS = %w[constraints defaults shallow].freeze
        HASH_NODES = %w[KeywordHashNode HashNode].freeze
        LITERAL_NODES = %w[SymbolNode StringNode].freeze

        def route_item(node, name, ctx)
            args = AstHelpers.arguments_nodes(node)
            first = AstHelpers.string_literal(args[0])
            # `post "/webhooks/stripe" => "webhooks#stripe"`: the only argument is a hash whose first key is the
            # path. Without this the path was nil and the route was recorded at "/".
            if first.nil? && name != "mount" && HASH_NODES.include?(AstHelpers.node_type(args[0]))
                assoc = Array(AstHelpers.safe_call(args[0], :elements)).first
                key = AstHelpers.node_type?(assoc, "AssocNode") ? AstHelpers.safe_call(assoc, :key) : nil
                first = AstHelpers.string_literal(key) if key
            end
            opts = literal_options(args)
            item = {
                "kind" => name,
                "name" => first,
                "path" => first,
                # PVIZ-224 (PASS-83): the first argument is a Symbol.
                "name_symbol" => AstHelpers.node_type?(args[0], "SymbolNode") ? true : nil,
                "to" => route_to_value(name, args, opts),
                # PVIZ-224 (PASS-83): the enclosing `concern :x do` template.
                "concern" => ctx["concern"],
                # PVIZ-065 (PASS-66): the route sits inside a block other than
                # `routes.draw`. PVIZ-209 (PASS-76): scope_module (namespace /
                # scope module: path), scope_controller (enclosing controller /
                # resources / resource block) and scope_opaque (an enclosing
                # block or scope argument this extractor cannot model).
                "scoped" => ctx["scoped"] ? true : nil,
                "loc" => AstHelpers.loc(node)
            }
            if ctx["scoped"]
                item["scope_module"] = ctx["module"].join("/") unless ctx["module"].empty?
                item["scope_controller"] = ctx["controller"] if ctx["controller"]
                item["scope_opaque"] = ctx["opaque"] ? true : false
            end
            if name == "mount"
                # PVIZ-244 (PASS-93): `mount Blog::Engine, at: ..` /
                # `mount Blog::Engine => ".."` -- the mounted constant path.
                target = args[0]
                if HASH_NODES.include?(AstHelpers.node_type(target))
                    first = Array(AstHelpers.safe_call(target, :elements)).first
                    target = AstHelpers.node_type?(first, "AssocNode") ? AstHelpers.safe_call(first, :key) : nil
                end
                path = target && CallExtractor.static_constant_path(target)
                item["mount_target"] = path if path
                return item.compact
            end
            if %w[draw concerns].include?(name)
                # PVIZ-224 (PASS-83): literal names only.
                positional = args.reject { |a| HASH_NODES.include?(AstHelpers.node_type(a)) }
                names = positional.map { |a| LITERAL_NODES.include?(AstHelpers.node_type(a)) ? AstHelpers.string_literal(a) : nil }
                if names.empty? || !names.all? || positional.size != args.size
                    item["options_dynamic"] = true
                else
                    item["names"] = names
                end
                return item.compact
            end
            if opts && opts.key?("via")
                # PVIZ-224 (PASS-83): `match ..., via:` verbs.
                via = opts["via"].is_a?(String) ? [opts["via"]] : opts["via"]
                item["via"] = via.is_a?(Array) ? via : "dynamic"
            end
            if %w[resources resource].include?(name)
                spec = resource_spec(node)
                if spec
                    item.merge!(spec)
                    # PVIZ-224 (PASS-83): `concerns: [...]` expanded here.
                    if opts && opts.key?("concerns")
                        c = opts["concerns"].is_a?(String) ? [opts["concerns"]] : opts["concerns"]
                        item["concerns"] = c.is_a?(Array) ? c : "dynamic"
                    end
                else
                    item["options_dynamic"] = true
                end
            elsif opts
                %w[controller action].each { |k| item[k] = opts[k] if opts[k].is_a?(String) }
                item["options_dynamic"] = true if %w[to controller action].any? { |k| opts.key?(k) && !opts[k].is_a?(String) }
            else
                item["options_dynamic"] = true
            end
            item.compact
        end

        # PVIZ-209 (PASS-76): object_id of every CallNode -> its route scope
        # context { "module" => [segments], "controller" => spec | nil,
        # "opaque" => bool, "scoped" => bool }.
        def route_contexts(root)
            out = {}
            stack = [[root, ROOT_CONTEXT]]
            until stack.empty?
                node, ctx = stack.pop
                next unless node

                is_call = AstHelpers.node_type?(node, "CallNode")
                out[node.object_id] = ctx if is_call
                block = is_call ? AstHelpers.safe_call(node, :block) : nil
                children = node.respond_to?(:child_nodes) ? node.child_nodes.compact : []
                children.each do |child|
                    child_ctx = ctx
                    child_ctx = block_context(node, ctx) if block && child.equal?(block)
                    if %w[DefNode ClassNode ModuleNode LambdaNode].include?(AstHelpers.node_type(child))
                        child_ctx = ctx.merge("opaque" => true, "scoped" => true)
                    end
                    stack.push([child, child_ctx])
                end
            end
            out
        end

        def block_context(call, ctx)
            name = AstHelpers.call_name(call)
            # PVIZ-224 (PASS-83): only the application's route set
            # (`Rails.application.routes.draw` / `<X>::Application.routes.draw`)
            # names app controllers. PVIZ-244 (PASS-93): an engine's
            # (`Blog::Engine.routes.draw`) routes carry the engine's constant
            # path; Python credits them only for a declared, mounted engine,
            # in its isolated namespace (if any). Anything else is opaque.
            if name == "draw"
                return ctx if app_route_set?(call)

                engine = engine_route_set(call)
                return engine ? ctx.merge("engine" => engine) : ctx.merge("opaque" => true, "scoped" => true)
            end

            inner = ctx.merge("scoped" => true)
            opaque = inner.merge("opaque" => true)
            args = AstHelpers.arguments_nodes(call)
            opts = literal_options(args)
            positional = args.reject { |a| HASH_NODES.include?(AstHelpers.node_type(a)) }
            case name
            when "namespace"
                seg = positional.size == 1 ? AstHelpers.string_literal(positional[0]) : nil
                return opaque unless seg && opts

                mod = opts.key?("module") ? opts["module"] : seg
                return opaque unless mod.is_a?(String)

                inner.merge("module" => ctx["module"] + [mod], "controller" => nil)
            when "scope"
                return opaque unless opts

                mod = ctx["module"]
                ctrl = ctx["controller"]
                if opts.key?("module")
                    return opaque unless opts["module"].is_a?(String)

                    mod += [opts["module"]]
                end
                if opts.key?("controller")
                    return opaque unless opts["controller"].is_a?(String)

                    ctrl = { "kind" => "controller", "name" => opts["controller"] }
                end
                inner.merge("module" => mod, "controller" => ctrl)
            when "controller"
                n = positional.size == 1 ? AstHelpers.string_literal(positional[0]) : nil
                return opaque unless n && opts

                inner.merge("controller" => { "kind" => "controller", "name" => n })
            when "resources", "resource"
                spec = resource_spec(call)
                return opaque unless spec && spec["names"].size == 1

                mod = ctx["module"]
                mod += [spec["module_option"]] if spec["module_option"]
                inner.merge(
                    "module" => mod,
                    "controller" => { "kind" => name, "name" => spec["names"][0], "controller" => spec["controller"] }.compact
                )
            when "member", "collection"
                ctrl = ctx["controller"]
                # PVIZ-224 (PASS-83): in a concern template the resource is
                # supplied where the template is expanded.
                return inner if ctrl.nil? && ctx["concern"]
                return opaque unless ctrl && %w[resources resource].include?(ctrl["kind"])

                inner
            when "concern"
                # PVIZ-224 (PASS-83): a route template -- its routes are
                # relative to every place that expands it.
                n = positional.size == 1 ? AstHelpers.string_literal(positional[0]) : nil
                return opaque unless n && opts && opts.empty?

                inner.merge("module" => [], "controller" => nil, "concern" => n, "opaque" => false)
            else
                TRANSPARENT_BLOCKS.include?(name) ? inner : opaque
            end
        end

        # PVIZ-244 (PASS-93): `<Const>.routes.draw` on a static constant path
        # that is not an `Application` -> the path as written.
        def engine_route_set(call)
            recv = AstHelpers.safe_call(call, :receiver)
            return nil unless AstHelpers.node_type?(recv, "CallNode") && AstHelpers.call_name(recv) == "routes"

            owner = AstHelpers.safe_call(recv, :receiver)
            return nil unless %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(owner))

            path = CallExtractor.static_constant_path(owner)
            return nil if path.nil? || path.split("::").last == "Application"

            path
        end

        ENGINE_SUPERCLASSES = %w[Rails::Engine ::Rails::Engine].freeze

        # PVIZ-244 (PASS-93): every `class X < Rails::Engine` with its
        # direct-body `isolate_namespace` argument (constant path as written,
        # "<dynamic>" when not a constant, absent when none).
        def engine_declarations(root)
            out = []
            return out unless root

            stack = [[root, []]]
            until stack.empty?
                node, owners = stack.pop
                type = AstHelpers.node_type(node)
                child_owners = owners
                if %w[ClassNode ModuleNode].include?(type)
                    fq = DeclarationExtractor.declaration_name(node, owners)
                    child_owners = owners + [fq] if fq
                    sup = type == "ClassNode" ? AstHelpers.safe_call(node, :superclass) : nil
                    if fq && sup && ENGINE_SUPERCLASSES.include?(CallExtractor.static_constant_path(sup).to_s)
                        rec = { "owner" => fq, "line" => AstHelpers.start_line(node) }
                        body = AstHelpers.safe_call(node, :body)
                        stmts = AstHelpers.node_type?(body, "StatementsNode") ? Array(AstHelpers.safe_call(body, :body)) : []
                        stmts.each do |st|
                            next unless AstHelpers.node_type?(st, "CallNode") && AstHelpers.call_name(st) == "isolate_namespace"
                            next unless AstHelpers.safe_call(st, :receiver).nil?

                            arg = AstHelpers.arguments_nodes(st)[0]
                            rec["isolate"] = (arg && CallExtractor.static_constant_path(arg)) || "<dynamic>"
                        end
                        out << rec
                    end
                end
                AstHelpers.each_child(node) { |child| stack.push([child, child_owners]) }
            end
            out.sort_by { |r| [r["line"], r["owner"]] }
        end

        def app_route_set?(call)
            recv = AstHelpers.safe_call(call, :receiver)
            return false unless AstHelpers.node_type?(recv, "CallNode") && AstHelpers.call_name(recv) == "routes"

            owner = AstHelpers.safe_call(recv, :receiver)
            if AstHelpers.node_type?(owner, "CallNode") && AstHelpers.call_name(owner) == "application"
                return CallExtractor.static_constant_path(AstHelpers.safe_call(owner, :receiver)).to_s.sub(/\A::/, "") == "Rails"
            end
            CallExtractor.static_constant_path(owner).to_s.split("::").last == "Application"
        end

        # Symbol-keyed literal options: key -> String | [String] | nil |
        # true/false | :dynamic. String-keyed (hash-rocket route) pairs are
        # skipped; nil when a splat / non-literal key makes the options
        # unknown.
        def literal_options(args)
            opts = {}
            args.each do |arg|
                next unless HASH_NODES.include?(AstHelpers.node_type(arg))

                Array(AstHelpers.safe_call(arg, :elements)).each do |assoc|
                    return nil unless AstHelpers.node_type?(assoc, "AssocNode")

                    key = AstHelpers.safe_call(assoc, :key)
                    next if AstHelpers.node_type?(key, "StringNode")
                    return nil unless AstHelpers.node_type?(key, "SymbolNode")

                    opts[AstHelpers.string_literal(key)] = literal_value(AstHelpers.safe_call(assoc, :value))
                end
            end
            opts
        end

        def literal_value(node)
            case AstHelpers.node_type(node)
            when "SymbolNode", "StringNode" then AstHelpers.string_literal(node) || :dynamic
            when "ArrayNode"
                vals = Array(AstHelpers.safe_call(node, :elements)).map do |e|
                    LITERAL_NODES.include?(AstHelpers.node_type(e)) ? AstHelpers.string_literal(e) : nil
                end
                vals.all? ? vals : :dynamic
            when "NilNode" then nil
            when "TrueNode" then true
            when "FalseNode" then false
            else :dynamic
            end
        end

        # `resources :a, :b, only: [...], except: [...], controller: "x",
        # module: "y"` -> names + literal options; nil when any of these is
        # not literal.
        def resource_spec(call)
            args = AstHelpers.arguments_nodes(call)
            opts = literal_options(args)
            return nil unless opts

            positional = args.reject { |a| HASH_NODES.include?(AstHelpers.node_type(a)) }
            names = positional.map { |a| LITERAL_NODES.include?(AstHelpers.node_type(a)) ? AstHelpers.string_literal(a) : nil }
            return nil if names.empty? || !names.all?

            spec = { "names" => names }
            %w[only except].each do |k|
                next unless opts.key?(k)

                v = opts[k].is_a?(String) ? [opts[k]] : opts[k]
                return nil unless v.is_a?(Array)

                spec[k] = v
            end
            %w[controller module].each do |k|
                next unless opts.key?(k)
                return nil unless opts[k].is_a?(String)

                spec[k == "module" ? "module_option" : k] = opts[k]
            end
            spec
        end

        # PVIZ-209 (PASS-76): `ActiveSupport::Inflector.inflections do |i|
        # i.acronym "API" end` -> acronyms; any other inflection rule (or a
        # non-literal acronym) -> custom_rules.
        # PVIZ-244 (PASS-93): pluralization rules are kept in statement
        # order as `rules`: ["irregular", singular, plural],
        # ["uncountable", word], ["plural", source, replacement, flags]
        # (a regex literal's source as written and its flags, or a String
        # rule with flags "string"). `singular` / `human` rules do not
        # change pluralization and are ignored; anything else (`clear`,
        # non-literal arguments, an `inflections(:locale)` call) still sets
        # custom_rules.
        def record_inflections(node, out)
            recv = AstHelpers.safe_call(node, :receiver)
            return unless recv && CallExtractor.static_constant_path(recv).to_s.sub(/\A::/, "") == "ActiveSupport::Inflector"

            block = AstHelpers.safe_call(node, :block)
            return unless AstHelpers.node_type?(block, "BlockNode")

            infl = (out["inflections"] ||= {})
            AstHelpers.walk(block) do |n|
                next unless AstHelpers.node_type?(n, "CallNode")
                next unless AstHelpers.node_type?(AstHelpers.safe_call(n, :receiver), "LocalVariableReadNode")

                args = AstHelpers.arguments_nodes(n)
                value = args.size == 1 && AstHelpers.node_type?(args[0], "StringNode") ? AstHelpers.string_literal(args[0]) : nil
                rule = inflection_rule(AstHelpers.call_name(n), args)
                if AstHelpers.call_name(n) == "acronym" && value
                    (infl["acronyms"] ||= []) << value
                elsif rule == :ignored
                    next
                elsif rule
                    (infl["rules"] ||= []) << rule
                else
                    infl["custom_rules"] = true
                end
            end
        end

        def inflection_rule(name, args)
            strings = args.map { |a| AstHelpers.node_type?(a, "StringNode") ? AstHelpers.string_literal(a) : nil }
            case name
            when "singular", "human"
                :ignored
            when "irregular"
                args.size == 2 && strings.all? ? ["irregular", strings[0], strings[1]] : nil
            when "uncountable"
                words = []
                args.each do |a|
                    if AstHelpers.node_type?(a, "ArrayNode")
                        Array(AstHelpers.safe_call(a, :elements)).each do |e|
                            w = LITERAL_NODES.include?(AstHelpers.node_type(e)) ? AstHelpers.string_literal(e) : nil
                            return nil unless w

                            words << w
                        end
                    elsif LITERAL_NODES.include?(AstHelpers.node_type(a))
                        words << AstHelpers.string_literal(a)
                    else
                        return nil
                    end
                end
                words.empty? || !words.all? ? nil : ["uncountable", *words]
            when "plural"
                return nil unless args.size == 2 && strings[1]

                if AstHelpers.node_type?(args[0], "RegularExpressionNode")
                    src = AstHelpers.value_to_s(AstHelpers.safe_call(args[0], :content))
                    closing = AstHelpers.value_to_s(AstHelpers.safe_call(args[0], :closing)).to_s
                    src ? ["plural", src, strings[1], closing.sub(%r{\A/}, "")] : nil
                elsif strings[0]
                    ["plural", strings[0], strings[1], "string"]
                end
            end
        end

        def first_symbol_or_string(node)
            AstHelpers.string_literal(AstHelpers.first_argument(node)) 
        end 
        
        # `to: "c#a"`, hash-rocket `get "path" => "c#a"`, `root "c#a"`.
        def route_to_value(name, args, opts)
            return opts["to"] if opts && opts["to"].is_a?(String)

            args.each do |arg|
                next unless HASH_NODES.include?(AstHelpers.node_type(arg))

                Array(AstHelpers.safe_call(arg, :elements)).each do |assoc|
                    next unless AstHelpers.node_type?(assoc, "AssocNode")

                    key = AstHelpers.safe_call(assoc, :key)
                    val = AstHelpers.safe_call(assoc, :value)
                    next unless AstHelpers.node_type?(key, "StringNode") && AstHelpers.node_type?(val, "StringNode")

                    v = AstHelpers.string_literal(val)
                    return v if v&.include?("#")
                end
            end
            if name == "root" && AstHelpers.node_type?(args[0], "StringNode")
                v = AstHelpers.string_literal(args[0])
                return v if v&.include?("#")
            end
            nil
        end
    end 
end