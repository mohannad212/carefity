// Calendar days and instants on the wire (prd/02 §2.1): a `local_date` is the user's own day as
// `YYYY-MM-DD`, and an instant the phone sends carries its offset, e.g.
// `2026-11-02T12:31:00-06:00`. The server always returns UTC.

const pad = (n: number, width = 2) => String(Math.abs(n)).padStart(width, '0');

/** The phone's local calendar day for `date`. */
export function localDate(date: Date = new Date()): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** RFC 3339 in local time with the phone's offset (never `Z`). */
export function localInstant(date: Date = new Date()): string {
  const offset = -date.getTimezoneOffset();
  const sign = offset >= 0 ? '+' : '-';
  return (
    `${localDate(date)}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}` +
    `${sign}${pad(Math.trunc(offset / 60))}:${pad(offset % 60)}`
  );
}

/** The phone's IANA time zone, sent with every dated write (prd/01 §2.4). */
export function timeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** A `YYYY-MM-DD` day as the device's locale writes it, e.g. "Tuesday, 3 November". */
export function formatDay(localDateString: string, locale?: string): string {
  const [y, m, d] = localDateString.split('-').map(Number);
  return new Intl.DateTimeFormat(locale, { weekday: 'long', day: 'numeric', month: 'long' })
    .format(new Date(y!, (m ?? 1) - 1, d ?? 1));
}
