// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/main.go
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"go/parser"
	"go/token"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
)

func main() {
	reqBytes, err := io.ReadAll(bufio.NewReader(os.Stdin))
	if err != nil {
		writeFatal(fmt.Sprintf("read_stdin_error:%v", err))
		return
	}

	var req Request
	if err := json.Unmarshal(reqBytes, &req); err != nil {
		writeFatal(fmt.Sprintf("json_unmarshal_error:%v", err))
		return
	}

	resp := Response{
		Version: "goextract@v1",
		Results: map[string]*ParsedFile{},
	}

	// Deterministic: normalize + sort file list
	files := make([]string, 0, len(req.Files))
	for _, raw := range req.Files {
		p := strings.TrimSpace(raw)
		if p == "" {
			continue
		}
		files = append(files, p)
	}
	sort.Strings(files)

	for _, p := range files {
		abs, _ := filepath.Abs(p)
		resp.Results[abs] = parseOne(abs, req.IncludeDocs, req.IncludeImports, req.IncludeBuild)
	}

	if len(req.IndexPackages) > 0 {
		resp.Packages = map[string]*PkgIndex{}
		for _, pr := range req.IndexPackages {
			if pr.Key == "" {
				continue
			}
			resp.Packages[pr.Key] = indexPackageDir(pr.Dir)
		}
	}
	if req.ReportEnv {
		resp.Env = &HelperEnv{Goroot: runtime.GOROOT(), Goos: runtime.GOOS, Goarch: runtime.GOARCH}
	}

	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	_ = enc.Encode(resp)
}

func writeFatal(msg string) {
	out := map[string]any{
		"version": "goextract@v1",
		"fatal":   msg,
	}
	enc := json.NewEncoder(os.Stdout)
	enc.SetIndent("", "  ")
	_ = enc.Encode(out)
}

func parseOne(path string, includeDocs, includeImports, includeBuild bool) *ParsedFile {
	pf := &ParsedFile{ParseStatus: "ok"}

	src, err := os.ReadFile(path)
	if err != nil {
		pf.ParseStatus = "error"
		pf.ErrorSnippet = snip(err.Error())
		return pf
	}

	pf.LocCode = countLocCode(src)

	fset := token.NewFileSet()
	mode := parser.AllErrors
	if includeDocs {
		mode |= parser.ParseComments
	}

	file, err := parser.ParseFile(fset, path, src, mode)
	if err != nil {
		pf.ParseStatus = "error"
		pf.ErrorSnippet = snip(err.Error())
		// Still attempt partial extraction if file != nil
		if file == nil {
			return pf
		}
	}
	normalizeGenericCalls(file)

	if file.Name != nil {
		pf.Package = file.Name.Name
	}

	// Build tags (best effort: scan initial comments)
	if includeBuild {
		if br := scanBuildTags(src); br != nil {
			pf.Build = br
		}
	}

	// Imports
	if includeImports && file != nil {
		pf.Imports = extractImports(fset, file)
	}

	// Symbols
	if file != nil {
		syms, classes, functions, globals, exports := extractSymbols(fset, file, includeDocs)
		pf.Symbols = syms
		pf.Classes = classes
		pf.Functions = functions
		pf.Globals = globals
		pf.AllExports = exports
	}

	// Cross-package semantic evidence (PViz Pass 6).
	if file != nil {
		calls, constructs, typeRefs, embeds := extractSelectorEvidence(fset, file)
		pf.RefsCall = calls
		pf.RefsConstruct = constructs
		pf.RefsType = typeRefs
		pf.RefsEmbed = embeds
	}

	// Same-package embedding + interface declaration evidence (PVIZ-063).
	if file != nil {
		localEmbeds, ifaceMethods := extractEmbedsAndInterfaceMethods(fset, file)
		pf.EmbedsLocal = localEmbeds
		pf.InterfaceMethods = ifaceMethods
	}

	// Interface-satisfaction evidence (PVIZ-077).
	if file != nil {
		pf.MethodSigs, pf.TypeDecls, pf.IfaceAssertions = extractInterfaceSatisfactionEvidence(fset, file)
	}

	// Caller-function-identified call evidence (PViz Pass 8 / PVIZ-036).
	if file != nil {
		pf.Calls = extractCallEvidence(fset, file)
		pf.StringConsts = fileStringConsts(file)
		pf.ReceiverBinds, pf.LocalTypes = extractReceiverBinds(fset, file)
	}

	// Structurally-proven factory/producer evidence (PVIZ-067 / PASS-19).
	if file != nil {
		pf.ProducerHints = extractProducerHints(file)
	}

	// Static result / package-level variable types (PVIZ-200 / PASS-72).
	if file != nil {
		pf.FuncResults, pf.VarDecls = extractFuncResultsAndVars(fset, file)
	}

	return pf
}
