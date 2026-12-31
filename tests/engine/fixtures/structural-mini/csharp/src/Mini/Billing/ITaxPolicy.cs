namespace Mini.Billing
{
    public interface ITaxPolicy
    {
        decimal TaxFor(decimal net);
    }

    public class FlatTax : ITaxPolicy
    {
        private readonly decimal rate;

        public FlatTax(decimal rate)
        {
            this.rate = rate;
        }

        public decimal TaxFor(decimal net)
        {
            return net * rate;
        }
    }
}
