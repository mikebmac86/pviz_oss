namespace Mini
{
    public static class Formatter
    {
        public static string Money(decimal amount)
        {
            return Round(amount).ToString("0.00");
        }

        private static decimal Round(decimal amount)
        {
            return decimal.Round(amount, 2);
        }
    }
}
