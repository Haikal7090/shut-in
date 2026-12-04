/**
 * Typed fetch wrappers for every SHUT-IN API route (tech.md rule 2, Requirement 10.3).
 *
 * Request and response types come from `src/types/api.d.ts`, generated from the FastAPI schema
 * (`npm run gen:types`); `API_ROUTES` lists each route once, and `src/api/client.test.ts` fails when
 * `openapi.json` gains a route this client does not wrap.
 *
 * - **Base URL:** `VITE_API_BASE_URL` at build time, else `http://localhost:8000`. An empty string
 *   means same origin. No auth: the API is public and read-only apart from the computed POSTs.
 * - **Times:** every replay instant is a `UtcInstant` (epoch ms, `Date`, or an ISO 8601 string with
 *   a timezone). Numbers and Dates are sent as `Z`-suffixed UTC (`toISOString()`); strings without
 *   a timezone are rejected before any request, because the API rejects naive times. Query strings
 *   are built with `URLSearchParams`, which encodes an offset's `+` as `%2B`.
 * - **Errors:** a non-2xx response rejects with `ApiError` (`kind: "http"`, `status`, the parsed
 *   `ErrorBody`, `requestId`). No response: `kind: "network"`; a client-side timeout:
 *   `kind: "timeout"`; a 2xx body that is not JSON: `kind: "invalid_response"`. When the caller's
 *   `AbortSignal` fires, the call rejects with the signal's reason (an `AbortError`) unchanged; see
 *   `isAbortError`.
 * - **The Medium** can take several seconds (tool budget plus LLM timeout on the server), so its
 *   calls have a default client timeout (`DEFAULT_MEDIUM_TIMEOUT_MS`). Callers must not await them
 *   in the replay loop (Requirement 9.4).
 */
import type {
  AlertDetectRequest,
  AlertTrigger,
  ApiPath,
  ErrorBody,
  FaultPlanesResponse,
  ForecastRequest,
  ForecastResult,
  ReportResponse,
  TimelineEntry,
  HealthResponse,
  HttpMethod,
  MediumMessage,
  MediumQuestionRequest,
  MediumSource,
  MinQuality,
  OkBody,
  Operation,
  ProvenanceInfo,
  QueryOf,
  ReplayState,
  RequestBodyOf,
  Scenario,
  SeismicityMode,
  SeismicityResponse,
  SlipAssessment,
  SlipRequest,
  StageBundle,
  StagesResponse,
  WithOptional,
} from "./types";

/** Base URL used when `VITE_API_BASE_URL` is not set. */
export const DEFAULT_API_BASE_URL = "http://localhost:8000";

/**
 * Client timeout of The Medium's calls. The server answers within about its tool budget (10 s)
 * plus `medium.llm_timeout_s` (4 s in `config/app.yaml`), falling back to rule-based text.
 */
export const DEFAULT_MEDIUM_TIMEOUT_MS = 20_000;

/** Every route the client wraps: one entry per path and method in `openapi.json`. */
export const API_ROUTES = {
  health: { method: "GET", path: "/health" },
  listStages: { method: "GET", path: "/stages" },
  getBundle: { method: "GET", path: "/stages/{stage}/bundle" },
  getReplayState: { method: "GET", path: "/replay/state" },
  getSeismicity: { method: "GET", path: "/seismicity" },
  getFaultPlanes: { method: "GET", path: "/fault-planes" },
  postSlip: { method: "POST", path: "/slip" },
  getSlipReplay: { method: "GET", path: "/slip/replay" },
  detectAlerts: { method: "POST", path: "/alerts/detect" },
  postForecast: { method: "POST", path: "/forecast" },
  getDebriefTimeline: { method: "GET", path: "/debrief/timeline" },
  postMediumReport: { method: "POST", path: "/medium/report" },
  getProvenance: { method: "GET", path: "/provenance" },
  postMediumAlert: { method: "POST", path: "/medium/alert" },
  postMediumAsk: { method: "POST", path: "/medium/ask" },
} as const satisfies Record<string, { readonly method: HttpMethod; readonly path: ApiPath }>;

export type RouteName = keyof typeof API_ROUTES;
type RouteOperation<N extends RouteName> = Operation<
  (typeof API_ROUTES)[N]["path"],
  (typeof API_ROUTES)[N]["method"]
>;
/** Body of a route's HTTP 200 response, from the generated `paths`. */
export type RouteResponse<N extends RouteName> = OkBody<RouteOperation<N>>;
/** Query parameters of a route, from the generated `paths`. */
export type RouteQuery<N extends RouteName> = QueryOf<RouteOperation<N>>;
/** JSON request body of a route, from the generated `paths`. */
export type RouteBody<N extends RouteName> = RequestBodyOf<RouteOperation<N>>;

/** A replay instant: epoch milliseconds, a `Date`, or an ISO 8601 string with a timezone. */
export type UtcInstant = number | Date | string;

export interface RequestOptions {
  /** Aborts the request; the call then rejects with the signal's reason. */
  signal?: AbortSignal;
  /** Client timeout in ms; on expiry the call rejects with `ApiError` of kind `timeout`. */
  timeoutMs?: number;
}

export interface SeismicityOptions extends RequestOptions {
  /** Worst location tier to include; omitted or `null`: every tier except check shots. */
  minQuality?: MinQuality | null;
  /** `stats` (server default) or `events`. */
  mode?: SeismicityMode;
  /** Events mode: most events to return (server default 5,000). */
  limit?: number;
}

export interface SlipReplayOptions extends RequestOptions {
  /** Friction coefficient μ in [0.3, 1.0]; omitted or `null`: the configured default. */
  mu?: number | null;
}

/** `POST /slip` body; `scenario` may be omitted for the server default (`literature`). */
export type SlipInput = WithOptional<SlipRequest, "scenario">;

/** `POST /alerts/detect` body with `UtcInstant` times; `scenario` may be omitted. */
export type AlertDetectInput = Omit<AlertDetectRequest, "scenario" | "t_prev_utc" | "t_utc"> & {
  scenario?: Scenario;
  t_prev_utc: UtcInstant;
  t_utc: UtcInstant;
};

/** `POST /forecast` body with a `UtcInstant` clock; omit `m_values` for the server defaults. */
export type ForecastInput = Omit<ForecastRequest, "t_utc"> & { t_utc: UtcInstant };

/** `POST /medium/ask` body with a `UtcInstant` time; `scenario` may be omitted. */
export type MediumAskInput = Omit<MediumQuestionRequest, "scenario" | "t_utc"> & {
  scenario?: Scenario;
  t_utc: UtcInstant;
};

/** A Medium message with its response headers. */
export interface MediumReply {
  message: MediumMessage;
  /** `X-Medium-Source` (`llm` or `fallback`); the body's `source` when the header is missing. */
  source: MediumSource;
  /** `X-Medium-Fallback-Reason` on fallback messages (e.g. `llm_timeout`), else `null`. */
  fallbackReason: string | null;
}

export type ApiErrorKind = "http" | "network" | "timeout" | "invalid_response";

/** A failed API call. `status` is 0 when no response arrived (`network`, `timeout`). */
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number;
  /** The API's JSON error body, or `null` (no response, or a body that is not an `ErrorBody`). */
  readonly body: ErrorBody | null;
  /** `body.request_id`, else the `X-Request-ID` response header, else `null`. */
  readonly requestId: string | null;
  readonly method: HttpMethod;
  /** Route path template, e.g. `/stages/{stage}/bundle`. */
  readonly path: string;
  readonly url: string;

  constructor(init: {
    kind: ApiErrorKind;
    message: string;
    method: HttpMethod;
    path: string;
    url: string;
    status?: number;
    body?: ErrorBody | null;
    requestId?: string | null;
    cause?: unknown;
  }) {
    super(init.message, init.cause === undefined ? undefined : { cause: init.cause });
    this.name = "ApiError";
    this.kind = init.kind;
    this.status = init.status ?? 0;
    this.body = init.body ?? null;
    this.requestId = init.requestId ?? null;
    this.method = init.method;
    this.path = init.path;
    this.url = init.url;
  }
}

/** True for the rejection of a call whose `AbortSignal` fired (not for a client timeout). */
export function isAbortError(err: unknown): boolean {
  return (
    typeof err === "object" && err !== null && (err as { name?: unknown }).name === "AbortError"
  );
}

const TZ_DESIGNATOR = /(?:[zZ]|[+-]\d{2}(?::?\d{2})?)$/;

/**
 * The wire form of a replay instant. Epoch ms and Dates become `Z`-suffixed UTC
 * (`2022-04-21T16:00:00.000Z`); strings must carry a timezone and are sent unchanged.
 *
 * @throws RangeError for a non-finite or out-of-range time, or a string without a timezone.
 */
export function toUtcIso(t: UtcInstant): string {
  if (typeof t === "string") {
    const value = t.trim();
    if (!TZ_DESIGNATOR.test(value) || Number.isNaN(Date.parse(value))) {
      throw new RangeError(
        `expected an ISO 8601 time with a timezone (e.g. 2022-04-21T16:00:00Z), got "${t}"`,
      );
    }
    return value;
  }
  const ms = typeof t === "number" ? t : t.getTime();
  if (!Number.isFinite(ms)) throw new RangeError(`invalid time: ${String(t)}`);
  return new Date(ms).toISOString(); // RangeError beyond ±8.64e15 ms
}

/** `raw` without surrounding whitespace and trailing slashes; `undefined` gives the default. */
export function resolveBaseUrl(raw: string | undefined): string {
  return (raw ?? DEFAULT_API_BASE_URL).trim().replace(/\/+$/, "");
}

function isErrorBody(value: unknown): value is ErrorBody {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return typeof v.error === "string" && typeof v.message === "string";
}

function isHealthResponse(value: unknown): value is HealthResponse {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return typeof v.status === "string" && Array.isArray(v.stages);
}

function isMediumSource(value: string | null): value is MediumSource {
  return value === "llm" || value === "fallback";
}

function fillPath(template: string, params: Record<string, string | number> = {}): string {
  return template.replace(/\{(\w+)\}/g, (_match, name: string) => {
    const value = params[name];
    if (value === undefined) throw new Error(`missing path parameter "${name}" for ${template}`);
    return encodeURIComponent(String(value));
  });
}

function buildQuery(query: object | undefined): string {
  if (query === undefined) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null) continue;
    params.append(key, String(value));
  }
  const qs = params.toString();
  return qs === "" ? "" : `?${qs}`;
}

function parseJson(text: string): { ok: true; value: unknown } | { ok: false } {
  try {
    return { ok: true, value: JSON.parse(text) };
  } catch {
    return { ok: false };
  }
}

interface ErrorExtra {
  status?: number;
  body?: ErrorBody | null;
  requestId?: string | null;
  cause?: unknown;
}

interface CallInit<N extends RouteName> extends RequestOptions {
  pathParams?: Record<string, string | number>;
  query?: RouteQuery<N>;
  /** JSON request body, already in wire form. */
  body?: unknown;
  /** Accept a non-2xx response whose JSON passes this check as the result (GET /health 503). */
  acceptError?: (status: number, json: unknown) => boolean;
}

export interface ApiClientOptions {
  /** API base URL; default `VITE_API_BASE_URL`, else `http://localhost:8000`. */
  baseUrl?: string;
  /** `fetch` implementation; default the global `fetch`, looked up on each call. */
  fetch?: typeof fetch;
  /** Default timeout of The Medium's calls; default `DEFAULT_MEDIUM_TIMEOUT_MS`. */
  mediumTimeoutMs?: number;
}

export type ApiClient = ReturnType<typeof createApiClient>;

/**
 * An API client. Pass a base URL or options; with neither, the base URL is `VITE_API_BASE_URL`
 * (else `http://localhost:8000`).
 */
export function createApiClient(options: string | ApiClientOptions = {}) {
  const opts: ApiClientOptions = typeof options === "string" ? { baseUrl: options } : options;
  const baseUrl = resolveBaseUrl(opts.baseUrl ?? import.meta.env.VITE_API_BASE_URL);
  const fetchImpl: typeof fetch = opts.fetch ?? ((input, init) => globalThis.fetch(input, init));
  const mediumTimeoutMs = opts.mediumTimeoutMs ?? DEFAULT_MEDIUM_TIMEOUT_MS;

  async function call<N extends RouteName>(
    name: N,
    init: CallInit<N> = {},
  ): Promise<{ data: RouteResponse<N>; headers: Headers }> {
    const { method, path } = API_ROUTES[name];
    const url = `${baseUrl}${fillPath(path, init.pathParams)}${buildQuery(init.query)}`;
    const fail = (kind: ApiErrorKind, message: string, extra: ErrorExtra = {}) =>
      new ApiError({ kind, message: `${method} ${path} ${message}`, method, path, url, ...extra });

    // One controller carries both the caller's signal and the timeout.
    const controller = new AbortController();
    const { signal, timeoutMs } = init;
    const forwardAbort = () => controller.abort(signal?.reason);
    if (signal?.aborted) forwardAbort();
    else signal?.addEventListener("abort", forwardAbort, { once: true });
    let timedOut = false;
    const timer =
      timeoutMs === undefined
        ? undefined
        : setTimeout(() => {
            timedOut = true;
            controller.abort();
          }, timeoutMs);

    const headers: Record<string, string> = { Accept: "application/json" };
    if (init.body !== undefined) headers["Content-Type"] = "application/json";

    let response: Response;
    let text: string;
    try {
      response = await fetchImpl(url, {
        method,
        headers,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
        signal: controller.signal,
      });
      text = await response.text();
    } catch (err) {
      if (timedOut) throw fail("timeout", `timed out after ${timeoutMs} ms`, { cause: err });
      if (signal?.aborted) throw err;
      throw fail("network", `failed: no response from ${baseUrl || "the page origin"}`, {
        cause: err,
      });
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", forwardAbort);
    }

    const parsed = parseJson(text);
    const headerRequestId = response.headers.get("X-Request-ID");
    if (response.ok || (parsed.ok && init.acceptError?.(response.status, parsed.value))) {
      if (!parsed.ok) {
        const type = response.headers.get("Content-Type") ?? "no content type";
        throw fail("invalid_response", `returned HTTP ${response.status} without JSON (${type})`, {
          status: response.status,
          requestId: headerRequestId,
        });
      }
      return { data: parsed.value as RouteResponse<N>, headers: response.headers };
    }

    const body = parsed.ok && isErrorBody(parsed.value) ? parsed.value : null;
    const detail = body
      ? ` (${body.error}): ${body.message}`
      : response.statusText
        ? ` ${response.statusText}`
        : "";
    throw fail("http", `failed with HTTP ${response.status}${detail}`, {
      status: response.status,
      body,
      requestId: body?.request_id ?? headerRequestId,
    });
  }

  async function medium(
    name: "postMediumAlert" | "postMediumAsk",
    body: unknown,
    { signal, timeoutMs = mediumTimeoutMs }: RequestOptions,
  ): Promise<MediumReply> {
    const { data, headers } = await call(name, { body, signal, timeoutMs });
    const headerSource = headers.get("X-Medium-Source");
    return {
      message: data,
      source: isMediumSource(headerSource) ? headerSource : data.source,
      fallbackReason: headers.get("X-Medium-Fallback-Reason"),
    };
  }

  return {
    /** The base URL requests go to (`""`: same origin). */
    baseUrl,

    /** `GET /health`. Resolves for `ok` (200) and for `starting` / `degraded` (503). */
    async health(options: RequestOptions = {}): Promise<HealthResponse> {
      const { data } = await call("health", {
        ...options,
        acceptError: (status, json) => status === 503 && isHealthResponse(json),
      });
      return data;
    },

    /** `GET /stages`: the loaded stages and the one the app opens on. */
    async listStages(options: RequestOptions = {}): Promise<StagesResponse> {
      return (await call("listStages", options)).data;
    },

    /** `GET /stages/{stage}/bundle`: everything the frontend preloads once per stage. */
    async getBundle(stage: number, options: RequestOptions = {}): Promise<StageBundle> {
      return (await call("getBundle", { ...options, pathParams: { stage } })).data;
    },

    /** `GET /replay/state`: telemetry frame, traffic light and recent events at `tUtc`. */
    async getReplayState(
      stage: number,
      tUtc: UtcInstant,
      options: RequestOptions = {},
    ): Promise<ReplayState> {
      const query: RouteQuery<"getReplayState"> = { stage, t_utc: toUtcIso(tUtc) };
      return (await call("getReplayState", { ...options, query })).data;
    },

    /** `GET /seismicity`: statistics (default) or events over `[tFrom, tTo]`. */
    async getSeismicity(
      stage: number,
      tFrom: UtcInstant,
      tTo: UtcInstant,
      { minQuality, mode, limit, ...options }: SeismicityOptions = {},
    ): Promise<SeismicityResponse> {
      const query: RouteQuery<"getSeismicity"> = {
        stage,
        t_from: toUtcIso(tFrom),
        t_to: toUtcIso(tTo),
        min_quality: minQuality,
        mode,
        limit,
      };
      return (await call("getSeismicity", { ...options, query })).data;
    },

    /** `GET /fault-planes`: fitted planes and their angle to the published reference plane. */
    async getFaultPlanes(
      stage: number,
      options: RequestOptions = {},
    ): Promise<FaultPlanesResponse> {
      const query: RouteQuery<"getFaultPlanes"> = { stage };
      return (await call("getFaultPlanes", { ...options, query })).data;
    },

    /** `POST /slip`: slip tendency band and ΔCFS on one plane at a bottomhole pressure. */
    async postSlip(body: SlipInput, options: RequestOptions = {}): Promise<SlipAssessment> {
      return (await call("postSlip", { ...options, body })).data;
    },

    /** `GET /slip/replay`: slip assessment of every fitted plane at the replay instant. */
    async getSlipReplay(
      stage: number,
      tUtc: UtcInstant,
      scenario?: Scenario,
      { mu, ...options }: SlipReplayOptions = {},
    ): Promise<SlipAssessment[]> {
      const query: RouteQuery<"getSlipReplay"> = { stage, t_utc: toUtcIso(tUtc), scenario, mu };
      return (await call("getSlipReplay", { ...options, query })).data;
    },

    /** `POST /alerts/detect`: alert triggers over the replay interval `(t_prev_utc, t_utc]`. */
    async detectAlerts(
      input: AlertDetectInput,
      options: RequestOptions = {},
    ): Promise<AlertTrigger[]> {
      const body: WithOptional<RouteBody<"detectAlerts">, "scenario"> = {
        ...input,
        t_prev_utc: toUtcIso(input.t_prev_utc),
        t_utc: toUtcIso(input.t_utc),
      };
      return (await call("detectAlerts", { ...options, body })).data;
    },

    /**
     * `POST /forecast`: expected N(≥m) and P(M ≥ m) for an added volume, from the data up to
     * `t_utc`, plus the post-shut-in Omori decay. Thin data is a 200 with a non-`ok` `status`.
     */
    async postForecast(input: ForecastInput, options: RequestOptions = {}): Promise<ForecastResult> {
      const body: RouteBody<"postForecast"> = { ...input, t_utc: toUtcIso(input.t_utc) };
      return (await call("postForecast", { ...options, body })).data;
    },

    /** `GET /debrief/timeline`: the annotated timeline of a stage (key moments and level changes). */
    async getDebriefTimeline(stage: number, options: RequestOptions = {}): Promise<TimelineEntry[]> {
      const query: RouteQuery<"getDebriefTimeline"> = { stage };
      return (await call("getDebriefTimeline", { ...options, query })).data;
    },
    /**
     * `POST /medium/report`: The Medium drafts the post-job report of a stage from tool results.
     * The response carries the Markdown, its citations and the three checks. Slow (several tool
     * calls), so it uses the Medium timeout unless `timeoutMs` is given.
     */
    async postMediumReport(
      stage: number,
      { timeoutMs = mediumTimeoutMs, ...options }: RequestOptions = {},
    ): Promise<ReportResponse> {
      const body: RouteBody<"postMediumReport"> = { stage };
      return (await call("postMediumReport", { ...options, body, timeoutMs })).data;
    },
    /** `GET /provenance`: datasets, clock offset, stress sources, alignment result. */
    async getProvenance(
      stage?: number | null,
      options: RequestOptions = {},
    ): Promise<ProvenanceInfo> {
      const query: RouteQuery<"getProvenance"> = { stage };
      return (await call("getProvenance", { ...options, query })).data;
    },

    /** `POST /medium/alert`: The Medium's message for a trigger from `detectAlerts`. */
    async postMediumAlert(
      trigger: AlertTrigger,
      options: RequestOptions = {},
    ): Promise<MediumReply> {
      const body: RouteBody<"postMediumAlert"> = trigger;
      return medium("postMediumAlert", body, options);
    },

    /** `POST /medium/ask`: The Medium's answer to an operator question at a replay instant. */
    async postMediumAsk(
      input: MediumAskInput,
      options: RequestOptions = {},
    ): Promise<MediumReply> {
      const body: WithOptional<RouteBody<"postMediumAsk">, "scenario"> = {
        ...input,
        t_utc: toUtcIso(input.t_utc),
      };
      return medium("postMediumAsk", body, options);
    },
  };
}

/** The app-wide client (base URL from `VITE_API_BASE_URL`). */
export const api = createApiClient();
