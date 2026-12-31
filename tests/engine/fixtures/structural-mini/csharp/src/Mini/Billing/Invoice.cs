namespace Mini.Billing
{
    public class Invoice
    {
        public Invoice(string number, decimal net)
        {
            Number = number;
            Net = net;
        }

        public string Number { get; }

        public decimal Net { get; }
    }
}
