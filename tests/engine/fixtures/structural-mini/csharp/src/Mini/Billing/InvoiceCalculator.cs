namespace Mini.Billing
{
    public class InvoiceCalculator
    {
        private readonly ITaxPolicy policy;

        public InvoiceCalculator(ITaxPolicy policy)
        {
            this.policy = policy;
        }

        public decimal Total(Invoice invoice)
        {
            return invoice.Net + Tax(invoice);
        }

        private decimal Tax(Invoice invoice)
        {
            return policy.TaxFor(invoice.Net);
        }
    }
}
