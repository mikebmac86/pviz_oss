<?php

declare(strict_types=1);

namespace Mini;

use Mini\Billing\FlatTax;
use Mini\Billing\Invoice;
use Mini\Billing\InvoiceCalculator;

final class App
{
    public function run(): string
    {
        $calculator = new InvoiceCalculator(new FlatTax(0.2));
        $invoice = new Invoice('A-1', 100.0);

        return Formatter::money($calculator->total($invoice));
    }
}
