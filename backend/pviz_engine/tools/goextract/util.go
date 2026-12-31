// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/util.go: part of package main (see main.go).
package main

import (
	"sort"
	"strings"
)

func sortSelectorRefs(refs []SelectorRef) {
	sort.Slice(refs, func(i, j int) bool {
		if refs[i].Qualifier != refs[j].Qualifier {
			return refs[i].Qualifier < refs[j].Qualifier
		}
		if refs[i].Name != refs[j].Name {
			return refs[i].Name < refs[j].Name
		}
		return refs[i].Line < refs[j].Line
	})
}

func keysSorted(m map[string]struct{}) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		if k == "" {
			continue
		}
		out = append(out, k)
	}
	sortStrings(out)
	return out
}

func sortStrings(a []string) {
	sort.Strings(a)
}

// countLocCode: non-empty, non-comment-ish lines.
// We keep this conservative and stable (no lexer). Matches your Python heuristic intent.
func countLocCode(src []byte) int {
	lines := strings.Split(string(src), "\n")
	inBlock := false
	loc := 0

	for _, raw := range lines {
		line := raw
		i := 0
		buf := make([]byte, 0, len(line))

		for i < len(line) {
			if inBlock {
				j := strings.Index(line[i:], "*/")
				if j == -1 {
					i = len(line)
					continue
				}
				inBlock = false
				i += j + 2
				continue
			}

			if strings.HasPrefix(line[i:], "/*") {
				inBlock = true
				i += 2
				continue
			}

			if strings.HasPrefix(line[i:], "//") {
				break
			}

			buf = append(buf, line[i])
			i++
		}

		if strings.TrimSpace(string(buf)) != "" {
			loc++
		}
	}
	return loc
}

// scanBuildTags: best-effort extraction of go:build and +build tags from leading comments.
func scanBuildTags(src []byte) *BuildRec {
	lines := strings.Split(string(src), "\n")
	br := &BuildRec{}
	i := 0

	// Only scan leading comment/header area; stop at first non-comment, non-blank line.
	for i < len(lines) {
		ln := strings.TrimSpace(lines[i])
		if ln == "" {
			i++
			continue
		}
		if strings.HasPrefix(ln, "//") {
			txt := strings.TrimSpace(strings.TrimPrefix(ln, "//"))
			if strings.HasPrefix(txt, "go:build ") {
				br.GoBuild = strings.TrimSpace(strings.TrimPrefix(txt, "go:build "))
			} else if strings.HasPrefix(txt, "+build ") {
				br.Plus = append(br.Plus, strings.TrimSpace(strings.TrimPrefix(txt, "+build ")))
			}
			i++
			continue
		}
		if strings.HasPrefix(ln, "/*") {
			// treat a leading block comment as header; scan its lines for build tags
			for {
				txt := strings.TrimSpace(ln)
				if strings.HasPrefix(txt, "/*") {
					txt = strings.TrimSpace(strings.TrimPrefix(txt, "/*"))
				}
				if strings.HasSuffix(txt, "*/") {
					txt = strings.TrimSpace(strings.TrimSuffix(txt, "*/"))
				}
				txt = strings.TrimSpace(strings.TrimPrefix(txt, "*"))
				if strings.HasPrefix(txt, "go:build ") {
					br.GoBuild = strings.TrimSpace(strings.TrimPrefix(txt, "go:build "))
				} else if strings.HasPrefix(txt, "+build ") {
					br.Plus = append(br.Plus, strings.TrimSpace(strings.TrimPrefix(txt, "+build ")))
				}

				if strings.Contains(ln, "*/") {
					i++
					break
				}
				i++
				if i >= len(lines) {
					break
				}
				ln = lines[i]
			}
			continue
		}

		// reached code
		break
	}

	if br.GoBuild == "" && len(br.Plus) == 0 {
		return nil
	}
	sort.Strings(br.Plus)
	return br
}

// ---------------------------------------------------------------------------
// PVIZ-079 (PASS-63): external package declaration index
// ---------------------------------------------------------------------------
