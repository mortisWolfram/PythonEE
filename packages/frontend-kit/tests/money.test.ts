import { describe, expect, it } from 'vitest';
import { formatAmount, parseAmount, sumAmounts } from '../src/lib/money';

describe('parseAmount', () => {
  it('parses "100.00" to 10000 kopecks', () => {
    expect(parseAmount('100.00')).toBe(10000);
  });

  it('parses "0.5" to 50 kopecks', () => {
    expect(parseAmount('0.5')).toBe(50);
  });

  it('parses integer string "7" to 700 kopecks', () => {
    expect(parseAmount('7')).toBe(700);
  });

  it('parses "49.99" to 4999 kopecks', () => {
    expect(parseAmount('49.99')).toBe(4999);
  });

  it('throws on invalid inputs', () => {
    expect(() => parseAmount('abc')).toThrow();
    expect(() => parseAmount('1.234')).toThrow();
    expect(() => parseAmount('')).toThrow();
    expect(() => parseAmount('-1')).toThrow();
    expect(() => parseAmount('1.')).toThrow();
    expect(() => parseAmount(' 1.00')).toThrow();
  });
});

describe('formatAmount', () => {
  it('formats kopecks with exactly two decimals', () => {
    expect(formatAmount(10000)).toBe('100.00');
    expect(formatAmount(5)).toBe('0.05');
    expect(formatAmount(0)).toBe('0.00');
  });

  it('supports negative kopecks', () => {
    expect(formatAmount(-5)).toBe('-0.05');
    expect(formatAmount(-12345)).toBe('-123.45');
  });

  it('round-trips with parseAmount', () => {
    expect(formatAmount(parseAmount('12.34'))).toBe('12.34');
    expect(parseAmount(formatAmount(987654))).toBe(987654);
  });
});

describe('sumAmounts', () => {
  it('sums decimal strings in kopecks', () => {
    expect(sumAmounts(['100.00', '0.01', '0.99'])).toBe('101.00');
    expect(sumAmounts(['49.99', '49.99', '49.99'])).toBe('149.97');
    expect(sumAmounts([])).toBe('0.00');
  });
});

describe('money edge cases', () => {
  it('sums an empty list to "0.00"', () => {
    expect(sumAmounts([])).toBe('0.00');
  });

  it('sums a single one-kopeck amount', () => {
    expect(sumAmounts(['0.01'])).toBe('0.01');
  });

  it('parses boundary amounts', () => {
    expect(parseAmount('0')).toBe(0);
    expect(parseAmount('0.05')).toBe(5);
    expect(parseAmount('999999.99')).toBe(99999999);
  });

  it('rejects trailing dot, leading dot and negative amounts', () => {
    expect(() => parseAmount('1.')).toThrow();
    expect(() => parseAmount('.5')).toThrow();
    expect(() => parseAmount('-1.00')).toThrow();
  });

  it('formats boundary kopecks', () => {
    expect(formatAmount(-1)).toBe('-0.01');
    expect(formatAmount(0)).toBe('0.00');
    expect(formatAmount(101)).toBe('1.01');
  });

  it('round-trips a fixed set of amounts', () => {
    const amounts = ['0.00', '0.01', '0.5', '7', '100.00', '999999.99'];

    for (const amount of amounts) {
      const kopecks = parseAmount(amount);
      const formatted = formatAmount(kopecks);

      // kopecks -> string -> kopecks is lossless
      expect(parseAmount(formatted)).toBe(kopecks);
      // formatting is canonical: "0.5" becomes "0.50"
      expect(formatAmount(parseAmount(formatted))).toBe(formatted);
    }
  });
});
