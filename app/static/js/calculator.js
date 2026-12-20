(() => {
  const root = document.querySelector('[data-cost-calculator]');
  if (!root) return;

  const ids = ['hammerPrice', 'buyerRate', 'platformRate', 'fixedCosts', 'transportCosts', 'storageCosts', 'repairCosts', 'totalBudget'];
  const fields = Object.fromEntries(ids.map((id) => [id, document.getElementById(id)]));
  const example = { hammerPrice: '10000', buyerRate: '20', platformRate: '0', fixedCosts: '100', transportCosts: '500', storageCosts: '0', repairCosts: '1000', totalBudget: '15000' };
  const money = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 2 });

  const valueOf = (field) => {
    const normalized = String(field.value || '').replace(/\s/g, '').replace(',', '.');
    const value = Number.parseFloat(normalized);
    return Number.isFinite(value) && value > 0 ? value : 0;
  };

  const render = () => {
    const hammer = valueOf(fields.hammerPrice);
    const buyerRate = Math.min(valueOf(fields.buyerRate), 1000);
    const platformRate = Math.min(valueOf(fields.platformRate), 1000);
    const buyer = hammer * buyerRate / 100;
    const platform = hammer * platformRate / 100;
    const other = valueOf(fields.fixedCosts) + valueOf(fields.transportCosts) + valueOf(fields.storageCosts) + valueOf(fields.repairCosts);
    const total = hammer + buyer + platform + other;

    document.getElementById('totalCost').textContent = money.format(total);
    document.getElementById('resultHammer').textContent = money.format(hammer);
    document.getElementById('resultBuyer').textContent = money.format(buyer);
    document.getElementById('resultPlatform').textContent = money.format(platform);
    document.getElementById('resultOther').textContent = money.format(other);

    const budget = valueOf(fields.totalBudget);
    const maximum = budget ? Math.max(0, (budget - other) / (1 + (buyerRate + platformRate) / 100)) : null;
    document.getElementById('maximumBid').textContent = maximum === null ? '—' : money.format(maximum);
  };

  Object.values(fields).forEach((field) => field.addEventListener('input', render));
  root.querySelector('form')?.addEventListener('submit', (event) => event.preventDefault());
  root.querySelector('[data-load-example]').addEventListener('click', () => {
    Object.entries(example).forEach(([id, value]) => { fields[id].value = value; });
    render();
  });
  root.querySelector('[data-clear-calculator]').addEventListener('click', () => {
    Object.values(fields).forEach((field) => { field.value = ''; });
    fields.hammerPrice.focus();
    render();
  });
  render();
})();
