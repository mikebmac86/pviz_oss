<?php

declare(strict_types=1);

namespace Mini;

final class Formatter
{
    public static function money(float $amount): string
    {
        return number_format(self::round($amount), 2);
    }

    private static function round(float $amount): float
    {
        return round($amount, 2);
    }
}
