// Money helpers: contract amounts are decimal strings ("100.00"),
// arithmetic must happen in integer kopecks to avoid float drift.

const AMOUNT_RE = /^\d+(\.\d{1,2})?$/;

/** Decimal string from `Money.amount` -> integer kopecks. Throws on invalid input. */
export function parseAmount(value: string): number {
  if (!AMOUNT_RE.test(value)) {
    throw new Error(`Invalid money amount: "${value}"`);
  }
  const dotIndex = value.indexOf('.');
  const whole = dotIndex === -1 ? value : value.slice(0, dotIndex);
  const frac = dotIndex === -1 ? '00' : (value.slice(dotIndex + 1) + '00').slice(0, 2);
  return Number(whole) * 100 + Number(frac);
}

/** Integer kopecks -> decimal string with exactly two decimals (supports negatives). */
export function formatAmount(kopecks: number): string {
  if (!Number.isFinite(kopecks)) {
    throw new Error(`Invalid kopecks value: ${String(kopecks)}`);
  }
  const sign = kopecks < 0 ? '-' : '';
  const abs = Math.abs(Math.trunc(kopecks));
  const whole = Math.floor(abs / 100);
  const frac = abs % 100;
  return `${sign}${whole}.${String(frac).padStart(2, '0')}`;
}

/** Sum of decimal amount strings, computed in kopecks, formatted as "X.YY". */
export function sumAmounts(amounts: string[]): string {
  let total = 0;
  for (const amount of amounts) {
    total += parseAmount(amount);
  }
  return formatAmount(total);
}
