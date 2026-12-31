<?php
// SPDX-License-Identifier: AGPL-3.0-only
// tests/helpers/phpextract/line_coverage.php - line coverage of the PHP extractor under its native tests
// (PVIZ_PHP_COVERAGE=1 tests/helpers/phpextract/run.sh <backend image>). run.sh installs pcov in a throwaway
// container and loads this file before every PHP process (auto_prepend_file): the test runner and each extractor
// process it starts. Each process writes its lines to $PVIZ_PHP_COVERAGE_DIR; `php line_coverage.php --report`
// merges them.
declare(strict_types=1);

if (PHP_SAPI === 'cli' && ($argv[1] ?? '') === '--report' && realpath($argv[0]) === realpath(__FILE__)) {
    $merged = [];
    foreach (glob(getenv('PVIZ_PHP_COVERAGE_DIR') . '/*.json') as $f) {
        foreach (json_decode((string) file_get_contents($f), true) as $file => $lines) {
            foreach ($lines as $line => $hits) {
                $merged[$file][$line] = max($merged[$file][$line] ?? -1, $hits);
            }
        }
    }
    $all = $run = 0;
    ksort($merged);
    foreach ($merged as $file => $lines) {
        $n = count($lines);
        $r = count(array_filter($lines, fn ($h) => $h > 0));
        $all += $n;
        $run += $r;
        printf("%6.1f%%  %5d / %5d  %s\n", $n ? 100 * $r / $n : 0, $r, $n, $file);
    }
    printf("%6.1f%%  %5d / %5d  total\n", $all ? 100 * $run / $all : 0, $run, $all);
    exit(0);
}

if (function_exists('pcov\\start')) {
    \pcov\start();
    register_shutdown_function(static function (): void {
        \pcov\stop();
        // the files to report are named: pcov 1.0.12 on PHP 8.4 crashes (SIGSEGV) collecting `inclusive` lines
        // without a list
        $dir = rtrim((string) ini_get('pcov.directory'), '/') . '/';
        $files = array_values(array_filter(get_included_files(), fn ($f) => str_starts_with($f, $dir)));
        $lines = $files ? \pcov\collect(\pcov\inclusive, $files) : [];
        if ($lines) {
            file_put_contents(getenv('PVIZ_PHP_COVERAGE_DIR') . '/' . getmypid() . '-' . bin2hex(random_bytes(4)) . '.json', json_encode($lines));
        }
    });
}
