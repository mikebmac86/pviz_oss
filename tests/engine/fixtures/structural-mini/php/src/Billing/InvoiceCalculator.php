<?php

declare(strict_types=1);

namespace Mini\Billing;

final class InvoiceCalculator
{
    public function __construct(private TaxPolicy $policy)
    {
    }

    public function total(Invoice $invoice): float
    {
        return $invoice->net() + $this->tax($invoice);
    }

    private function tax(Invoice $invoice): float
    {
        return $this->policy->taxFor($invoice->net());
    }
}
