/**
 * UTC values for Plotly date axes (tech.md rule 3: canonical time is UTC).
 *
 * Plotly reads epoch-ms numbers and `Date` objects on a `type: "date"` axis in the browser's
 * local time zone, so on a UTC+7 machine every tick, shape and range would be shifted by 7 h.
 * A timezone-free date string (`"2022-04-21 11:30:00.000"`) is shown exactly as written. Every
 * x value, shape `x0`/`x1`, annotation `x` and axis range on a date axis must therefore go
 * through `toPlotlyUtc`, which writes the UTC wall time of an instant without a `Z` or offset.
 *
 * Plotly reports ranges back (for example in `plotly_relayout` events) in the same timezone-free
 * form. Code that reads them must parse them as UTC (append `Z` before `Date.parse`).
 */

/**
 * The UTC wall time of `ms` as a timezone-free Plotly date string, `YYYY-MM-DD HH:MM:SS.sss`.
 *
 * @throws RangeError when `ms` is not a finite time value.
 */
export function toPlotlyUtc(ms: number): string {
  if (!Number.isFinite(ms)) {
    throw new RangeError(`expected a finite UTC epoch-ms time, got ${ms}`);
  }
  // toISOString() is always UTC: `YYYY-MM-DDTHH:MM:SS.sssZ`. Drop the `Z`, use Plotly's space.
  return new Date(ms).toISOString().slice(0, 23).replace("T", " ");
}
