<?php

declare(strict_types=1);

namespace Mini\Billing;

interface TaxPolicy
{
    public function taxFor(float $net): float;
}
