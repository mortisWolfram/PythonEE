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
