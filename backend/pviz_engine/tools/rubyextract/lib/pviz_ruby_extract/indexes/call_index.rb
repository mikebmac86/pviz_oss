# SPDX-License-Identifier: AGPL-3.0-only
# backend/tools/rubyextract/lib/pviz_ruby_extract/indexes/call_index.rb
# frozen_string_literal: true

module PVizRubyExtract
    module Indexes
        module CallIndex
            module_function

            FILE_CALLER = "<file>"

            # +method_index+ is the already-built MethodIndex hash (passed from
            # AnalysisBuilder).  Passing it in avoids a redundant second traversal
            # of parsed_files.  Falls back to building it here if not supplied so
            # the method remains callable in isolation (tests, etc.).
            def build(parsed_files, method_index: nil)
                method_declared = (method_index || Indexes::MethodIndex.build(parsed_files))
                                  .fetch("declared", {})

                calls_by_method      = {}
                callers_by_candidate = {}
                dynamic_calls        = {}

                parsed_files.each do |rel, rec|
                    # PVIZ-180 (PASS-56): script-scope calls are indexed under
                    # the `<file>` caller (each entry keeps its own "file").
                    # Their "toplevel" context gives bare/self calls no owner
                    # candidates.
                    scopes = Array(rec["methods"]).map do |meth|
                        [meth["fq_name"] || meth["name"], meth["calls"], meth["owner_context"]]
                    end
                    scopes << [FILE_CALLER, rec["calls"], "toplevel"]

                    scopes.each do |caller, scope_calls, caller_context|
                        next if caller.to_s.empty?

                        Array(scope_calls).each do |call|
                            normalized = normalize_call(
                                call,
                                file:             rel,
                                caller:           caller,
                                method_declared:  method_declared,
                                caller_context:   caller_context
                            )

                            (calls_by_method[caller] ||= []) << normalized

                            if normalized["dynamic"]
                                (dynamic_calls[rel] ||= []) << normalized
                                next
                            end

                            Array(normalized["target_candidates"]).each do |target|
                                (callers_by_candidate[target] ||= []) << {
                                    "caller"     => caller,
                                    "file"       => rel,
                                    "line"       => normalized.dig("loc", "line"),
                                    "confidence" => normalized["confidence"],
                                    "reason"     => normalized["reason"]
                                }.compact
                            end
                        end
                    end
                end

                {
                    "calls_by_method"      => sort_hash_entry_arrays(calls_by_method),
                    "callers_by_candidate" => sort_hash_entry_arrays(callers_by_candidate),
                    "dynamic_calls"        => sort_hash_entry_arrays(dynamic_calls)
                }
            end

            def normalize_call(call, file:, caller:, method_declared:, caller_context: nil)
                receiver = call["receiver"]
                method   = call["method"]
                candidates, confidence, reason = candidates_for(receiver, method, caller, method_declared, call, caller_context)

                call.merge(
                    "file"              => file,
                    "caller"            => caller,
                    "target_candidates" => candidates,
                    "confidence"        => confidence,
                    "reason"            => reason
                ).compact
            end

            def candidates_for(receiver, method, caller, method_declared, call, caller_context = nil)
                return [[], 0.2, "dynamic_call"]        if call["dynamic"]
                return [[], 0.0, "missing_method_name"] if method.to_s.empty?

                # PVIZ-040 (PASS-39): `self` inside a rebinding block / nested
                # scope is not the caller's owner.
                if call["self_rebound"] && (receiver.nil? || receiver == "self")
                    return [[], 0.3, "self_rebound_scope_unresolved"]
                end

                receiver_kind = call["receiver_kind"]

                if receiver && receiver_kind == "constant"
                    singleton  = "#{receiver}.#{method}"
                    instance   = "#{receiver}##{method}"

                    # PVIZ-182 (PASS-76): `C.m` sends to C itself, so a declared
                    # singleton `C.m` is the only candidate. The spelled
                    # instance `C#m` is kept only when no singleton is
                    # declared (a module_function / `extend self` copy); the
                    # analyzer's exact ancestry pass decides whether such
                    # evidence exists and supersedes the candidate otherwise.
                    candidates = [singleton, instance].select { |c| method_declared.key?(c) }.first(1)
                    return [candidates, 0.75, "constant_receiver_method_match"] unless candidates.empty?

                    return [[singleton], 0.55, "constant_receiver_unverified"]
                end

                if receiver == "self"
                    owner = caller_owner(caller)
                    if owner
                        candidates = same_owner_candidates(owner, method, caller_context).select { |c| method_declared.key?(c) }
                        return [candidates, 0.8, "self_receiver_method_match"] unless candidates.empty?
                    end

                    return [[], 0.45, "self_receiver_unresolved"]
                end

                # PASS-42: a literal/expression receiver (`"a".upcase`, `1 + n`)
                # has no receiver name but a receiver_kind; it is not a bare call.
                if receiver.nil? && receiver_kind.nil?
                    owner = caller_owner(caller)
                    if owner
                        candidates = same_owner_candidates(owner, method, caller_context).select { |c| method_declared.key?(c) }
                        return [candidates, 0.8, "bare_same_owner_method_match"] unless candidates.empty?
                    end

                    return [[], 0.35, "bare_call_unresolved"]
                end

                if receiver_kind == "ivar"
                    return [[], 0.45, "ivar_receiver_type_unknown"]
                end

                if receiver_kind == "local"
                    return [[], 0.4, "local_receiver_type_unknown"]
                end

                if receiver_kind == "call_result"
                    return [[], 0.3, "chained_receiver_type_unknown"]
                end

                [[], 0.35, "receiver_unresolved"]
            end

            # PVIZ-040 (PASS-39): an instance method's `self` is an instance,
            # a singleton method's `self` is the owner itself. Payloads without
            # owner_context (pre-PASS-39) keep the historical both-forms lookup.
            def same_owner_candidates(owner, method, caller_context)
                case caller_context
                when "instance"  then ["#{owner}##{method}"]
                when "singleton" then ["#{owner}.#{method}"]
                when nil         then ["#{owner}##{method}", "#{owner}.#{method}"]
                else                  []
                end
            end

            def caller_owner(fq)
                s = fq.to_s
                return s.split("#", 2).first if s.include?("#")
                return s.split(".", 2).first if s.include?(".")

                nil
            end

            def sort_hash_entry_arrays(h)
                h.transform_values do |v|
                    Array(v).sort_by do |e|
                        [
                            e["file"].to_s,
                            e.dig("loc", "line").to_i,
                            e["caller"].to_s
                        ]
                    end
                end.sort.to_h
            end
        end
    end
end