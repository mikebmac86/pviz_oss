using System;
using Mini.Billing;

namespace Mini
{
    public static class Program
    {
        public static void Main(string[] args)
        {
            var calculator = new InvoiceCalculator(new FlatTax(0.2m));
            var invoice = new Invoice("A-1", 100m);
            decimal total = calculator.Total(invoice);
            Console.WriteLine(Formatter.Money(total));
        }
    }
}
