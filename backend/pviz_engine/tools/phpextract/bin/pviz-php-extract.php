<?php
// SPDX-License-Identifier: AGPL-3.0-only
// PViz PHP extractor (fork patch 0050, LANGUAGE-EXPANSION-01).
//
// usage: php pviz-php-extract.php --request REQUEST.json --out FACTS.json
//   REQUEST.json: {"repo_root": abs path, "files": [repo-relative .php paths], "options": {...}}
//   FACTS.json:   pviz.lang_facts@v1 (backend/pviz_engine/saas_analyzer/analyzer/structural)
//
// Safety: repository files are parsed, never included, required, evaluated or autoloaded; composer.json is
// read as JSON data only (PSR-4 prefixes); no Composer, no network, no repository code runs. The only code
// this process loads is this script and the pinned nikic/php-parser in ../vendor (installed in the trusted
// image build stage).
declare(strict_types=1);

use PhpParser\Error;
use PhpParser\ErrorHandler\Collecting;
use PhpParser\Node;
use PhpParser\Node\Expr;
use PhpParser\Node\Name;
use PhpParser\Node\Stmt;
use PhpParser\NodeTraverser;
use PhpParser\NodeVisitor\NameResolver;
use PhpParser\ParserFactory;
use PhpParser\PrettyPrinter\Standard as Printer;

require __DIR__ . '/../vendor/autoload.php';

// fork patch 0055: 1 MiB (was 4 MiB). php-parser needs up to several hundred times a file's size for dense
// literals: a legal 3.8 MB data file exhausted the default 640 MiB and took the whole PHP bucket down;
// the densest 1 MiB file parses within it. Larger files are generated / minified: reported as errors.
const MAX_FILE_BYTES = 1024 * 1024;
const HTTP_CALL = '/^(get|post|put|patch|delete|head|options|request|createRequest)(Async)?$/';
const FRAMEWORK_CALL = '/^(get|post|put|patch|delete|options|any|match|resource|apiResource|group|middleware|prefix|controller|name|bind|singleton|scoped|instance|alias|tag|extend|register|boot|add|addRoute|import|set|load|service|services)$/';

function main(array $argv): int
{
    $request = $out = null;
    for ($i = 1; $i + 1 < count($argv); $i += 2) {
        if ($argv[$i] === '--request') { $request = $argv[$i + 1]; }
        elseif ($argv[$i] === '--out') { $out = $argv[$i + 1]; }
    }
    if ($request === null || $out === null) {
        fwrite(STDERR, "usage: pviz-php-extract.php --request REQUEST.json --out FACTS.json\n");
        return 2;
    }
    $req = json_decode((string) file_get_contents($request), true, 64, JSON_THROW_ON_ERROR);
    $root = rtrim(realpath($req['repo_root']) ?: $req['repo_root'], '/');
    $x = new Extractor($root, array_values($req['files']));
    $x->run($out);
    return 0;
}

final class Extractor
{
    private \PhpParser\Parser $parser;
    private Printer $printer;
    /** @var array<string, array> per-file facts (compact; the AST is dropped after each file) */
    private array $facts = [];
    /** @var array<string, list<string>> declared class-like fq name -> files */
    private array $classFiles = [];
    /** @var array<string, string> declared function fq name -> file */
    private array $functionFiles = [];
    private array $psr4 = [];
    private int $dynamicCalls = 0;
    private int $parseErrors = 0;

    public function __construct(private string $root, private array $files)
    {
        $this->parser = (new ParserFactory())->createForNewestSupportedVersion();
        $this->printer = new Printer();
        $this->psr4 = $this->readPsr4();
    }

    /** composer.json autoload / autoload-dev psr-4 prefixes, read as data. */
    private function readPsr4(): array
    {
        $out = [];
        $path = $this->root . '/composer.json';
        if (!is_file($path) || filesize($path) > 1024 * 1024) { return $out; }
        $data = json_decode((string) file_get_contents($path), true);
        if (!is_array($data)) { return $out; }
        foreach (['autoload', 'autoload-dev'] as $section) {
            foreach ((array) ($data[$section]['psr-4'] ?? []) as $prefix => $dirs) {
                foreach ((array) $dirs as $dir) {
                    if (is_string($prefix) && is_string($dir)) {
                        $out[] = [trim($prefix, '\\'), trim($dir, '/')];
                    }
                }
            }
        }
        return $out;
    }

    public function run(string $out): void
    {
        foreach ($this->files as $rel) {
            $this->facts[$rel] = $this->extractFile($rel);
        }
        // second pass: import targets / references / class receivers that name repository declarations
        foreach ($this->facts as $rel => &$f) {
            if (($f['parse_status'] ?? '') === 'error') { continue; }
            foreach ($f['imports'] as &$imp) {
                $imp['target'] = $this->internal($imp['name'], $imp['kind'] === 'use_function');
            }
            unset($imp);
            foreach ($f['types'] as &$t) {
                foreach ($t['bases'] as &$b) {
                    $id = $b['name'];
                    if (isset($this->classFiles[$id])) { $b['id'] = $id; $b['status'] = 'RESOLVED'; }
                    elseif (class_exists($id, false) || interface_exists($id, false) || trait_exists($id, false)) {
                        $b['id'] = $id; $b['status'] = 'EXTERNAL';
                    } else { $b['id'] = null; $b['status'] = 'UNRESOLVED'; }
                }
                unset($b);
            }
            unset($t);
            $refs = [];
            foreach ($f['_refs'] as $name => $line) {
                if (isset($this->classFiles[$name])) { $refs[] = ['id' => $name, 'line' => $line]; }
            }
            $f['references'] = $refs;
            unset($f['_refs']);
            foreach ($f['calls'] as &$c) {
                if ($c['receiver_kind'] === 'function') {
                    $c['candidates'] = array_values(array_filter($c['candidates'], fn($n) => isset($this->functionFiles[$n])));
                    if (!$c['candidates'] && function_exists($c['_fname'])) { $c['external'] = $c['_fname']; }
                } elseif (in_array($c['receiver_kind'], ['class', 'typed', 'new'], true) && $c['receiver_type'] !== null
                          && !isset($this->classFiles[$c['receiver_type']])) {
                    // a type that is not declared in the repository (framework / vendor / builtin)
                    $c['external'] = $c['receiver_type'] . '::' . $c['name'];
                }
                unset($c['_fname']);
            }
            unset($c);
        }
        unset($f);
        $doc = [
            'schema' => 'pviz.lang_facts@v1',
            'language' => 'php',
            'helper' => ['name' => 'pviz-php-extract', 'version' => '1.0.0', 'php' => PHP_VERSION,
                         'php_parser' => \Composer\InstalledVersions::getPrettyVersion('nikic/php-parser')],
            'files' => $this->facts,
            'analysis' => [
                'mode' => 'syntax',            // PHP has no static semantic model: resolution is declaration-based
                'declared_classes' => count($this->classFiles),
                'declared_functions' => count($this->functionFiles),
                'composer_psr4_prefixes' => count($this->psr4),
                'dynamic_calls' => $this->dynamicCalls,
                'files_with_parse_errors' => $this->parseErrors,
            ],
        ];
        file_put_contents($out, json_encode($doc, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE
                                                   | JSON_THROW_ON_ERROR));
    }

    private function internal(string $name, bool $function): ?string
    {
        $name = ltrim($name, '\\');
        if ($function) { return isset($this->functionFiles[$name]) ? $name : null; }
        return isset($this->classFiles[$name]) ? $name : null;
    }

    private function extractFile(string $rel): array
    {
        $path = $this->root . '/' . $rel;
        $real = realpath($path);
        if ($real === false || !str_starts_with($real, $this->root . '/') || !is_file($real) || filesize($real) > MAX_FILE_BYTES) {
            return ['parse_status' => 'error', 'error' => 'unreadable, outside the repository or larger than the source size limit'];
        }
        $code = (string) file_get_contents($real);
        $errors = new Collecting();
        try {
            $ast = $this->parser->parse($code, $errors);
        } catch (Error $e) {
            $this->parseErrors++;
            return ['parse_status' => 'error', 'error' => substr($e->getMessage(), 0, 300)];
        }
        if ($ast === null) {
            $this->parseErrors++;
            return ['parse_status' => 'error', 'error' => 'no syntax tree'];
        }
        $tr = new NodeTraverser();
        $tr->addVisitor(new NameResolver(null, ['preserveOriginalNames' => true, 'replaceNodes' => true]));
        $ast = $tr->traverse($ast);
        $w = new FileWalker($this, $rel);
        $w->walk($ast);
        if ($errors->hasErrors()) { $this->parseErrors++; }
        $f = $w->facts;
        $f['parse_status'] = $errors->hasErrors() ? 'recovered' : 'ok';
        $f['error'] = $errors->hasErrors() ? substr($errors->getErrors()[0]->getMessage(), 0, 300) : null;
        foreach ($f['types'] as $t) { $this->declareClass($t['id'], $rel); }
        foreach ($f['methods'] as $m) {
            if ($m['owner'] === null) { $this->functionFiles[$m['id']] ??= $rel; }
        }
        return $f;
    }

    /** Duplicate declarations: the PSR-4 location (if any) comes first. */
    private function declareClass(string $id, string $rel): void
    {
        $this->classFiles[$id] ??= [];
        $this->classFiles[$id][] = $rel;
        if (count($this->classFiles[$id]) > 1) {
            usort($this->classFiles[$id], fn($a, $b) => (int) $this->psr4Match($id, $b) <=> (int) $this->psr4Match($id, $a));
        }
    }

    private function psr4Match(string $id, string $rel): bool
    {
        foreach ($this->psr4 as [$prefix, $dir]) {
            if ($prefix !== '' && !str_starts_with($id, $prefix . '\\')) { continue; }
            $tail = str_replace('\\', '/', $prefix === '' ? $id : substr($id, strlen($prefix) + 1));
            if ($rel === ($dir === '' ? '' : $dir . '/') . $tail . '.php') { return true; }
        }
        return false;
    }

    public function printer(): Printer { return $this->printer; }
    public function countDynamic(): void { $this->dynamicCalls++; }
}

final class FileWalker
{
    public array $facts = ['namespace' => null, 'imports' => [], 'types' => [], 'methods' => [], 'calls' => [], '_refs' => [],
                           'string_consts' => [], 'base_uris' => []];
    private ?string $owner = null;        // current class-like fq name
    private ?string $parentClass = null;  // its extends (classes only)
    private ?string $caller = null;       // current method / function id
    /** @var array<string, string> variable name -> class fq name known for it in the current function */
    private array $varTypes = [];
    /** accuracy overhaul (L4): variable -> [start, links] of the call chain it was last assigned (`$q = Page::query()->where(..)`) */
    private array $varChains = [];
    /** @var array<string, string> $this property name -> declared class fq name, per class */
    private array $propTypes = [];
    /** @var list<list<string>> enclosing framework group scopes (route groups), outermost first */
    private array $ctx = [];

    public function __construct(private Extractor $x, private string $rel) {}

    public function walk(array $nodes): void
    {
        foreach ($nodes as $n) { $this->node($n); }
    }

    private static function fq(?Node $n): ?string
    {
        if ($n instanceof Name) { return $n->toString(); }
        return null;
    }

    private function ref(?Node $type, int $line): void
    {
        if ($type instanceof Name) {
            $s = $type->toString();
            if (!in_array(strtolower($s), ['self', 'static', 'parent'], true)) { $this->facts['_refs'][$s] ??= $line; }
        } elseif ($type instanceof Node\NullableType) { $this->ref($type->type, $line); }
        elseif ($type instanceof Node\UnionType || $type instanceof Node\IntersectionType) {
            foreach ($type->types as $t) { $this->ref($t, $line); }
        }
    }

    /** a single class name from a type declaration (nullable allowed), else null */
    private function classOf(?Node $type): ?string
    {
        if ($type instanceof Node\NullableType) { $type = $type->type; }
        if ($type instanceof Name) {
            $s = $type->toString();
            return match (strtolower($s)) { 'self', 'static' => $this->owner, 'parent' => $this->parentClass, default => $s };
        }
        return null;
    }

    /** The declared return type of a method / function as a class: a class name (resolved), "static" (the receiver's own class), `self` /
     *  `parent` resolved, `?X` and `X|null` as X; a scalar, an array, `void`, or a union of classes: null. */
    private function returnClass(?Node $t): ?string
    {
        if ($t instanceof Node\UnionType) {
            $cls = [];
            foreach ($t->types as $part) {
                if ($part instanceof Node\Identifier && strtolower($part->toString()) === 'null') { continue; }
                $cls[] = $part;
            }
            if (count($cls) !== 1) { return null; }
            $t = $cls[0];
        }
        if ($t instanceof Node\NullableType) { $t = $t->type; }
        if (!$t instanceof Name) { return null; }
        $s = $t->toString();
        return match (strtolower($s)) { 'static' => 'static', 'self' => $this->owner, 'parent' => $this->parentClass, default => $s };
    }

    private function attrs(array $groups): array
    {
        $out = [];
        foreach ($groups as $g) {
            foreach ($g->attrs as $a) {
                $args = [];
                foreach (array_slice($a->args, 0, 8) as $arg) {
                    $args[] = substr($this->x->printer()->prettyPrint([$arg]), 0, 200);
                }
                $out[] = ['name' => $a->name->toString(), 'args' => $args, 'line' => $a->getStartLine()];
                $this->facts['_refs'][$a->name->toString()] ??= $a->getStartLine();
            }
        }
        return $out;
    }

    private function node(Node $n): void
    {
        if ($n instanceof Stmt\Namespace_) {
            $this->facts['namespace'] ??= $n->name?->toString();
            $this->walk($n->stmts ?? []);
            return;
        }
        if ($n instanceof Stmt\Use_ || $n instanceof Stmt\GroupUse) {
            $prefix = $n instanceof Stmt\GroupUse ? $n->prefix->toString() . '\\' : '';
            foreach ($n->uses as $u) {
                $type = $u->type !== Stmt\Use_::TYPE_UNKNOWN ? $u->type : $n->type;
                $kind = match ($type) { Stmt\Use_::TYPE_FUNCTION => 'use_function', Stmt\Use_::TYPE_CONSTANT => 'use_const', default => 'use' };
                $this->facts['imports'][] = ['name' => $prefix . $u->name->toString(), 'alias' => $u->alias?->toString(),
                                             'kind' => $kind, 'line' => $u->getStartLine(), 'target' => null];
            }
            return;
        }
        if ($n instanceof Stmt\ClassLike) {
            $this->classLike($n);
            return;
        }
        if ($n instanceof Stmt\Const_) {
            foreach ($n->consts as $k) {
                $this->stringConst($k->namespacedName?->toString() ?? $k->name->toString(), $k->value);
            }
            return;
        }
        if ($n instanceof Stmt\Expression && $n->expr instanceof Expr\FuncCall && $n->expr->name instanceof Name
            && strtolower(ltrim($n->expr->name->toString(), '\\')) === 'define' && count($n->expr->args) >= 2
            && $n->expr->args[0] instanceof Node\Arg && $n->expr->args[0]->value instanceof Node\Scalar\String_
            && $n->expr->args[1] instanceof Node\Arg) {
            $this->stringConst(ltrim($n->expr->args[0]->value->value, '\\'), $n->expr->args[1]->value);
        }
        if ($n instanceof Stmt\Function_) {
            $id = $n->namespacedName?->toString() ?? $n->name->toString();
            $this->facts['methods'][] = ['id' => $id, 'name' => $n->name->toString(), 'owner' => null, 'kind' => 'function',
                                         'line' => $n->getStartLine(), 'end_line' => $n->getEndLine(), 'static' => false,
                                         'visibility' => null, 'attributes' => $this->attrs($n->attrGroups),
                                         'return_type' => $this->returnClass($n->returnType)];
            // accuracy overhaul: what a Laravel-style helper returns when called without arguments (`setting()` -> its service)
            if ($n->stmts && ($na = $this->noArgsReturn($n->params, $n->stmts)) !== null) {
                $this->facts['methods'][array_key_last($this->facts['methods'])]['return_noargs'] = ['start' => $na[0], 'links' => $na[1]];
            }
            $this->body($id, $n->params, $n->stmts ?? []);
            return;
        }
        // file-level code (scripts, route files, templates): calls belong to the file body
        $this->expressions($n);
    }

    private function classLike(Stmt\ClassLike $n): void
    {
        $id = $n->namespacedName?->toString() ?? ($n->name?->toString() ?? '');
        if ($id === '') { return; }   // anonymous classes are walked as expressions
        $kind = match (true) {
            $n instanceof Stmt\Interface_ => 'interface', $n instanceof Stmt\Trait_ => 'trait',
            $n instanceof Stmt\Enum_ => 'enum', default => 'class',
        };
        $bases = [];
        $parent = null;
        if ($n instanceof Stmt\Class_ && $n->extends) {
            $parent = $n->extends->toString();
            $bases[] = ['name' => $parent, 'relation' => 'extends'];
        }
        if ($n instanceof Stmt\Interface_) {
            foreach ($n->extends as $e) { $bases[] = ['name' => $e->toString(), 'relation' => 'extends']; }
        }
        if ($n instanceof Stmt\Class_ || $n instanceof Stmt\Enum_) {
            foreach ($n->implements as $i) { $bases[] = ['name' => $i->toString(), 'relation' => 'implements']; }
        }
        foreach ($n->stmts as $s) {
            if ($s instanceof Stmt\TraitUse) {
                foreach ($s->traits as $t) { $bases[] = ['name' => $t->toString(), 'relation' => 'uses']; }
            }
        }
        foreach ($bases as $b) { $this->facts['_refs'][$b['name']] ??= $n->getStartLine(); }
        $this->facts['types'][] = ['id' => $id, 'name' => $n->name->toString(), 'kind' => $kind, 'line' => $n->getStartLine(),
                                   'end_line' => $n->getEndLine(), 'partial' => false, 'bases' => $bases,
                                   'attributes' => $this->attrs($n->attrGroups)];
        [$prevOwner, $prevParent, $prevProps] = [$this->owner, $this->parentClass, $this->propTypes];
        $this->owner = $id;
        $this->parentClass = $parent;
        $this->propTypes = [];
        foreach ($n->stmts as $s) {   // Phase 7: class constants, for URLs built from them
            if ($s instanceof Stmt\ClassConst) {
                foreach ($s->consts as $k) { $this->stringConst($id . '::' . $k->name->toString(), $k->value); }
            }
        }
        foreach ($n->stmts as $s) {   // typed properties (and promoted constructor parameters below)
            if ($s instanceof Stmt\Property && ($c = $this->classOf($s->type)) !== null) {
                foreach ($s->props as $p) { $this->propTypes[$p->name->toString()] = $c; }
            }
            if ($s instanceof Stmt\Property) { $this->ref($s->type, $s->getStartLine()); }
            if ($s instanceof Stmt\ClassMethod && $s->name->toLowerString() === '__construct') {
                foreach ($s->params as $p) {
                    if ($p->flags !== 0 && $p->var instanceof Expr\Variable && is_string($p->var->name)
                        && ($c = $this->classOf($p->type)) !== null) {
                        $this->propTypes[$p->var->name] = $c;
                    }
                }
            }
        }
        if ($this->propTypes) {   // typed properties, for `$this->prop` of a subclass (accuracy overhaul)
            $this->facts['types'][array_key_last($this->facts['types'])]['props'] = $this->propTypes;
        }
        foreach ($n->stmts as $s) {
            if ($s instanceof Stmt\ClassMethod) {
                $mid = $id . '::' . $s->name->toString();
                $vis = $s->isPrivate() ? 'private' : ($s->isProtected() ? 'protected' : 'public');
                $this->facts['methods'][] = ['id' => $mid, 'name' => $s->name->toString(), 'owner' => $id,
                                             'kind' => $s->name->toLowerString() === '__construct' ? 'constructor' : 'method',
                                             'line' => $s->getStartLine(), 'end_line' => $s->getEndLine(),
                                             'static' => $s->isStatic(), 'visibility' => $vis,
                                             'attributes' => $this->attrs($s->attrGroups),
                                             'return_type' => $this->returnClass($s->returnType)];
                if ($s->returnType === null && $s->stmts) {
                    // accuracy overhaul: no declared return type; `return $this;` everywhere is the own class, one `return <chain>` names it
                    $inf = $this->inferReturn($s->stmts);
                    $last = array_key_last($this->facts['methods']);
                    if ($inf === 'static') { $this->facts['methods'][$last]['return_type'] = 'static'; }
                    elseif (is_array($inf)) { $this->facts['methods'][$last]['return_chain'] = ['start' => $inf[0], 'links' => $inf[1]]; }
                }
                $this->ref($s->returnType, $s->getStartLine());
                $this->body($mid, $s->params, $s->stmts ?? []);
            } elseif ($s instanceof Stmt\ClassConst || $s instanceof Stmt\Property) {
                $this->expressions($s);   // initializers: file-level calls (none run at declaration time)
            }
        }
        [$this->owner, $this->parentClass, $this->propTypes] = [$prevOwner, $prevParent, $prevProps];
    }

    /** The return statements of a body, not those of a nested closure, function or class. */
    private function returnsOf(array $nodes, array &$out): void
    {
        foreach ($nodes as $n) {
            if (!$n instanceof Node || $n instanceof Expr\Closure || $n instanceof Expr\ArrowFunction || $n instanceof Stmt\Function_
                || $n instanceof Stmt\Class_ || $n instanceof Expr\New_) {
                continue;
            }
            if ($n instanceof Stmt\Return_) { $out[] = $n; continue; }
            foreach ($n->getSubNodeNames() as $sub) {
                $v = $n->$sub;
                $this->returnsOf(is_array($v) ? $v : [$v], $out);
            }
        }
    }

    /** The chain a function returns when called without arguments: its body opens with plain assignments `$v = <call chain>` (each variable
     *  once) and then `if (is_null($p)) { return $v; }` (or `$p === null`, or a chain instead of `$v`) on a parameter whose default is null:
     *  a call without arguments takes that branch. Null otherwise. */
    private function noArgsReturn(array $params, array $stmts): ?array
    {
        $nullable = [];
        foreach ($params as $p) {
            if ($p->var instanceof Expr\Variable && is_string($p->var->name) && $p->default instanceof Expr\ConstFetch
                && strtolower($p->default->name->toString()) === 'null') {
                $nullable[$p->var->name] = true;
            }
        }
        if (!$nullable) { return null; }
        $locals = [];
        foreach ($stmts as $s) {
            if ($s instanceof Stmt\Expression && $s->expr instanceof Expr\Assign && $s->expr->var instanceof Expr\Variable
                && is_string($s->expr->var->name)) {
                $v = $s->expr->var->name;
                if (isset($locals[$v]) || isset($nullable[$v])) { return null; }
                $e = $s->expr->expr;
                $locals[$v] = ($e instanceof Expr\MethodCall || $e instanceof Expr\StaticCall || $e instanceof Expr\FuncCall) ? $this->chainFrom($e) : null;
                continue;
            }
            if (!$s instanceof Stmt\If_ || $s->elseifs || $s->else || count($s->stmts) !== 1 || !$s->stmts[0] instanceof Stmt\Return_) {
                return null;
            }
            $c = $s->cond;
            $var = null;
            if ($c instanceof Expr\FuncCall && $c->name instanceof Name && strtolower($c->name->toString()) === 'is_null' && count($c->args) === 1
                && $c->args[0] instanceof Node\Arg) {
                $var = $c->args[0]->value;
            } elseif ($c instanceof Expr\BinaryOp\Identical) {
                $isNull = fn ($x) => $x instanceof Expr\ConstFetch && strtolower($x->name->toString()) === 'null';
                $var = $isNull($c->right) ? $c->left : ($isNull($c->left) ? $c->right : null);
            }
            if (!$var instanceof Expr\Variable || !is_string($var->name) || !isset($nullable[$var->name])) { return null; }
            $r = $s->stmts[0]->expr;
            if ($r instanceof Expr\Variable && is_string($r->name)) { return $locals[$r->name] ?? null; }
            if ($r instanceof Expr\MethodCall || $r instanceof Expr\StaticCall || $r instanceof Expr\FuncCall) { return $this->chainFrom($r); }
            return null;
        }
        return null;
    }

    /** 'static' when every return is `$this`;[start, links] when the only return is a call chain rooted at `$this`, `$this->prop`,
     *  a class, a function or `new X` (not a local variable: what it holds depends on the path); null otherwise. */
    private function inferReturn(array $stmts)
    {
        $rets = [];
        $this->returnsOf($stmts, $rets);
        if (!$rets) { return null; }
        $isThis = fn ($e) => $e instanceof Expr\Variable && $e->name === 'this';
        if (count(array_filter($rets, fn ($r) => $r->expr !== null && $isThis($r->expr))) === count($rets)) { return 'static'; }
        if (count($rets) !== 1 || !($rets[0]->expr instanceof Expr\MethodCall || $rets[0]->expr instanceof Expr\StaticCall)) { return null; }
        $root = $rets[0]->expr;
        while ($root instanceof Expr\MethodCall || $root instanceof Expr\NullsafeMethodCall) { $root = $root->var; }
        if ($root instanceof Expr\Variable && !$isThis($root)) { return null; }
        return $this->chainFrom($rets[0]->expr);
    }

    private function body(string $id, array $params, array $stmts): void
    {
        [$prevCaller, $prevVars] = [$this->caller, $this->varTypes];
        $this->caller = $id;
        $this->varTypes = [];
        foreach ($params as $p) {
            $this->ref($p->type, $p->getStartLine());
            if ($p->var instanceof Expr\Variable && is_string($p->var->name) && ($c = $this->classOf($p->type)) !== null) {
                $this->varTypes[$p->var->name] = $c;
            }
        }
        $prevChains = $this->varChains;
        $this->varChains = [];
        foreach ($stmts as $s) { $this->expressions($s); }
        $this->varChains = $prevChains;
        [$this->caller, $this->varTypes] = [$prevCaller, $prevVars];
    }

    /** Every call / instantiation below $root in source order; nested functions and classes keep their own scope. */
    private function expressions(Node $root): void
    {
        $stack = [$root];
        while ($stack) {
            $n = array_pop($stack);
            if ($n instanceof Stmt\Function_ || $n instanceof Stmt\ClassLike && $n->name !== null) {
                $this->node($n);
                continue;
            }
            if (($g = $this->groupClosure($n)) !== null) {   // route group: its body is walked inside its scope
                [$closure, $rest] = $g;
                $this->visit($n);
                foreach ($rest as $r) { $this->expressions($r); }
                $this->ctx[] = $this->groupLabels($n);
                $body = $closure instanceof Expr\ArrowFunction ? [$closure->expr] : $closure->stmts;
                foreach ($body as $s) { $this->expressions($s); }
                array_pop($this->ctx);
                continue;
            }
            if ($n instanceof Expr\Closure || $n instanceof Expr\ArrowFunction) {
                // accuracy overhaul: a closure's typed parameters (`function (Blueprint $table)`) type its body; a closure sees only
                // the variables it `use`s, an arrow function all of the enclosing ones
                [$prevVars, $prevChains] = [$this->varTypes, $this->varChains];
                if ($n instanceof Expr\Closure) {
                    $keep = [];
                    foreach ($n->uses as $u) {
                        if (is_string($u->var->name) && isset($prevVars[$u->var->name])) { $keep[$u->var->name] = $prevVars[$u->var->name]; }
                    }
                    $this->varTypes = $keep;
                    $this->varChains = [];
                }
                foreach ($n->params as $p) {
                    if (!$p->var instanceof Expr\Variable || !is_string($p->var->name)) { continue; }
                    unset($this->varTypes[$p->var->name], $this->varChains[$p->var->name]);
                    if (($c = $this->classOf($p->type)) !== null) { $this->varTypes[$p->var->name] = $c; }
                }
                $body = $n instanceof Expr\ArrowFunction ? [$n->expr] : $n->stmts;
                foreach ($body as $s) { $this->expressions($s); }
                [$this->varTypes, $this->varChains] = [$prevVars, $prevChains];
                continue;
            }
            $this->visit($n);
            $children = [];
            foreach ($n->getSubNodeNames() as $name) {
                $v = $n->$name;
                if ($v instanceof Node) { $children[] = $v; }
                elseif (is_array($v)) { foreach ($v as $c) { if ($c instanceof Node) { $children[] = $c; } } }
            }
            for ($i = count($children) - 1; $i >= 0; $i--) { $stack[] = $children[$i]; }
        }
    }

    /** The start and the calls of a call chain, root first: `Page::query()->where()` -> ["static:<Page>", ["query", "where"]]; a chain that
     *  starts on a variable assigned a chain continues that chain; null for any other start. */
    private function chainFrom(Expr $e): ?array
    {
        $links = [];
        while (($e instanceof Expr\MethodCall || $e instanceof Expr\NullsafeMethodCall) && count($links) < 16) {
            if (!$e->name instanceof Node\Identifier) { return null; }
            // `app()->make(X::class)`: the container's answer is an X (the model checks that `app` is not the repository's function)
            if (in_array(strtolower($e->name->toString()), ['make', 'makewith'], true) && $e->var instanceof Expr\FuncCall
                && !$e->var->args && ($fn = $this->containerFunction($e->var)) !== null && ($x = $this->classArg($e->args)) !== null) {
                return ['container:' . $fn . '=' . $x, array_reverse($links)];
            }
            $links[] = $e->name->toString();
            $e = $e->var;
        }
        // `app(X::class)` / `resolve(X::class)`; `app('name')` answers anything: no chain
        if ($e instanceof Expr\FuncCall && $e->args && ($fn = $this->containerFunction($e)) !== null) {
            $x = $this->classArg($e->args);
            return $x === null ? null : ['container:' . $fn . '=' . $x, array_reverse($links)];
        }
        // `$this->a->b->c()`: typed properties through the classes of the path (the model follows them)
        $path = [];
        $p = $e;
        while (($p instanceof Expr\PropertyFetch || $p instanceof Expr\NullsafePropertyFetch) && $p->name instanceof Node\Identifier
            && count($path) < 6) {
            array_unshift($path, $p->name->toString());
            $p = $p->var;
        }
        if (count($path) > 1 && $p instanceof Expr\Variable && $p->name === 'this' && $this->owner !== null) {
            return ['prop:' . $this->owner . '->' . implode('->', $path), array_reverse($links)];
        }
        if ($e instanceof Expr\StaticCall && $e->class instanceof Name && $e->name instanceof Node\Identifier) {
            $cls = match (strtolower($e->class->getAttribute('originalName')?->toString() ?? $e->class->toString())) {
                'self', 'static' => $this->owner, 'parent' => $this->parentClass, default => ltrim($e->class->toString(), '\\'),
            };
            if ($cls === null) { return null; }
            $links[] = $e->name->toString();
            return ['static:' . $cls, array_reverse($links)];
        }
        if ($e instanceof Expr\Variable && is_string($e->name) && isset($this->varChains[$e->name])) {
            [$start, $prev] = $this->varChains[$e->name];
            return [$start, array_merge($prev, array_reverse($links))];
        }
        // a root whose class is known: `$this->a()->b()`, `$typed->a()->b()`, `$this->prop->a()->b()`, `(new Foo)->a()->b()`
        $cls = null;
        if ($e instanceof Expr\Variable && $e->name === 'this') {
            $cls = $this->owner;
        } elseif ($e instanceof Expr\Variable && is_string($e->name)) {
            $cls = $this->varTypes[$e->name] ?? null;
        } elseif (($e instanceof Expr\PropertyFetch || $e instanceof Expr\NullsafePropertyFetch)
            && $e->var instanceof Expr\Variable && $e->var->name === 'this' && $e->name instanceof Node\Identifier) {
            $cls = $this->propTypes[$e->name->toString()] ?? null;
        } elseif ($e instanceof Expr\New_ && $e->class instanceof Name) {
            $cls = $this->classOf($e->class);
        }
        if ($cls !== null) {
            return ['type:' . $cls, array_reverse($links)];
        }
        // `$this->prop` whose type this class does not declare: a base class (or trait) of the repository may; the model looks it up
        if (($e instanceof Expr\PropertyFetch || $e instanceof Expr\NullsafePropertyFetch) && $this->owner !== null
            && $e->var instanceof Expr\Variable && $e->var->name === 'this' && $e->name instanceof Node\Identifier) {
            return ['prop:' . $this->owner . '->' . $e->name->toString(), array_reverse($links)];
        }
        // a call of a function: `user()->roles()->first()`; the candidates are the namespaced and the global name
        if ($e instanceof Expr\FuncCall && $e->name instanceof Name) {
            $ns = $e->name->getAttribute('namespacedName');
            $plain = $e->name->getAttribute('originalName')?->toString() ?? $e->name->toString();
            $cands = array_values(array_unique(array_filter([$ns instanceof Name ? $ns->toString() : null, $plain])));
            if (!$e->args) { $cands[] = '#0'; }   // called without arguments (`setting()`); not a name, so name checks pass over it
            return ['func:' . implode('|', $cands), array_reverse($links)];
        }
        return null;
    }

    /** `$this->a` / `$this->a->b` (a property path on `$this`). */
    private function rootedAtThis(Expr $e): bool
    {
        $depth = 0;
        while (($e instanceof Expr\PropertyFetch || $e instanceof Expr\NullsafePropertyFetch) && $e->name instanceof Node\Identifier) {
            $e = $e->var;
            $depth++;
        }
        return $depth > 0 && $e instanceof Expr\Variable && $e->name === 'this';
    }

    /** The candidates of `app` / `resolve`(namespaced and global name, `|`-joined) when the call is one of them; null otherwise. */
    private function containerFunction(Expr\FuncCall $f): ?string
    {
        if (!$f->name instanceof Name) { return null; }
        $plain = $f->name->getAttribute('originalName')?->toString() ?? $f->name->toString();
        if (!in_array(strtolower(ltrim($plain, '\\')), ['app', 'resolve'], true)) { return null; }
        $ns = $f->name->getAttribute('namespacedName');
        return implode('|', array_values(array_unique(array_filter([$ns instanceof Name ? $ns->toString() : null, $plain]))));
    }

    /** X of a first argument `X::class`; null otherwise. */
    private function classArg(array $args): ?string
    {
        $a = $args[0] ?? null;
        if (!$a instanceof Node\Arg || !$a->value instanceof Expr\ClassConstFetch || !$a->value->class instanceof Name
            || !$a->value->name instanceof Node\Identifier || strtolower($a->value->name->toString()) !== 'class') {
            return null;
        }
        return $this->classOf($a->value->class);
    }

    private function receiverOf(Expr $var): array
    {
        if ($var instanceof Expr\Variable && $var->name === 'this') { return ['this', $this->owner, '$this']; }
        if ($var instanceof Expr\Variable && is_string($var->name)) {
            $t = $this->varTypes[$var->name] ?? null;
            return [$t !== null ? 'typed' : 'variable', $t, '$' . $var->name];
        }
        if (($var instanceof Expr\PropertyFetch || $var instanceof Expr\NullsafePropertyFetch)
            && $var->var instanceof Expr\Variable && $var->var->name === 'this' && $var->name instanceof Node\Identifier) {
            $t = $this->propTypes[$var->name->toString()] ?? null;
            return [$t !== null ? 'typed' : 'expression', $t, '$this->' . $var->name->toString()];
        }
        if ($var instanceof Expr\New_ && $var->class instanceof Name) {
            return ['new', $this->classOf($var->class), null];
        }
        return ['expression', null, null];
    }

    private function call(array $c): void
    {
        if ($this->ctx) { $c['context'] = array_slice(array_merge(...$this->ctx), 0, 8); }
        $this->facts['calls'][] = $c + ['caller' => $this->caller, 'receiver' => null, 'receiver_type' => null, 'target' => null,
                                        'external' => null, 'candidates' => [], 'hint' => null];
    }

    /** A literal argument value: string, list of strings, or X::class (fully qualified); else null. */
    private function literal(?Node $e): ?string
    {
        if ($e instanceof Node\Arg) { $e = $e->value; }
        if ($e instanceof Node\Scalar\String_) { return $e->value; }
        if ($e instanceof Expr\ClassConstFetch && $e->class instanceof Name && $e->name instanceof Node\Identifier
            && $e->name->toLowerString() === 'class') { return $e->class->toString(); }
        if ($e instanceof Expr\Array_) {
            $vals = [];
            foreach ($e->items as $it) {
                if ($it === null) { continue; }
                $v = $this->literal($it->value);
                if ($v === null) { return null; }
                $vals[] = $v;
            }
            return implode(',', $vals);
        }
        return null;
    }

    /** Scope labels of a route-group call: its chain's prefix / middleware / name / controller / domain
     *  calls, or Route::group(['prefix' => ...], fn) array keys. Non-literal values are "?". */
    private function groupLabels(Expr $call): array
    {
        $labels = [];
        $keys = ['prefix', 'middleware', 'name', 'as', 'controller', 'domain', 'namespace'];
        if ($call instanceof Expr\StaticCall && count($call->args) >= 2 && $call->args[0] instanceof Node\Arg
            && $call->args[0]->value instanceof Expr\Array_) {
            foreach ($call->args[0]->value->items as $it) {
                $k = $it?->key instanceof Node\Scalar\String_ ? $it->key->value : null;
                if ($k !== null && in_array($k, $keys, true)) { $labels[] = $k . ':' . ($this->literal($it->value) ?? '?'); }
            }
        }
        $chain = [];
        for ($e = $call instanceof Expr\MethodCall ? $call->var : null; $e !== null; ) {
            if (($e instanceof Expr\MethodCall || $e instanceof Expr\StaticCall) && $e->name instanceof Node\Identifier) {
                $n = $e->name->toString();
                if (in_array($n, $keys, true)) { $chain[] = $n . ':' . ($this->literal($e->args[0] ?? null) ?? '?'); }
                $e = $e instanceof Expr\MethodCall ? $e->var : null;
            } else { break; }
        }
        return array_merge($labels, array_reverse($chain));
    }

    /** `...->group(fn)` / `Route::group([...], fn)`: [the closure, the non-closure children] or null. */
    private function groupClosure(Node $n): ?array
    {
        if (!(($n instanceof Expr\MethodCall || $n instanceof Expr\StaticCall) && $n->name instanceof Node\Identifier
              && $n->name->toLowerString() === 'group' && $n->args)) { return null; }
        $last = end($n->args);
        if (!$last instanceof Node\Arg || !($last->value instanceof Expr\Closure || $last->value instanceof Expr\ArrowFunction)) {
            return null;
        }
        $rest = [];
        if ($n instanceof Expr\MethodCall) { $rest[] = $n->var; }
        foreach (array_slice($n->args, 0, -1) as $a) { $rest[] = $a; }
        return [$last->value, $rest];
    }

    private function frameworkArgs(array $args): array
    {
        $out = [];
        foreach (array_slice($args, 0, 4) as $a) {
            $out[] = substr($this->x->printer()->prettyPrint([$a]), 0, 200);
        }
        return $out;
    }

    /** Phase 7 (2026-12-02): a constant's value as URL text (null when it is not one); a name declared twice is
     *  dropped in Python. */
    private function stringConst(string $name, ?Node $value): void
    {
        $t = $this->urlText($value);
        $this->facts['string_consts'][] = ['name' => $name, 'text' => $t === null ? null : substr($t, 0, 400)];
    }

    /** Phase 7 (cross-talk clients): the text of a URL expression: a string literal, an interpolated string or
     *  a `.` concatenation with `{?}` for each piece that is not a literal; null when nothing of it is known.
     *  A constant (2026-12-02) is the token `{const:<candidates>}`: `Fq\Class::NAME` (`self::` and `parent::`
     *  resolved here, `static::` is not a constant of one class), or for a bare `NAME` the namespaced name, then
     *  the global one (PHP's fallback), separated by `;`. */
    private function urlText(?Node $e, int $depth = 0): ?string
    {
        if ($e instanceof Node\Arg) { $e = $e->value; }
        if ($e === null || $depth > 8) { return null; }
        if ($e instanceof Node\Scalar\String_) { return $e->value; }
        if ($e instanceof Expr\ClassConstFetch && $e->class instanceof Name && $e->name instanceof Node\Identifier
            && $e->name->toLowerString() !== 'class') {
            $cls = match (strtolower($e->class->toString())) {
                'self' => $this->owner, 'parent' => $this->parentClass, 'static' => null,
                default => ltrim($e->class->toString(), '\\'),
            };
            return $cls === null ? null : '{const:' . $cls . '::' . $e->name->toString() . '}';
        }
        if ($e instanceof Expr\ConstFetch) {
            $plain = ltrim($e->name->toString(), '\\');
            if (in_array(strtolower($plain), ['true', 'false', 'null'], true)) { return null; }
            $ns = $e->name->getAttribute('namespacedName');
            $cands = $ns instanceof Name ? [ltrim($ns->toString(), '\\'), $plain] : [$plain];
            return '{const:' . implode(';', array_unique($cands)) . '}';
        }
        if ($e instanceof Node\Scalar\InterpolatedString) {
            $out = '';
            foreach ($e->parts as $p) { $out .= $p instanceof Node\InterpolatedStringPart ? $p->value : '{?}'; }
            return $out;
        }
        if ($e instanceof Expr\BinaryOp\Concat) {
            $l = $this->urlText($e->left, $depth + 1);
            $r = $this->urlText($e->right, $depth + 1);
            if ($l === null && $r === null) { return null; }
            return ($l ?? '{?}') . ($r ?? '{?}');
        }
        return null;
    }

    /** HTTP client call shapes: argument texts, `arg_values` (urlText of each argument) and, for a call on a
     *  call chain (`Http::withToken($t)->get($url)`), the class the chain starts on and the calls before it. */
    private function httpArgs(Node $n, string $name, array $c): array
    {
        if (!preg_match(HTTP_CALL, $name)) { return $c; }
        if (!isset($c['args'])) { $c['args'] = $this->frameworkArgs($n->args); }
        $vals = [];
        foreach (array_slice($n->args, 0, 4) as $a) {
            $v = $this->urlText($a);
            $vals[] = $v === null ? null : substr($v, 0, 400);
        }
        $c['arg_values'] = $vals;
        if ($n instanceof Expr\MethodCall || $n instanceof Expr\NullsafeMethodCall) {
            $chain = [];
            $e = $n->var;
            while (($e instanceof Expr\MethodCall || $e instanceof Expr\NullsafeMethodCall) && count($chain) < 8) {
                $chain[] = $e->name instanceof Node\Identifier ? $e->name->toString() : '?';
                $e = $e->var;
            }
            $root = null;
            if ($e instanceof Expr\StaticCall && $e->class instanceof Name && $e->name instanceof Node\Identifier) {
                $chain[] = $e->name->toString();
                $root = $e->class->toString();
            } elseif ($chain) {
                [, $root] = $this->receiverOf($e);
            }
            if ($root !== null && $chain) {
                $c['chain_root'] = $root;
                $c['chain'] = array_reverse($chain);
            }
        }
        return $c;
    }

    private function visit(Node $n): void
    {
        if ($n instanceof Expr\Assign && $n->var instanceof Expr\Variable && is_string($n->var->name)) {
            // straight-line typing: `$x = new Foo()` -> $x is a Foo for the rest of the function
            if ($n->expr instanceof Expr\New_ && $n->expr->class instanceof Name) {
                $this->varTypes[$n->var->name] = $this->classOf($n->expr->class);
            } else {
                unset($this->varTypes[$n->var->name]);
            }
            $chain = ($n->expr instanceof Expr\MethodCall || $n->expr instanceof Expr\NullsafeMethodCall || $n->expr instanceof Expr\StaticCall
                      || $n->expr instanceof Expr\FuncCall || $this->rootedAtThis($n->expr))
                ? $this->chainFrom($n->expr) : null;
            if ($chain !== null) { $this->varChains[$n->var->name] = $chain; } else { unset($this->varChains[$n->var->name]); }
        }
        if ($n instanceof Expr\Instanceof_ || $n instanceof Expr\ClassConstFetch || $n instanceof Expr\StaticPropertyFetch) {
            $this->ref($n->class instanceof Name ? $n->class : null, $n->getStartLine());
        }
        if ($n instanceof Stmt\Catch_) { foreach ($n->types as $t) { $this->ref($t, $n->getStartLine()); } }
        if ($n instanceof Expr\MethodCall || $n instanceof Expr\NullsafeMethodCall) {
            if (!$n->name instanceof Node\Identifier) {
                $this->x->countDynamic();
                $this->call(['name' => '<dynamic>', 'line' => $n->getStartLine(), 'receiver_kind' => 'expression', 'hint' => 'dynamic', 'dynamic_kind' => 'computed_name']);
                return;
            }
            [$kind, $type, $text] = $this->receiverOf($n->var);
            $name = $n->name->toString();
            $c = ['name' => $name, 'line' => $n->getStartLine(), 'receiver_kind' => $kind, 'receiver_type' => $type,
                  'receiver' => $text];
            if ($n->var instanceof Expr\MethodCall || $n->var instanceof Expr\NullsafeMethodCall || $n->var instanceof Expr\StaticCall
                || $n->var instanceof Expr\FuncCall
                || $this->rootedAtThis($n->var)
                || ($n->var instanceof Expr\Variable && is_string($n->var->name) && isset($this->varChains[$n->var->name]))) {
                $ch = $n->var instanceof Expr\Variable ? $this->varChains[$n->var->name] : $this->chainFrom($n->var);
                if ($ch !== null) { $c['chain_start'] = $ch[0]; $c['chain_links'] = $ch[1]; }
            }
            if (preg_match(FRAMEWORK_CALL, $name)) { $c['args'] = $this->frameworkArgs($n->args); }
            $this->call($this->httpArgs($n, $name, $c));
            return;
        }
        if ($n instanceof Expr\StaticCall) {
            if (!$n->name instanceof Node\Identifier || !$n->class instanceof Name) {
                $this->x->countDynamic();
                $this->call(['name' => '<dynamic>', 'line' => $n->getStartLine(), 'receiver_kind' => 'expression', 'hint' => 'dynamic', 'dynamic_kind' => 'computed_name']);
                return;
            }
            $cls = $n->class->toString();
            $lc = strtolower($n->class->getAttribute('originalName')?->toString() ?? $cls);
            $kind = match ($lc) { 'self' => 'self', 'static' => 'static', 'parent' => 'parent', default => 'class' };
            $name = $n->name->toString();
            $c = ['name' => $name, 'line' => $n->getStartLine(), 'receiver_kind' => $kind,
                  'receiver_type' => $kind === 'class' ? $cls : null, 'receiver' => $n->class->getAttribute('originalName')?->toString() ?? $cls];
            if ($kind === 'class') { $this->ref($n->class, $n->getStartLine()); }
            if (preg_match(FRAMEWORK_CALL, $name)) { $c['args'] = $this->frameworkArgs($n->args); }
            $this->call($this->httpArgs($n, $name, $c));
            return;
        }
        if ($n instanceof Expr\Assign && $n->expr instanceof Expr\New_ && $n->expr->class instanceof Name) {
            // 2026-12-02: `$this->http = new Client(['base_uri' => '..'])`: the base of the property's requests
            $first = $n->expr->args[0] ?? null;
            $target = $n->var instanceof Expr\PropertyFetch && $n->var->var instanceof Expr\Variable
                && $n->var->var->name === 'this' && $n->var->name instanceof Node\Identifier ? $n->var->name->toString()
                : ($n->var instanceof Expr\Variable && is_string($n->var->name) ? '$' . $n->var->name : null);
            if ($target !== null && $first instanceof Node\Arg && $first->value instanceof Expr\Array_) {
                foreach ($first->value->items as $it) {
                    if ($it !== null && $it->key instanceof Node\Scalar\String_ && $it->key->value === 'base_uri') {
                        $this->facts['base_uris'][] = ['owner' => $this->owner, 'caller' => $this->caller,
                                                       'class' => $this->classOf($n->expr->class), 'target' => $target,
                                                       'value' => $this->urlText($it->value), 'line' => $n->getStartLine()];
                    }
                }
            }
        }
        if ($n instanceof Expr\New_) {
            if ($n->class instanceof Name) {
                $cls = $this->classOf($n->class);
                $this->ref($n->class, $n->getStartLine());
                // 2026-12-02: the arguments of a construction (PSR-7 `new Request('GET', 'http://..')`)
                $vals = [];
                foreach (array_slice($n->args, 0, 4) as $a) {
                    $v = $this->urlText($a);
                    $vals[] = $v === null ? null : substr($v, 0, 400);
                }
                $this->call(['name' => '__construct', 'line' => $n->getStartLine(), 'receiver_kind' => 'class',
                             'receiver_type' => $cls, 'receiver' => 'new ' . $n->class->toString(),
                             'args' => $this->frameworkArgs($n->args), 'arg_values' => $vals]);
            } elseif (!$n->class instanceof Stmt\Class_) {
                $this->x->countDynamic();
                $this->call(['name' => '__construct', 'line' => $n->getStartLine(), 'receiver_kind' => 'expression', 'hint' => 'dynamic', 'dynamic_kind' => 'computed_name']);
            }
            return;
        }
        if ($n instanceof Expr\FuncCall) {
            if (!$n->name instanceof Name) {
                $this->x->countDynamic();
                $this->call(['name' => '<dynamic>', 'line' => $n->getStartLine(), 'receiver_kind' => 'expression', 'hint' => 'dynamic', 'dynamic_kind' => 'value']);
                return;
            }
            $resolved = $n->name->toString();
            $ns = $n->name->getAttribute('namespacedName');
            $cands = $ns instanceof Name ? [$ns->toString(), $resolved] : [$resolved];
            $short = $n->name->getAttribute('originalName')?->toString() ?? $resolved;
            if (in_array(strtolower($short), ['call_user_func', 'call_user_func_array'], true)) { $this->x->countDynamic(); }
            $this->call(['name' => $short, 'line' => $n->getStartLine(), 'receiver_kind' => 'function',
                         'candidates' => array_values(array_unique($cands)), '_fname' => $resolved,
                         'args' => preg_match('/^(app|resolve|route|view|config|getenv|env|curl_init|curl_setopt)$/', $short) ? $this->frameworkArgs($n->args) : [],
                         // Phase 7: the literal name read by getenv('X') / env('X'); curl's URL and options (2026-12-02)
                         'arg_values' => preg_match('/^(getenv|env)$/', $short) ? [$this->urlText($n->args[0] ?? null)]
                             : (preg_match('/^(curl_init|curl_setopt)$/', $short)
                                ? array_map(fn ($a) => $this->urlText($a), array_slice($n->args, 0, 3)) : [])]);
        }
    }
}

exit(main($argv));
