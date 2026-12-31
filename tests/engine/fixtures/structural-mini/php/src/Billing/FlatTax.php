<?php

declare(strict_types=1);

namespace Mini\Billing;

final class FlatTax implements TaxPolicy
{
    public function __construct(private float $rate)
    {
    }

    public function taxFor(float $net): float
    {
        return $net * $this->rate;
    }
}
