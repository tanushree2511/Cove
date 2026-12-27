/** Date -> "2026-12-27" in the user's own time zone (toISOString would give the UTC day, often the day before). */
export function localDate(date) {
  const two = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}
