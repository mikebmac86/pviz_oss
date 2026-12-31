# SPDX-License-Identifier: AGPL-3.0-only
"""Build the Ruby test-framework API pack (accuracy overhaul L2 for Ruby test code).

    python dev/overhaul/build_ruby_test_pack.py OUT.json GEMS_DIR

GEMS_DIR holds unpacked gems (`gem fetch` + `tar`): rspec-core, rspec-expectations, rspec-mocks, minitest. For each
framework the pack lists the names its DSL and matchers define (`def` in the files that carry the user-facing API, not
the framework's internals) and the `roots`: the entry calls whose results (`expect(x)`, `allow(x)`) stay inside the
framework, so a chain after one (`expect(x).to eq(1)`) never reaches repository code. Names come from the gems'
sources; the roots are the documented entry points, listed here. Nothing here touches the network.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

DEF = re.compile(r"^\s*def\s+(?:self\.)?([a-zA-Z_]\w*[?!]?)", re.M)

FILES = {
    "rspec": {
        "rspec-core": ["lib/rspec/core/example_group.rb", "lib/rspec/core/hooks.rb", "lib/rspec/core/memoized_helpers.rb",
                       "lib/rspec/core/shared_example_group.rb", "lib/rspec/core/dsl.rb", "lib/rspec/core/shared_context.rb",
                       "lib/rspec/core/pending.rb"],
        "rspec-expectations": ["lib/rspec/matchers.rb", "lib/rspec/expectations/expectation_target.rb",
                               "lib/rspec/expectations/syntax.rb"],
        "rspec-mocks": ["lib/rspec/mocks/example_methods.rb", "lib/rspec/mocks/message_expectation.rb",
                        "lib/rspec/mocks/argument_matchers.rb", "lib/rspec/mocks/syntax.rb", "lib/rspec/mocks/targets.rb"],
    },
    "minitest": {
        "minitest": ["lib/minitest/assertions.rb", "lib/minitest/spec.rb", "lib/minitest/test.rb", "lib/minitest/mock.rb"],
    },
    # Rails test helpers: what a spec or test reaches without a receiver in a Rails application's tests
    "factory_bot": {
        "factory_bot": ["lib/factory_bot/syntax/methods.rb", "lib/factory_bot/syntax/default.rb", "lib/factory_bot/definition_proxy.rb"],
    },
    "capybara": {
        "capybara": ["lib/capybara/session.rb", "lib/capybara/dsl.rb", "lib/capybara/node/finders.rb", "lib/capybara/node/actions.rb",
                     "lib/capybara/node/matchers.rb", "lib/capybara/node/document_matchers.rb", "lib/capybara/node/base.rb",
                     "lib/capybara/node/element.rb", "lib/capybara/rspec/matchers.rb", "lib/capybara/rspec/features.rb"],
    },
    "rails_test": {
        "actionpack": ["lib/action_dispatch/testing/integration.rb", "lib/action_dispatch/testing/assertions/response.rb",
                       "lib/action_dispatch/testing/assertions/routing.rb", "lib/action_dispatch/testing/assertions.rb"],
    },
    "rspec_rails": {
        "rspec-rails": ["lib/rspec/rails/matchers/have_http_status.rb", "lib/rspec/rails/matchers/redirect_to.rb",
                        "lib/rspec/rails/matchers/render_template.rb", "lib/rspec/rails/matchers/routing_matchers.rb",
                        "lib/rspec/rails/matchers/be_a_new.rb", "lib/rspec/rails/matchers/be_valid.rb",
                        "lib/rspec/rails/matchers/have_enqueued_job.rb", "lib/rspec/rails/matchers/active_job.rb",
                        "lib/rspec/rails/matchers.rb", "lib/rspec/rails/example/request_example_group.rb",
                        "lib/rspec/rails/example/controller_example_group.rb"],
    },
}
ROOTS = {
    "factory_bot": [], "capybara": ["page"], "rails_test": ["response", "request", "cookies", "flash"], "rspec_rails": [],
    "rspec": ["expect", "allow", "expect_any_instance_of", "allow_any_instance_of", "is_expected", "should", "should_not",
              "have_received", "receive", "receive_messages", "receive_message_chain", "double", "instance_double",
              "class_double", "object_double", "spy", "instance_spy", "class_spy", "object_spy"],
    "minitest": ["_", "value", "expect"],
}
# Names the gems define by metaprogramming (so no `def` carries them): rspec-core's `define_example_group_method` /
# `define_example_method` aliases; minitest's `infect_an_assertion` (`must_*` / `wont_*` of every `assert_*` / `refute_*`).
EXTRA = {
    "rspec": ["describe", "context", "example_group", "fdescribe", "xdescribe", "fcontext", "xcontext", "it", "specify",
              "example", "fit", "fspecify", "fexample", "xit", "xspecify", "xexample", "focus", "skip", "pending",
              "scenario", "feature"],
    "minitest": [],
    # defined by loops over a name list (`%w[get post ..].each { |m| define_method m }`, the `*_list` / `*_pair` strategy variants)
    "factory_bot": ["build", "build_stubbed", "create", "attributes_for", "build_list", "create_list", "build_stubbed_list",
                    "attributes_for_list", "build_pair", "create_pair", "build_stubbed_pair", "attributes_for_pair", "generate",
                    "generate_list", "association", "sequence", "factory", "trait", "transient", "skip_create", "initialize_with",
                    "to_create", "callback", "define", "modify", "after", "before"],
    "capybara": [],
    "rails_test": ["get", "post", "patch", "put", "delete", "head", "options", "xhr", "follow_redirect!", "https!", "host!"],
    "rspec_rails": ["have_http_status", "render_template", "redirect_to", "route_to", "be_routable", "be_a_new", "be_valid",
                    "have_enqueued_job", "have_been_enqueued", "have_broadcasted_to"],
}
# The gems whose presence in the repository's manifests / lock makes a framework the repository's own (dependency_gate).
REQUIRES = {
    "rspec": {"ecosystem": "gem", "any": ["rspec", "rspec-core", "rspec-expectations", "rspec-mocks", "rspec-rails", "rspec-support"]},
    "minitest": {"ecosystem": "gem", "any": ["minitest", "rails", "railties", "activesupport", "minitest-spec-rails",
                                              "minitest-reporters", "mocha"]},
    "factory_bot": {"ecosystem": "gem", "any": ["factory_bot", "factory_bot_rails"]},
    "capybara": {"ecosystem": "gem", "any": ["capybara"]},
    "rails_test": {"ecosystem": "gem", "any": ["rails", "actionpack"]},
    "rspec_rails": {"ecosystem": "gem", "any": ["rspec-rails"]},
}
# Rails application code is not reachable by a spec's receiverless call (a spec does not include the controllers), so for these
# frameworks only names the test files themselves declare hide a pack name. Sinatra-style apps, whose DSL (`before`, `register`) a test
# calls inside the app's own blocks, are NOT relaxed: RSpec and Minitest names stay hidden by any declaration of the repository.
RELAXED = {"factory_bot", "capybara", "rails_test", "rspec_rails"}
CONSTANTS = {"rspec": ["RSpec"], "minitest": ["Minitest"], "factory_bot": ["FactoryBot"], "capybara": ["Capybara"], "rails_test": [],
             "rspec_rails": []}


def main(argv: list[str]) -> int:
    out, gems = Path(argv[1]), Path(argv[2])
    pack = {"schema": "ruby_test_pack@v1", "frameworks": {}}
    for fw, parts in FILES.items():
        names, sources = set(), []
        for gem, files in parts.items():
            d = next(iter(sorted(gems.glob(f"{gem}-[0-9]*"))), None)
            if d is None:
                raise SystemExit(f"{gem} not found under {gems}")
            sources.append({"gem": gem, "version": d.name[len(gem) + 1:]})
            for rel in files:
                p = d / rel
                if p.is_file():
                    names.update(DEF.findall(p.read_text(encoding="utf-8", errors="ignore")))
        names = {n for n in names if not n.startswith("_") or n == "_"}
        names.update(EXTRA[fw])
        if fw == "minitest":
            for n in list(names):
                for pre, post in (("assert_", "must_"), ("refute_", "wont_")):
                    if n.startswith(pre):
                        names.add(post + n[len(pre):])
                        names.add(post + re.sub(r"^includes$", "include", n[len(pre):]))
        pack["frameworks"][fw] = {"sources": sources, "names": sorted(names), "roots": sorted(ROOTS[fw]),
                                  "constants": CONSTANTS[fw], "requires": REQUIRES[fw]}
        if fw in RELAXED:
            pack["frameworks"][fw]["relaxed_declared"] = True
        if fw in RELAXED:
            pack["frameworks"][fw]["relaxed_declared"] = True
        print(fw, len(names), "names")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pack, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
