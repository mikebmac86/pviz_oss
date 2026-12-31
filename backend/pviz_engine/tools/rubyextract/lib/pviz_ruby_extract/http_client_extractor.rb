# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/http_client_extractor.rb
# frozen_string_literal: true

module PVizRubyExtract
    # REMEDIATION_PLAN Phase 7 (cross-talk clients): what an HTTP client call
    # says about its request, read from the source and never evaluated.
    #
    # `payload` is attached to a call record (`"http"`) when the call is named
    # like a request (`get`, `post`, .., `get_response`, `post_form`,
    # `request`, `execute`) or like the creation of a client (`new`, `start`)
    # and at least one of its arguments is readable:
    #
    #   args   the first positional arguments as URL text: a string literal;
    #          an interpolated string or a `+` concatenation with `{?}` for
    #          each piece that is not a literal; `URI("..")` / `URI.parse("..")`
    #          of one of those; `:sym` for a symbol. nil when not readable.
    #   kw     the `url:`, `method:`, `base_url:` keyword arguments, same text.
    #
    # A constant read (`BASE`, `Urls::ORDERS`, also inside `#{..}` and as an
    # operand of `+`) is the token `{const:<path as written>}` (Phase 7,
    # 2026-12-02); `string_consts` lists the file's constant assignments
    # (`BASE = "http://.."`) with the text of their value, so Python can read
    # the token through Ruby's lexical scopes.
    #
    # `owners` lists the classes / modules of a file that `include HTTParty`
    # as a direct statement of their body, with the literal of a direct
    # `base_uri ".."` statement. Whether a receiver IS a client is decided in
    # Python (analyzer/framework/ruby_crossruntime.py); nothing is resolved here.
    module HttpClientExtractor
        module_function

        REQUEST_CALLS = %w[
            get post put patch delete head options get_response post_form request execute new start
        ].freeze
        KEYWORDS = %w[url method base_url].freeze
        MAX_ARGS = 3
        MAX_TEXT = 400

        def payload(node, name)
            return nil unless REQUEST_CALLS.include?(name)

            arguments = AstHelpers.safe_call(AstHelpers.safe_call(node, :arguments), :arguments)
            return nil if arguments.nil? || arguments.empty?

            args = []
            kw = {}
            arguments.each do |arg|
                type = AstHelpers.node_type(arg)
                if %w[KeywordHashNode HashNode].include?(type)
                    Array(AstHelpers.safe_call(arg, :elements)).each do |el|
                        next unless AstHelpers.node_type?(el, "AssocNode")

                        key = AstHelpers.safe_call(el, :key)
                        next unless AstHelpers.node_type?(key, "SymbolNode")

                        k = AstHelpers.value_to_s(AstHelpers.safe_call(key, :unescaped))
                        next unless KEYWORDS.include?(k)

                        v = url_text(AstHelpers.safe_call(el, :value))
                        kw[k] = v if v
                    end
                elsif args.length < MAX_ARGS
                    args << url_text(arg)
                end
            end
            return nil if args.compact.empty? && kw.empty?

            { "args" => args, "kw" => kw.empty? ? nil : kw }.compact
        end

        # `ENV["X"]` / `ENV.fetch("X")` with a literal name: the name. nil otherwise.
        def env_name(node, name)
            return nil unless %w[[] fetch].include?(name)

            receiver = AstHelpers.safe_call(node, :receiver)
            return nil unless receiver && %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(receiver))
            return nil unless %w[ENV ::ENV].include?(AstHelpers.constant_name(receiver).to_s)

            first = Array(AstHelpers.safe_call(AstHelpers.safe_call(node, :arguments), :arguments)).first
            return nil unless AstHelpers.node_type?(first, "StringNode")

            AstHelpers.value_to_s(AstHelpers.safe_call(first, :unescaped))
        end

        def url_text(node, depth = 0)
            return nil if node.nil? || depth > 8

            text =
                case AstHelpers.node_type(node)
                when "StringNode"
                    AstHelpers.value_to_s(AstHelpers.safe_call(node, :unescaped))
                when "SymbolNode"
                    s = AstHelpers.value_to_s(AstHelpers.safe_call(node, :unescaped))
                    s ? ":#{s}" : nil
                when "InterpolatedStringNode"
                    Array(AstHelpers.safe_call(node, :parts)).map do |part|
                        if AstHelpers.node_type?(part, "StringNode")
                            AstHelpers.value_to_s(AstHelpers.safe_call(part, :unescaped)).to_s
                        else
                            embedded_constant(part) || "{?}"
                        end
                    end.join
                when "ConstantReadNode", "ConstantPathNode"
                    const_token(node)
                when "ParenthesesNode"
                    body = AstHelpers.safe_call(node, :body)
                    stmts = Array(AstHelpers.safe_call(body, :body))
                    stmts.length == 1 ? url_text(stmts.first, depth + 1) : nil
                when "CallNode"
                    call_text(node, depth)
                end
            text && text.length > MAX_TEXT ? text[0, MAX_TEXT] : text
        end

        def const_token(node)
            path = CallExtractor.static_constant_path(node)
            path ? "{const:#{path}}" : nil
        end

        # `#{BASE}`: the token of the constant; nil for any other embedded code
        def embedded_constant(part)
            return nil unless AstHelpers.node_type?(part, "EmbeddedStatementsNode")

            stmts = Array(AstHelpers.safe_call(AstHelpers.safe_call(part, :statements), :body))
            return nil unless stmts.length == 1 && %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(stmts.first))

            const_token(stmts.first)
        end

        # `Net::HTTP.start(host, port[, use_ssl: true]) { |http| .. }` (2026-12-02): the block parameter, the block's
        # lines and the host / port / scheme text; calls on that parameter inside the block are the instance's.
        def start_blocks(root)
            out = []
            walk = lambda do |node|
                return unless node
                if AstHelpers.node_type?(node, "CallNode") && AstHelpers.call_name(node) == "start"
                    recv = AstHelpers.safe_call(node, :receiver)
                    block = AstHelpers.safe_call(node, :block)
                    if recv && %w[Net::HTTP ::Net::HTTP].include?(AstHelpers.constant_name(recv).to_s) &&
                       AstHelpers.node_type?(block, "BlockNode")
                        params = AstHelpers.safe_call(AstHelpers.safe_call(AstHelpers.safe_call(block, :parameters), :parameters), :requireds)
                        param = Array(params).length == 1 ? AstHelpers.value_to_s(AstHelpers.safe_call(params.first, :name)) : nil
                        args = Array(AstHelpers.safe_call(AstHelpers.safe_call(node, :arguments), :arguments))
                        host = args[0] ? url_text(args[0]) : nil
                        port = args[1] && AstHelpers.node_type?(args[1], "IntegerNode") ? AstHelpers.safe_call(args[1], :value) : nil
                        ssl = args.any? do |a|
                            %w[KeywordHashNode HashNode].include?(AstHelpers.node_type(a)) &&
                                Array(AstHelpers.safe_call(a, :elements)).any? do |el|
                                    k = AstHelpers.safe_call(el, :key)
                                    AstHelpers.node_type?(k, "SymbolNode") && AstHelpers.value_to_s(AstHelpers.safe_call(k, :unescaped)) == "use_ssl" &&
                                        AstHelpers.node_type?(AstHelpers.safe_call(el, :value), "TrueNode")
                                end
                        end
                        loc = AstHelpers.safe_call(block, :location)
                        if param
                            out << { "param" => param, "host" => host, "port" => port, "ssl" => ssl,
                                     "start_line" => AstHelpers.safe_call(loc, :start_line),
                                     "end_line" => AstHelpers.safe_call(loc, :end_line) }.compact
                        end
                    end
                end
                (node.respond_to?(:child_nodes) ? node.child_nodes.compact : []).each { |c| walk.call(c) }
            end
            walk.call(root)
            out
        end

        # Constant assignments of a file, outside method bodies: [{owner, name, text}] with owner the lexical
        # module path ("" at the top level) and text the value's URL text (nil when it is not readable: a
        # constant bound to something else). `A::B = ..`, `X ||= ..` and the like are listed with nil text.
        def string_consts(root)
            out = []
            scan_consts(root, [], out) if root
            out
        end

        def scan_consts(node, stack, out)
            return unless node

            type = AstHelpers.node_type(node)
            if %w[ClassNode ModuleNode].include?(type)
                cpath = AstHelpers.safe_call(node, :constant_path)
                name = CallExtractor.static_constant_path(cpath) || AstHelpers.constant_name(cpath).to_s
                return if name.empty?

                path = name.start_with?("::") ? [name.sub(/\A::/, "")] : stack + [name]
                Array(node.child_nodes).compact.each { |child| scan_consts(child, path, out) }
                return
            end
            return if %w[DefNode SingletonClassNode].include?(type)

            case type
            when "ConstantWriteNode"
                name = AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))
                out << { "owner" => stack.join("::"), "name" => name,
                         "text" => url_text(AstHelpers.safe_call(node, :value)) } if name
            when "ConstantOrWriteNode", "ConstantAndWriteNode", "ConstantOperatorWriteNode"
                name = AstHelpers.value_to_s(AstHelpers.safe_call(node, :name))
                out << { "owner" => stack.join("::"), "name" => name, "text" => nil } if name
            end
            children = node.respond_to?(:child_nodes) ? node.child_nodes.compact : []
            children.each { |child| scan_consts(child, stack, out) }
        end

        # `URI("..")`, `URI.parse("..")`, `"a" + b`
        def call_text(node, depth)
            name = AstHelpers.call_name(node)
            receiver = AstHelpers.safe_call(node, :receiver)
            arguments = Array(AstHelpers.safe_call(AstHelpers.safe_call(node, :arguments), :arguments))
            if name == "+" && receiver && arguments.length == 1
                l = url_text(receiver, depth + 1)
                r = url_text(arguments.first, depth + 1)
                return nil if l.nil? && r.nil?

                return "#{l || '{?}'}#{r || '{?}'}"
            end
            uri_const = receiver && %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(receiver)) &&
                        %w[URI ::URI Addressable::URI].include?(AstHelpers.constant_name(receiver).to_s)
            if (name == "URI" && receiver.nil? && arguments.length == 1) || (uri_const && name == "parse" && arguments.length == 1)
                return url_text(arguments.first, depth + 1)
            end
            nil
        end

        def owners(root)
            out = []
            scan_owners(root, [], out)
            out
        end

        def scan_owners(node, stack, out)
            return unless node

            type = AstHelpers.node_type(node)
            if %w[ClassNode ModuleNode].include?(type)
                cpath = AstHelpers.safe_call(node, :constant_path)
                # `class ::Top` (root-anchored) restarts the nesting; constant_name drops the leading `::`
                name = CallExtractor.static_constant_path(cpath) || AstHelpers.constant_name(cpath).to_s
                unless name.empty?
                    path = name.start_with?("::") ? [name.sub(/\A::/, "")] : stack + [name]
                    rec = owner_record(node, path.join("::"))
                    out << rec if rec
                    Array(node.child_nodes).compact.each { |child| scan_owners(child, path, out) }
                    return
                end
            end
            return if type == "DefNode"

            children = node.respond_to?(:child_nodes) ? node.child_nodes.compact : []
            children.each { |child| scan_owners(child, stack, out) }
        end

        def owner_record(node, owner)
            body = AstHelpers.safe_call(node, :body)
            stmts = Array(AstHelpers.safe_call(body, :body))
            httparty = false
            base = nil
            base_seen = 0
            stmts.each do |st|
                next unless AstHelpers.node_type?(st, "CallNode") && AstHelpers.safe_call(st, :receiver).nil?

                name = AstHelpers.call_name(st)
                arguments = Array(AstHelpers.safe_call(AstHelpers.safe_call(st, :arguments), :arguments))
                if name == "include"
                    httparty ||= arguments.any? do |a|
                        %w[ConstantReadNode ConstantPathNode].include?(AstHelpers.node_type(a)) &&
                            %w[HTTParty ::HTTParty].include?(AstHelpers.constant_name(a).to_s)
                    end
                elsif name == "base_uri" && arguments.length == 1
                    base_seen += 1
                    base = url_text(arguments.first)
                end
            end
            return nil unless httparty

            {
                "owner" => owner,
                "httparty" => true,
                "base_uri" => base_seen == 1 ? base : nil,
                "base_uri_declared" => base_seen.positive? ? true : nil,
                "loc" => AstHelpers.loc(node)
            }.compact
        end
    end
end
