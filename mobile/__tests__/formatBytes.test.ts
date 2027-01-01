import {formatBytes} from '../src/utils/format';

describe('formatBytes', () => {
  it('keeps small sizes in bytes and KB', () => {
    expect(formatBytes(0)).toBe('');
    expect(formatBytes(1023)).toBe('1023 B');
    expect(formatBytes(1024)).toBe('1 KB');
    expect(formatBytes(1047552)).toBe('1023 KB');
  });

  it('moves to MB when the KB value rounds to 1024', () => {
    expect(formatBytes(1048064)).toBe('1.0 MB');
    expect(formatBytes(1048575)).toBe('1.0 MB');
    expect(formatBytes(1048576)).toBe('1.0 MB');
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB');
  });

  it('moves to GB when the MB value rounds to 1024', () => {
    expect(formatBytes(1024 * 1024 * 1024 - 1)).toBe('1.0 GB');
    expect(formatBytes(2.5 * 1024 * 1024 * 1024)).toBe('2.5 GB');
  });
});
