<?php

declare(strict_types=1);

namespace Mini\Billing;

final class Invoice
{
    public function __construct(private string $number, private float $net)
    {
    }

    public function net(): float
    {
        return $this->net;
    }

    public function number(): string
    {
        return $this->number;
    }
}
