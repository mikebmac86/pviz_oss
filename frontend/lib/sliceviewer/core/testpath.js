// SPDX-License-Identifier: AGPL-3.0-only
// core/testpath.js - is this file a test (or test support)? The same rule as the slicer's (slicer/pviz_slicer/tools/_test_paths.py),
// so the viewer and the slicer agree on what a test file is. Fixtures count as test content here: "hide the tests"
// should also hide the data and helpers that only tests use.
//
// Directory markers are matched against "/" + the lower-cased, "/"-separated path, so a repository-root `tests/` is test
// content like a nested one; lookalikes ("contests/", "latest/", "attests/") never match. File-name conventions are
// matched against the last path segment only.

const TEST_MARKERS = [
  "/test/", "/tests/", ".test.", ".integrationtest.", ".stest.",
  "/spec/", "_spec.", ".spec.",
  "/commontest/", "/jvmtest/", "/androidtest/", "/iostest/", "/jstest/", "/nativetest/", "/desktoptest/", "/wasmjstest/",
  "/__tests__/",
];

// [prefix, suffix]: the name starts with the prefix, ends with the suffix and is longer than both together
const TEST_FILENAME_RULES = [
  ["", "_test.go"], ["test_", ".py"], ["", "_test.py"],
  ["", "_test.cc"], ["", "_test.cpp"], ["", "_test.cxx"], ["", "_test.c"], ["", "_unittest.cc"], ["", "_unittest.cpp"],
];

const FIXTURE_MARKERS = ["/fixture/", "/fixtures/", ".fixture.", "/componentfixtures/", "spec/fixtures/", "test/fixtures/"];

const anchored = (path) => {
  const p = String(path ?? "").replaceAll("\\", "/").toLowerCase();
  return p.startsWith("/") ? p : `/${p}`;
};

export function isTestFilename(path) {
  const name = anchored(path).split("/").pop();
  return TEST_FILENAME_RULES.some(([pre, suf]) => name.startsWith(pre) && name.endsWith(suf) && name.length > pre.length + suf.length);
}

/** A test file, or test support (a fixture). */
export function isTestPath(path) {
  const p = anchored(path);
  return TEST_MARKERS.some((m) => p.includes(m)) || isTestFilename(p) || FIXTURE_MARKERS.some((m) => p.includes(m));
}
