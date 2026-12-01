/**
 * Replay controls: play/pause, speed selector and the replay time (Requirement 4.1).
 *
 * Presentational: the shared clock (`useReplayClock`) owns `playing`, `speed` and `tMs`; this
 * component only renders them and reports intents. The play button is a native `<button>`, so
 * Space and Enter toggle it when it has focus. At the end of the window it reads "Restart", because
 * `play()` restarts from `tStartMs` there.
 *
 * Speeds come from `SPEEDS` in `replay/clock.ts` (1×, 10×, 60×, 300×, 600×), as toggle buttons with
 * `aria-pressed`. The replay time is shown in UTC (canonical time, tech.md rule 3) and, when
 * `shutInMs` is given, as an offset from shut-in: "T−00:15:00 before shut-in",
 * "T+01:23:45 after shut-in". Nothing here is announced live: the time changes every frame.
 */
import { SPEEDS, type Speed } from "@/replay/clock";

export interface ReplayControlsProps {
  readonly playing: boolean;
  readonly speed: Speed;
  readonly onToggle: () => void;
  readonly onSpeedChange: (speed: Speed) => void;
  /** Replay time, UTC epoch ms. */
  readonly tMs: number;
  /** Stage replay window, UTC epoch ms. */
  readonly tStartMs: number;
  readonly tEndMs: number;
  /** Shut-in time, UTC epoch ms (the bundle's `shut_in` key moment), for the T± readout. */
  readonly shutInMs?: number;
}

/** Data time per wall-clock second at each speed. */
const SPEED_HINT: Record<Speed, string> = {
  1: "real time",
  10: "1 s = 10 s of data",
  60: "1 s = 1 min of data",
  300: "1 s = 5 min of data",
  600: "1 s = 10 min of data",
};

const MINUS = "\u2212";

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/** `YYYY-MM-DD`, `HH:MM:SS` and the ISO string of a UTC epoch-ms instant (dashes when invalid). */
function utcParts(tMs: number): { date: string; time: string; iso: string | undefined } {
  const d = new Date(tMs);
  if (Number.isNaN(d.getTime())) {
    return { date: "\u2014", time: "\u2014", iso: undefined };
  }
  const iso = d.toISOString();
  return { date: iso.slice(0, 10), time: iso.slice(11, 19), iso };
}

/** "T+01:23:45" / "T−00:15:00" (hours grow past 99 when needed) and the phrase that follows it. */
function shutInOffset(deltaMs: number): { clock: string; phrase: string } {
  const totalS = Math.floor(Math.abs(deltaMs) / 1000);
  const h = Math.floor(totalS / 3600);
  const m = Math.floor((totalS % 3600) / 60);
  const s = totalS % 60;
  const hms = `${pad2(h)}:${pad2(m)}:${pad2(s)}`;
  if (totalS === 0) {
    return { clock: `T+${hms}`, phrase: "at shut-in" };
  }
  return deltaMs < 0
    ? { clock: `T${MINUS}${hms}`, phrase: "before shut-in" }
    : { clock: `T+${hms}`, phrase: "after shut-in" };
}

function PlayIcon() {
  return (
    <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
      <path d="M2.5 1.2 L10.5 6 L2.5 10.8 Z" className="fill-current" />
    </svg>
  );
}

function PauseIcon() {
  return (
    <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
      <rect x="2" y="1.5" width="3" height="9" rx="0.5" className="fill-current" />
      <rect x="7" y="1.5" width="3" height="9" rx="0.5" className="fill-current" />
    </svg>
  );
}

function RestartIcon() {
  return (
    <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true" focusable="false">
      <path
        d="M2.6 6 A3.6 3.6 0 1 0 4 3.1"
        className="fill-none stroke-current"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <path d="M1.8 1.2 L5.2 1.9 L3.2 4.8 Z" className="fill-current" />
    </svg>
  );
}

export function ReplayControls({
  playing,
  speed,
  onToggle,
  onSpeedChange,
  tMs,
  tStartMs,
  tEndMs,
  shutInMs,
}: ReplayControlsProps) {
  const canPlay = tStartMs < tEndMs;
  const atEnd = tMs >= tEndMs;
  const action = playing ? "Pause" : atEnd ? "Restart" : "Play";
  const { date, time, iso } = utcParts(tMs);
  const offset =
    shutInMs !== undefined && Number.isFinite(shutInMs) && Number.isFinite(tMs)
      ? shutInOffset(tMs - shutInMs)
      : null;

  return (
    <section aria-label="Replay controls" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={onToggle}
          disabled={!playing && !canPlay}
          className={[
            "inline-flex min-w-24 cursor-pointer items-center justify-center gap-2 rounded-md border px-3 py-1.5",
            "text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50",
            playing
              ? "border-ecto/60 bg-ecto/15 text-ecto hover:bg-ecto/25"
              : "border-border bg-surface-2 text-text hover:border-ecto/60",
          ].join(" ")}
        >
          {playing ? <PauseIcon /> : atEnd ? <RestartIcon /> : <PlayIcon />}
          {action}
        </button>

        <div
          role="group"
          aria-label="Replay speed"
          className="inline-flex overflow-hidden rounded-md border border-border bg-surface-2"
        >
          {SPEEDS.map((s, i) => {
            const pressed = s === speed;
            return (
              <button
                key={s}
                type="button"
                aria-pressed={pressed}
                title={SPEED_HINT[s]}
                onClick={() => onSpeedChange(s)}
                className={[
                  "num cursor-pointer px-2 py-1.5 text-xs focus-visible:relative focus-visible:z-10",
                  i > 0 ? "border-l border-border" : "",
                  pressed ? "bg-ecto/15 font-semibold text-ecto" : "text-text-muted hover:text-text",
                ].join(" ")}
              >
                {s}&times;
              </button>
            );
          })}
        </div>
      </div>

      <p className="text-xs text-text-muted">
        Speed <span className="num text-text">{speed}&times;</span>: {SPEED_HINT[speed]}
      </p>

      <div className="flex flex-col gap-0.5">
        <span className="text-xs font-medium uppercase tracking-wide text-text-muted">
          Replay time
        </span>
        <p className="flex items-baseline gap-2">
          <time dateTime={iso} className="num text-2xl text-text">
            {time}
          </time>
          <span className="num text-sm text-text-muted">UTC</span>
          <span className="num text-xs text-text-muted">{date}</span>
        </p>
        {offset !== null && (
          <p className="text-sm">
            <span className="num text-text">{offset.clock}</span>{" "}
            <span className="text-text-muted">{offset.phrase}</span>
          </p>
        )}
      </div>
    </section>
  );
}
