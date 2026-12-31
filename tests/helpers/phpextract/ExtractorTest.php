<?php
// SPDX-License-Identifier: AGPL-3.0-only
// tests/helpers/phpextract/ExtractorTest.php
//
// Native tests of the PHP extractor (backend/pviz_engine/tools/phpextract/bin/pviz-php-extract.php). No test
// framework: the image the extractor runs in has PHP and the pinned nikic/php-parser only, and adding PHPUnit
// would add a dependency tree for a few dozen assertions. Each test writes a small repository, runs the real
// extractor on it (its CLI, as the engine does) and checks the facts it writes; the Python engine reads exactly
// these facts. Run with tests/helpers/phpextract/run.sh <backend image>.
declare(strict_types=1);

define('EXTRACTOR', getenv('PVIZ_PHP_EXTRACTOR') ?: '/app/pviz_engine/tools/phpextract/bin/pviz-php-extract.php');

$failures = [];
$passed = 0;

function check(bool $ok, string $what, $got = null): void
{
    global $failures, $passed;
    if ($ok) {
        $passed++;
        return;
    }
    $failures[] = $what . ($got === null ? '' : ' -- got: ' . json_encode($got, JSON_UNESCAPED_SLASHES));
}

function same($expected, $actual, string $what): void
{
    check($expected === $actual, $what . ' -- expected: ' . json_encode($expected, JSON_UNESCAPED_SLASHES), $actual);
}

/** Facts of one repository: ['files' => [rel => facts]]. */
function runExtractor(array $files): array
{
    $root = sys_get_temp_dir() . '/phpx_' . bin2hex(random_bytes(6));
    foreach ($files as $rel => $text) {
        @mkdir(dirname("$root/$rel"), 0777, true);
        file_put_contents("$root/$rel", $text);
    }
    $req = "$root.request.json";
    $out = "$root.facts.json";
    $php = array_values(array_filter(array_keys($files), fn ($f) => str_ends_with($f, '.php')));
    file_put_contents($req, json_encode(['repo_root' => $root, 'files' => $php, 'options' => new stdClass()]));
    $cmd = sprintf('php %s --request %s --out %s 2>&1', escapeshellarg(EXTRACTOR), escapeshellarg($req), escapeshellarg($out));
    exec($cmd, $output, $code);
    if ($code !== 0) {
        throw new RuntimeException("extractor failed ($code): " . implode("\n", $output));
    }
    return json_decode((string) file_get_contents($out), true, 512, JSON_THROW_ON_ERROR);
}

/** The one call named $name on the line of $file ending with "// $marker". */
function callAt(array $facts, string $file, string $source, string $marker, string $name): ?array
{
    $line = null;
    foreach (explode("\n", $source) as $i => $l) {
        if (str_ends_with(rtrim($l), "// $marker")) {
            $line = $i + 1;
        }
    }
    if ($line === null) {
        throw new RuntimeException("no marker $marker");
    }
    $hits = array_values(array_filter($facts['files'][$file]['calls'] ?? [], fn ($c) => $c['name'] === $name && $c['line'] === $line));
    check(count($hits) === 1, "$marker: one call named $name on line $line", array_map(fn ($c) => [$c['name'], $c['line']], $facts['files'][$file]['calls'] ?? []));
    return $hits[0] ?? null;
}

// ---------------------------------------------------------------------------------------------------- HTTP calls
$client = <<<'PHP'
<?php
namespace App\Services;

use GuzzleHttp\Client;
use Illuminate\Support\Facades\Http;

class OrderClient
{
    private const BASE = 'http://localhost:8000';

    public function __construct(private Client $guzzle, private string $host) {}

    public function go(int $id, string $url, string $verb)
    {
        $this->guzzle->get('http://localhost:8000/api/orders'); // LITERAL
        Http::get("http://localhost:8000/api/orders/{$id}"); // INTERPOLATED
        Http::get($this->host . '/api/orders'); // CONCAT-UNKNOWN-LEFT
        Http::get('http://x' . '/api' . '/orders'); // CONCAT-LITERALS
        Http::get(self::BASE . '/api/orders'); // CONCAT-CLASS-CONSTANT
        Http::get($url); // PARAMETER
        $this->guzzle->request('POST', 'http://localhost:8000/api/orders'); // REQUEST
        $this->guzzle->request($verb, 'http://localhost:8000/api/orders'); // REQUEST-METHOD-UNKNOWN
        Http::withToken('t')->acceptJson()->post('http://localhost:8000/api/orders'); // FACADE-CHAIN
        $c = new Client();
        $c->getAsync('http://localhost:8000/api/orders'); // ASYNC-ON-LOCAL-NEW
        $items->filter('x'); // NOT-A-REQUEST-NAME
    }
}
PHP;
$facts = runExtractor(['app/Services/OrderClient.php' => $client]);
$f = 'app/Services/OrderClient.php';

$c = callAt($facts, $f, $client, 'LITERAL', 'get');
same(['http://localhost:8000/api/orders'], $c['arg_values'] ?? null, 'a literal URL is the arg value');
same('typed', $c['receiver_kind'] ?? null, 'a promoted constructor property is a typed receiver');
same('GuzzleHttp\Client', $c['receiver_type'] ?? null, 'its type is the imported class');

same(['http://localhost:8000/api/orders/{?}'], callAt($facts, $f, $client, 'INTERPOLATED', 'get')['arg_values'] ?? null,
    'an interpolation is a placeholder');
same(['{?}/api/orders'], callAt($facts, $f, $client, 'CONCAT-UNKNOWN-LEFT', 'get')['arg_values'] ?? null,
    'a concatenation keeps its literal pieces');
same(['http://x/api/orders'], callAt($facts, $f, $client, 'CONCAT-LITERALS', 'get')['arg_values'] ?? null,
    'literals concatenate');
same(['{const:App\\Services\\OrderClient::BASE}/api/orders'], callAt($facts, $f, $client, 'CONCAT-CLASS-CONSTANT', 'get')['arg_values'] ?? null,
    'a class constant is a token naming it (self:: resolved); Python reads it through string_consts');
same([['name' => 'App\\Services\\OrderClient::BASE', 'text' => 'http://localhost:8000']], $facts['files'][$f]['string_consts'] ?? null,
    'the class constant is listed with its value');
same([null], callAt($facts, $f, $client, 'PARAMETER', 'get')['arg_values'] ?? null, 'a parameter is not readable');

$facade = callAt($facts, $f, $client, 'LITERAL', 'get');
$static = callAt($facts, $f, $client, 'PARAMETER', 'get');
same('class', $static['receiver_kind'] ?? null, 'a facade call is a static call on its class');
same('Illuminate\Support\Facades\Http', $static['receiver_type'] ?? null, 'the facade is resolved through its import');

$req = callAt($facts, $f, $client, 'REQUEST', 'request');
same(["'POST'", "'http://localhost:8000/api/orders'"], $req['args'] ?? null, 'request(method, url): argument texts');
same(['POST', 'http://localhost:8000/api/orders'], $req['arg_values'] ?? null, 'and their values');
same([null, 'http://localhost:8000/api/orders'], callAt($facts, $f, $client, 'REQUEST-METHOD-UNKNOWN', 'request')['arg_values'] ?? null,
    'an unknown method stays unknown');

$chain = callAt($facts, $f, $client, 'FACADE-CHAIN', 'post');
same('Illuminate\Support\Facades\Http', $chain['chain_root'] ?? null, 'a chain records the class it starts on');
same(['withToken', 'acceptJson'], $chain['chain'] ?? null, 'and the calls before this one, in order');

$async = callAt($facts, $f, $client, 'ASYNC-ON-LOCAL-NEW', 'getAsync');
same('GuzzleHttp\Client', $async['receiver_type'] ?? null, '$c = new Client() types $c');
same(['http://localhost:8000/api/orders'], $async['arg_values'] ?? null, 'the *Async forms carry their URL');

$other = callAt($facts, $f, $client, 'NOT-A-REQUEST-NAME', 'filter');
check(!isset($other['arg_values']), 'a method that is not a request name has no arg values', $other);

// ---------------------------------------------------------------------------------------------- environment reads
$config = <<<'PHP'
<?php
namespace App;

class Config
{
    public function read(string $name)
    {
        getenv('DATABASE_URL'); // GETENV
        env('API_KEY', 'none'); // LARAVEL-ENV
        getenv($name); // COMPUTED
        \getenv('ROOTED'); // ROOTED
    }
}
PHP;
$facts = runExtractor(['app/Config.php' => $config]);
$f = 'app/Config.php';
$g = callAt($facts, $f, $config, 'GETENV', 'getenv');
same('function', $g['receiver_kind'] ?? null, 'getenv is a function call');
same(['DATABASE_URL'], $g['arg_values'] ?? null, 'getenv: the literal name');
same(['API_KEY'], callAt($facts, $f, $config, 'LARAVEL-ENV', 'env')['arg_values'] ?? null, 'env(): the literal name only');
same([null], callAt($facts, $f, $config, 'COMPUTED', 'getenv')['arg_values'] ?? null, 'a computed name is not readable');
same(['ROOTED'], callAt($facts, $f, $config, 'ROOTED', 'getenv')['arg_values'] ?? null, 'a fully qualified call is the same function');

// ------------------------------------------------------------------------------------------------- routes (Laravel)
$routes = <<<'PHP'
<?php
use App\Http\OrderController;
use Illuminate\Support\Facades\Route;

Route::get('/api/orders', [OrderController::class, 'index']); // GET
Route::middleware('auth')->prefix('admin')->group(function () {
    Route::post('/posts', [OrderController::class, 'store']); // IN-GROUP
});
PHP;
$facts = runExtractor(['routes/web.php' => $routes]);
$f = 'routes/web.php';
$r = callAt($facts, $f, $routes, 'GET', 'get');
// names in the argument texts are resolved through the file's imports (the Laravel adapter needs the class)
same(["'/api/orders'", '[\\App\\Http\\OrderController::class, \'index\']'], $r['args'] ?? null,
    'a route call keeps its argument texts, class names fully qualified');
$in = callAt($facts, $f, $routes, 'IN-GROUP', 'post');
check(in_array('prefix:admin', $in['context'] ?? [], true) && in_array('middleware:auth', $in['context'] ?? [], true),
    'a route inside a group carries the group\'s prefix and middleware', $in['context'] ?? null);

// ------------------------------------------------------------------------------------------------- declarations
$decl = <<<'PHP'
<?php
namespace App\Models;

abstract class Model
{
    protected function save(): bool { return true; }
}

final class Post extends Model implements \JsonSerializable
{
    use HasSlug;
    public function jsonSerialize(): mixed { return []; }
}
PHP;
$facts = runExtractor(['app/Models/Post.php' => $decl, 'app/Models/HasSlug.php' => "<?php\nnamespace App\\Models;\ntrait HasSlug {}\n"]);
$types = [];
foreach ($facts['files']['app/Models/Post.php']['types'] ?? [] as $t) {
    $types[$t['id']] = $t;
}
check(isset($types['App\Models\Post'], $types['App\Models\Model']), 'types are named by their fully qualified name', array_keys($types));
$bases = array_map(fn ($b) => [$b['name'], $b['relation'], $b['status']], $types['App\Models\Post']['bases'] ?? []);
check(in_array(['App\Models\Model', 'extends', 'RESOLVED'], $bases, true), 'a repository base class is RESOLVED', $bases);
check(in_array(['JsonSerializable', 'implements', 'EXTERNAL'], $bases, true), 'a built-in interface is EXTERNAL', $bases);

// --------------------------------------------------------------------------------------------- a file that fails
$facts = runExtractor(['broken.php' => "<?php\nfunction (\n"]);
check(($facts['files']['broken.php']['parse_status'] ?? '') !== 'ok', 'a file that does not parse is reported, not dropped',
    $facts['files']['broken.php'] ?? null);

// ---------------------------------------------------------------------------------------------------------- report
foreach ($failures as $msg) {
    fwrite(STDERR, "FAIL $msg\n");
}
printf("%d passed, %d failed\n", $passed, count($failures));
exit($failures ? 1 : 0);
