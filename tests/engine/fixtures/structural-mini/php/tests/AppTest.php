<?php

declare(strict_types=1);

namespace Mini\Tests;

use Mini\App;

final class AppTest
{
    public function testRun(): void
    {
        $app = new App();
        assert($app->run() === '120.00');
    }
}
