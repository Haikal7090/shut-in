/**
 * The alert loop: replay clock → `POST /alerts/detect` → `POST /medium/alert` (Requirements 9.2, 9.4).
 *
 * Every `intervalMs` of wall time the loop asks the API for the alert triggers in the data-time
 * interval the replay advanced through since its last check, `(lastCheckedMs, tMs]`, and sends
 * each trigger to The Medium. The replay clock never waits for any of this: requests start from a
 * timer and from effects, and their results arrive through `onMessage` whenever they are ready.
 *
 * - **Playback vs seek.** A forward step of the clock counts as playback when the clock was or is
 *   playing and the step is at most `seekJumpMs` (default `DEFAULT_SEEK_JUMP_MS`, twice the most
 *   one animation frame can advance: `MAX_FRAME_WALL_MS` at 600×). Anything else (a backward
 *   step, any move while paused, a longer jump) is a seek: the loop restarts from the new time
 *   without alerting, so a scrub never turns into an alert storm. A small drag of the scrubber
 *   while playing is indistinguishable from playback and is checked like it.
 * - **Restarts** also happen on a `scenario` or `mu` change (slip triggers depend on them). A
 *   restart aborts the detect request in flight and forgets the dedupe keys, so replaying a
 *   passage after a seek alerts again. A `stage` or `client` change also drops the alerts still
 *   waiting for The Medium (they belong to the other stage).
 * - **Interval cap.** The API rejects intervals over `ALERT_DETECT_MAX_INTERVAL_H` (6 h). The
 *   interval only grows that long while detect keeps failing; the loop then checks the last 6 h
 *   and skips the older part (`MAX_DETECT_INTERVAL_MS`).
 * - **One detect request in flight.** A tick that finds one pending is skipped; the next tick
 *   covers the larger interval. On a network error, a timeout or a 5xx the interval is kept and
 *   retried; on a 4xx it is skipped (retrying the same request would fail again).
 * - **Alerts** are posted concurrently but delivered in trigger-time order. Triggers are deduped
 *   by `(kind, t_utc, plane_id | to_level)`.
 * - **Errors** never throw into render. `unreachable` turns on after a failed call and off after
 *   the next success; the panel then says the replay continues.
 */
import { useEffect, useState } from "react";

import { api, ApiError, isAbortError, type ApiClient, type MediumReply } from "../api/client";
import type { AlertTrigger, Scenario } from "../api/types";
import { MAX_FRAME_WALL_MS, SPEEDS } from "../replay/clock";
import { parseUtcMs } from "../replay/visible";

/** Wall-clock gap between two detect checks, ms. */
export const DEFAULT_ALERT_INTERVAL_MS = 2_000;

/** Longest interval `POST /alerts/detect` accepts (`ALERT_DETECT_MAX_INTERVAL_H` = 6 h). */
export const MAX_DETECT_INTERVAL_MS = 6 * 60 * 60 * 1_000;

/** Largest forward clock step treated as playback: twice one frame at the top speed (300 s). */
export const DEFAULT_SEEK_JUMP_MS = 2 * MAX_FRAME_WALL_MS * Math.max(...SPEEDS);

/** Client timeout of a detect request, ms. A hung request would otherwise stall the loop. */
export const DEFAULT_DETECT_TIMEOUT_MS = 10_000;

/** The part of the API client the loop uses (inject a stub in tests). */
export type AlertLoopClient = Pick<ApiClient, "detectAlerts" | "postMediumAlert">;

/** Receives each Medium alert, in trigger-time order. */
export type AlertMessageHandler = (reply: MediumReply, trigger: AlertTrigger) => void;

export interface UseAlertLoopOptions {
  readonly stage: number;
  /** Replay clock, UTC epoch ms. */
  readonly tMs: number;
  /** Whether the replay clock is playing. */
  readonly playing: boolean;
  /** σhmin scenario of the slip triggers. */
  readonly scenario: Scenario;
  /** Friction coefficient μ in [0.3, 1.0]; omitted or `null`: the configured default. */
  readonly mu?: number | null;
  /** Called with each Medium alert. Need not be stable. */
  readonly onMessage: AlertMessageHandler;
  /** Default: the shared `api` client. Keep the reference stable across renders. */
  readonly client?: AlertLoopClient;
  /** Wall-clock ms between detect checks. Default `DEFAULT_ALERT_INTERVAL_MS`. */
  readonly intervalMs?: number;
  /** Largest forward clock step treated as playback. Default `DEFAULT_SEEK_JUMP_MS`. */
  readonly seekJumpMs?: number;
  /** Client timeout of a detect request, ms. Default `DEFAULT_DETECT_TIMEOUT_MS`. */
  readonly detectTimeoutMs?: number;
}

export interface AlertLoopStatus {
  /** The last detect or Medium call failed; cleared by the next success. */
  readonly unreachable: boolean;
  /** That failure, `null` once a call succeeds again. */
  readonly error: Error | null;
  /** Alerts sent to The Medium and not delivered yet. */
  readonly pendingAlerts: number;
}

export const INITIAL_ALERT_LOOP_STATUS: AlertLoopStatus = {
  unreachable: false,
  error: null,
  pendingAlerts: 0,
};

interface LoopParams {
  readonly client: AlertLoopClient;
  readonly stage: number;
  readonly scenario: Scenario;
  readonly mu: number | null;
  readonly intervalMs: number;
  readonly seekJumpMs: number;
  readonly detectTimeoutMs: number;
}

type Outcome<R> = { readonly ok: true; readonly value: R } | { readonly ok: false; readonly error: unknown };

function toError(err: unknown): Error {
  return err instanceof Error ? err : new Error(String(err));
}

/** Runs `start`, turning a synchronous throw into a rejected promise. */
function attempt<R>(start: () => Promise<R>): Promise<R> {
  try {
    return start();
  } catch (err) {
    return Promise.reject(err);
  }
}

function settle<R>(pending: Promise<R>): Promise<Outcome<R>> {
  return pending.then(
    (value) => ({ ok: true, value }),
    (error: unknown) => ({ ok: false, error }),
  );
}

function triggerMs(trigger: AlertTrigger): number {
  try {
    return parseUtcMs(trigger.t_utc);
  } catch {
    return Number.NaN;
  }
}

/** Dedupe key: `(kind, t_utc, plane_id | to_level)`. */
export function triggerKey(trigger: AlertTrigger): string {
  const ms = triggerMs(trigger);
  const time = Number.isNaN(ms) ? trigger.t_utc : String(ms);
  const target = trigger.detail.plane_id ?? trigger.detail.to_level ?? "";
  return `${trigger.kind}|${time}|${String(target)}`;
}

/** Triggers in time order; ties and unreadable times keep the server's order. */
function byTime(triggers: readonly AlertTrigger[]): AlertTrigger[] {
  return triggers
    .map((trigger, index) => ({ trigger, index, ms: triggerMs(trigger) }))
    .sort((a, b) => {
      const d = a.ms - b.ms;
      return Number.isNaN(d) || d === 0 ? a.index - b.index : d;
    })
    .map((entry) => entry.trigger);
}

/** A 4xx: the server rejected this exact request, so retrying it cannot succeed. */
function isClientError(err: unknown): boolean {
  return err instanceof ApiError && err.kind === "http" && err.status >= 400 && err.status < 500;
}

/** Owns the timer, the requests and the state of one hook instance. Reusable after `dispose()`. */
class AlertLoop {
  private params: LoopParams | null = null;
  private onMessage: AlertMessageHandler = () => {};
  /** Data time up to which triggers were checked, UTC ms. */
  private lastCheckedMs: number | null = null;
  private observedMs: number | null = null;
  private observedPlaying = false;
  private timer: ReturnType<typeof setInterval> | null = null;
  private timerIntervalMs: number | null = null;
  private detect: AbortController | null = null;
  private readonly alerts = new Set<AbortController>();
  private readonly seen = new Set<string>();
  /** Delivery chain that keeps messages in trigger order. */
  private delivery: Promise<void> = Promise.resolve();
  /** Bumped on a stage or client change and on dispose: older deliveries are dropped. */
  private generation = 0;
  private status: AlertLoopStatus = INITIAL_ALERT_LOOP_STATUS;
  private readonly publish: (status: AlertLoopStatus) => void;

  constructor(publish: (status: AlertLoopStatus) => void) {
    this.publish = publish;
  }

  setOnMessage(onMessage: AlertMessageHandler): void {
    this.onMessage = onMessage;
  }

  update(next: LoopParams, tMs: number, playing: boolean): void {
    const prev = this.params;
    this.params = next;
    const prevMs = this.observedMs;
    const wasPlaying = this.observedPlaying;
    this.observedMs = tMs;
    this.observedPlaying = playing;

    if (prev === null || prev.client !== next.client || prev.stage !== next.stage) {
      this.dropAlerts();
      this.restartAt(tMs);
    } else if (prev.scenario !== next.scenario || prev.mu !== next.mu || prevMs === null) {
      this.restartAt(tMs);
    } else if (tMs !== prevMs) {
      const step = tMs - prevMs;
      const playback = (playing || wasPlaying) && step > 0 && step <= next.seekJumpMs;
      if (!playback) this.restartAt(tMs);
    }

    if (this.timer === null || this.timerIntervalMs !== next.intervalMs) {
      this.stopTimer();
      this.timerIntervalMs = next.intervalMs;
      this.timer = setInterval(() => this.tick(), next.intervalMs);
    }
  }

  /** Stop everything and drop undelivered alerts; the next `update()` starts afresh. */
  dispose(): void {
    this.stopTimer();
    this.dropAlerts();
    this.abortDetect();
    this.params = null;
    this.lastCheckedMs = null;
    this.observedMs = null;
    this.observedPlaying = false;
    this.seen.clear();
  }

  private tick(): void {
    const p = this.params;
    const tTo = this.observedMs;
    const tChecked = this.lastCheckedMs;
    if (p === null || tTo === null || tChecked === null || this.detect !== null || tTo <= tChecked) {
      return;
    }
    const tFrom = Math.max(tChecked, tTo - MAX_DETECT_INTERVAL_MS);
    const controller = new AbortController();
    this.detect = controller;
    const request = attempt(() =>
      p.client.detectAlerts(
        {
          stage: p.stage,
          t_prev_utc: tFrom,
          t_utc: tTo,
          scenario: p.scenario,
          ...(p.mu === null ? {} : { mu: p.mu }),
        },
        { signal: controller.signal, timeoutMs: p.detectTimeoutMs },
      ),
    );
    void settle(request).then((outcome) => {
      if (this.detect === controller) this.detect = null;
      if (controller.signal.aborted) return; // restarted meanwhile
      if (outcome.ok) {
        this.lastCheckedMs = tTo;
        this.setStatus({ unreachable: false, error: null });
        for (const trigger of byTime(outcome.value)) {
          const key = triggerKey(trigger);
          if (this.seen.has(key)) continue;
          this.seen.add(key);
          this.sendAlert(p, trigger);
        }
      } else if (!isAbortError(outcome.error)) {
        if (isClientError(outcome.error)) this.lastCheckedMs = tTo;
        this.setStatus({ unreachable: true, error: toError(outcome.error) });
      }
    });
  }

  /** Post one trigger now; deliver its message after every earlier one. */
  private sendAlert(p: LoopParams, trigger: AlertTrigger): void {
    const generation = this.generation;
    const controller = new AbortController();
    this.alerts.add(controller);
    this.setStatus({ pendingAlerts: this.status.pendingAlerts + 1 });
    const reply = settle(attempt(() => p.client.postMediumAlert(trigger, { signal: controller.signal })));

    this.delivery = this.delivery
      .then(() => reply)
      .then((outcome) => {
        this.alerts.delete(controller);
        if (generation !== this.generation) return; // other stage, or unmounted
        this.setStatus({ pendingAlerts: Math.max(0, this.status.pendingAlerts - 1) });
        if (outcome.ok) {
          this.setStatus({ unreachable: false, error: null });
          this.onMessage(outcome.value, trigger);
        } else if (!isAbortError(outcome.error)) {
          this.setStatus({ unreachable: true, error: toError(outcome.error) });
        }
      })
      .catch((err: unknown) => {
        // A throwing onMessage must not break the chain for later alerts.
        if (generation === this.generation) this.setStatus({ error: toError(err) });
      });
  }

  /** Check from `tMs` onwards; abort the detect in flight and forget the dedupe keys. */
  private restartAt(tMs: number): void {
    this.abortDetect();
    this.lastCheckedMs = tMs;
    this.seen.clear();
  }

  private abortDetect(): void {
    this.detect?.abort();
    this.detect = null;
  }

  private dropAlerts(): void {
    this.generation += 1;
    for (const controller of this.alerts) controller.abort();
    this.alerts.clear();
    this.delivery = Promise.resolve();
    this.setStatus(INITIAL_ALERT_LOOP_STATUS);
  }

  private stopTimer(): void {
    if (this.timer !== null) clearInterval(this.timer);
    this.timer = null;
    this.timerIntervalMs = null;
  }

  private setStatus(patch: Partial<AlertLoopStatus>): void {
    const next = { ...this.status, ...patch };
    const prev = this.status;
    if (
      next.unreachable === prev.unreachable &&
      next.error === prev.error &&
      next.pendingAlerts === prev.pendingAlerts
    ) {
      return;
    }
    this.status = next;
    this.publish(next);
  }
}

function positiveOr(value: number, fallback: number): number {
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

/**
 * Non-blocking alert loop over the replay clock. Returns the loop's connection status; messages
 * go to `onMessage`.
 */
export function useAlertLoop({
  stage,
  tMs,
  playing,
  scenario,
  mu = null,
  onMessage,
  client = api,
  intervalMs = DEFAULT_ALERT_INTERVAL_MS,
  seekJumpMs = DEFAULT_SEEK_JUMP_MS,
  detectTimeoutMs = DEFAULT_DETECT_TIMEOUT_MS,
}: UseAlertLoopOptions): AlertLoopStatus {
  const [status, setStatus] = useState<AlertLoopStatus>(INITIAL_ALERT_LOOP_STATUS);
  const [loop] = useState(() => new AlertLoop(setStatus));
  const interval = positiveOr(intervalMs, DEFAULT_ALERT_INTERVAL_MS);
  const seekJump = Number.isFinite(seekJumpMs) && seekJumpMs >= 0 ? seekJumpMs : DEFAULT_SEEK_JUMP_MS;
  const timeout = positiveOr(detectTimeoutMs, DEFAULT_DETECT_TIMEOUT_MS);

  useEffect(() => {
    loop.setOnMessage(onMessage);
  }, [loop, onMessage]);

  useEffect(() => {
    loop.update(
      {
        client,
        stage,
        scenario,
        mu,
        intervalMs: interval,
        seekJumpMs: seekJump,
        detectTimeoutMs: timeout,
      },
      tMs,
      playing,
    );
  }, [loop, client, stage, scenario, mu, interval, seekJump, timeout, tMs, playing]);

  useEffect(() => () => loop.dispose(), [loop]);

  return status;
}
