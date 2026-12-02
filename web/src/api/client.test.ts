import { describe, expect, expectTypeOf, it, vi } from "vitest";

import openapiText from "../../openapi.json?raw";

import {
  API_ROUTES,
  ApiError,
  createApiClient,
  DEFAULT_API_BASE_URL,
  isAbortError,
  resolveBaseUrl,
  toUtcIso,
  type RouteBody,
  type RouteResponse,
} from "./client";
import type {
  AlertDetectRequest,
  AlertTrigger,
  ErrorBody,
  FaultPlanesResponse,
  ForecastRequest,
  ForecastResult,
  HealthResponse,
  MediumMessage,
  MediumQuestionRequest,
  ProvenanceInfo,
  ReplayState,
  SeismicityResponse,
  SlipAssessment,
  SlipRequest,
  StageBundle,
  StagesResponse,
} from "./types";

const BASE = "http://api.test";
const T_MS = Date.UTC(2022, 3, 21, 16, 0, 0); // 2022-04-21T16:00:00Z

function jsonResponse(
  body: unknown,
  { status = 200, headers = {} }: { status?: number; headers?: Record<string, string> } = {},
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

/** A fetch mock that answers every request with `respond()`, and the client that uses it. */
function setup(respond: () => Response | Promise<Response> = () => jsonResponse({})) {
  const fetchMock = vi.fn<typeof fetch>(async () => respond());
  const api = createApiClient({ baseUrl: `${BASE}/`, fetch: fetchMock });
  const request = (i = 0) => {
    const [input, init] = fetchMock.mock.calls[i]!;
    return { url: String(input), init: init ?? {} };
  };
  return { api, fetchMock, request };
}

/** A fetch mock that never answers and rejects with the signal's reason when aborted. */
function hangingFetch() {
  return vi.fn<typeof fetch>(
    (_input, init) =>
      new Promise<Response>((_resolve, reject) => {
        const signal = init?.signal;
        signal?.addEventListener("abort", () => reject(signal.reason), { once: true });
      }),
  );
}

const MESSAGE: MediumMessage = {
  citations: [{ t_utc: "2022-04-21T16:00:00Z", tool: "get_replay_state", values: { mw: 1.26 } }],
  severity: "critical",
  source: "fallback",
  t_utc: "2022-04-21T16:00:00Z",
  text: "What: ...",
};

const TRIGGER: AlertTrigger = {
  detail: { level: "red" },
  kind: "tl_change",
  stage: 3,
  t_utc: "2022-04-21T16:00:00Z",
};

describe("toUtcIso", () => {
  it("sends epoch ms and Dates as Z-suffixed UTC", () => {
    expect(toUtcIso(T_MS)).toBe("2022-04-21T16:00:00.000Z");
    expect(toUtcIso(new Date(T_MS))).toBe("2022-04-21T16:00:00.000Z");
  });

  it("passes timezone-aware strings through and rejects naive or invalid times", () => {
    expect(toUtcIso("2022-04-21T11:00:00-05:00")).toBe("2022-04-21T11:00:00-05:00");
    expect(() => toUtcIso("2022-04-21T16:00:00")).toThrow(RangeError);
    expect(() => toUtcIso("not a time Z")).toThrow(RangeError);
    expect(() => toUtcIso(Number.NaN)).toThrow(RangeError);
  });
});

describe("resolveBaseUrl", () => {
  it("defaults to localhost:8000, trims trailing slashes, and keeps '' as same origin", () => {
    expect(resolveBaseUrl(undefined)).toBe(DEFAULT_API_BASE_URL);
    expect(resolveBaseUrl(" https://api.example.com// ")).toBe("https://api.example.com");
    expect(resolveBaseUrl("")).toBe("");
  });
});

describe("request URLs", () => {
  it("builds GET /replay/state with a Z timestamp from epoch ms", async () => {
    const { api, request } = setup();
    await api.getReplayState(3, T_MS);

    const { url, init } = request();
    expect(url).toBe(`${BASE}/replay/state?stage=3&t_utc=2022-04-21T16%3A00%3A00.000Z`);
    expect(init.method).toBe("GET");
    expect(init.headers).toEqual({ Accept: "application/json" });
    expect(init.body).toBeUndefined();
  });

  it("encodes an offset's '+' and sends scenario and mu to GET /slip/replay", async () => {
    const { api, request } = setup(() => jsonResponse([]));
    await api.getSlipReplay(3, "2022-04-21T18:00:00+02:00", "isip_upper_bound", { mu: 0.6 });

    const { url } = request();
    expect(url).toContain("t_utc=2022-04-21T18%3A00%3A00%2B02%3A00");
    const params = new URL(url).searchParams;
    expect(params.get("t_utc")).toBe("2022-04-21T18:00:00+02:00");
    expect(params.get("scenario")).toBe("isip_upper_bound");
    expect(params.get("mu")).toBe("0.6");
  });

  it("fills the stage path parameter of the bundle route", async () => {
    const { api, request } = setup();
    await api.getBundle(3);
    expect(request().url).toBe(`${BASE}/stages/3/bundle`);
  });

  it("omits null and undefined query parameters", async () => {
    const { api, request } = setup();
    await api.getSeismicity(2, T_MS, T_MS + 3_600_000, { minQuality: null, mode: "events" });
    const params = new URL(request().url).searchParams;
    expect([...params.keys()]).toEqual(["stage", "t_from", "t_to", "mode"]);
    expect(params.get("t_to")).toBe("2022-04-21T17:00:00.000Z");

    await api.getProvenance();
    expect(request(1).url).toBe(`${BASE}/provenance`);
  });

  it("rejects a naive time before sending anything", async () => {
    const { api, fetchMock } = setup();
    await expect(api.getReplayState(3, "2022-04-21T16:00:00")).rejects.toThrow(RangeError);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("request bodies", () => {
  it("posts JSON to /slip and leaves an omitted scenario to the server default", async () => {
    const { api, request } = setup();
    await api.postSlip({ stage: 3, plane_id: "Fault-0", p_bh_psi: 7_000 });

    const { url, init } = request();
    expect(url).toBe(`${BASE}/slip`);
    expect(init.method).toBe("POST");
    expect(init.headers).toEqual({
      Accept: "application/json",
      "Content-Type": "application/json",
    });
    expect(JSON.parse(init.body as string)).toEqual({
      stage: 3,
      plane_id: "Fault-0",
      p_bh_psi: 7_000,
    });
  });

  it("sends alert-detection times as Z-suffixed UTC and parses the triggers", async () => {
    const { api, request } = setup(() => jsonResponse([TRIGGER]));
    const triggers = await api.detectAlerts({
      stage: 3,
      t_prev_utc: T_MS,
      t_utc: new Date(T_MS + 60_000),
    });

    expect(triggers).toEqual([TRIGGER]);
    expect(JSON.parse(request().init.body as string)).toEqual({
      stage: 3,
      t_prev_utc: "2022-04-21T16:00:00.000Z",
      t_utc: "2022-04-21T16:01:00.000Z",
    });
  });

  it("posts a forecast with a Z-suffixed clock and parses the result", async () => {
    const forecast: ForecastResult = {
      status: "ok",
      t_utc: "2022-04-21T16:00:00Z",
      stage: 3,
      sigma: -0.66,
      b: 1.1,
      mc: -1.4,
      n_ge_mc: 3854,
      rows: [{ m: 1, expected_n_ge_m: 1.39, prob_m_ge: 0.75 }],
      v_inj_bbl_to_clock: 3200,
      v_add_bbl: 500,
      rate_bpm: 30,
      duration_min: 16.67,
      omori_status: "no_shut_in_yet",
      sources: { method: "shutin_core.forecast" },
    };
    const { api, request } = setup(() => jsonResponse(forecast));
    const result = await api.postForecast({
      stage: 3,
      t_utc: T_MS,
      v_add_bbl: 500,
      rate_bpm: 30,
      m_values: [1],
    });

    expect(result).toEqual(forecast);
    const { url, init } = request();
    expect(url).toBe(`${BASE}/forecast`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      stage: 3,
      t_utc: "2022-04-21T16:00:00.000Z",
      v_add_bbl: 500,
      rate_bpm: 30,
      m_values: [1],
    });
  });
});

describe("errors", () => {
  it("maps an ErrorBody response to ApiError with status, body and request id", async () => {
    const errorBody: ErrorBody = { error: "not_found", message: "Unknown stage 9", request_id: "r1" };
    const { api } = setup(() => jsonResponse(errorBody, { status: 404 }));

    const err = await api.getReplayState(9, T_MS).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    const apiError = err as ApiError;
    expect(apiError.kind).toBe("http");
    expect(apiError.status).toBe(404);
    expect(apiError.body).toEqual(errorBody);
    expect(apiError.requestId).toBe("r1");
    expect(apiError.path).toBe("/replay/state");
    expect(apiError.message).toContain("GET /replay/state failed with HTTP 404 (not_found)");
  });

  it("keeps the X-Request-ID header when the error body is not JSON", async () => {
    const { api } = setup(
      () => new Response("<html>Bad Gateway</html>", { status: 502, headers: { "X-Request-ID": "r2" } }),
    );
    const err = (await api.listStages().catch((e: unknown) => e)) as ApiError;
    expect(err).toMatchObject({ kind: "http", status: 502, body: null, requestId: "r2" });
  });

  it("reports a network failure and a non-JSON success body", async () => {
    const offline = createApiClient({
      baseUrl: BASE,
      fetch: () => Promise.reject(new TypeError("Failed to fetch")),
    });
    await expect(offline.listStages()).rejects.toMatchObject({ kind: "network", status: 0 });

    const { api } = setup(() => new Response("<!doctype html>", { status: 200 }));
    await expect(api.listStages()).rejects.toMatchObject({ kind: "invalid_response", status: 200 });
  });

  it("returns the health body on 503 but still rejects a non-JSON 503", async () => {
    const starting: HealthResponse = { status: "starting", stages: [] };
    const { api } = setup(() => jsonResponse(starting, { status: 503 }));
    await expect(api.health()).resolves.toEqual(starting);

    const { api: proxied } = setup(() => new Response("Service Unavailable", { status: 503 }));
    await expect(proxied.health()).rejects.toMatchObject({ kind: "http", status: 503 });
  });
});

describe("The Medium", () => {
  it("reads the source and fallback reason from the response headers", async () => {
    const { api } = setup(() =>
      jsonResponse(MESSAGE, {
        headers: { "X-Medium-Source": "fallback", "X-Medium-Fallback-Reason": "llm_timeout" },
      }),
    );
    const reply = await api.postMediumAlert(TRIGGER);
    expect(reply).toEqual({ message: MESSAGE, source: "fallback", fallbackReason: "llm_timeout" });
  });

  it("falls back to the body's source when the headers are not exposed", async () => {
    const { api, request } = setup(() => jsonResponse({ ...MESSAGE, source: "llm" }));
    const reply = await api.postMediumAsk({ stage: 3, t_utc: T_MS, question: "Is it moving?" });

    expect(reply.source).toBe("llm");
    expect(reply.fallbackReason).toBeNull();
    expect(JSON.parse(request().init.body as string)).toEqual({
      stage: 3,
      t_utc: "2022-04-21T16:00:00.000Z",
      question: "Is it moving?",
    });
  });

  it("rejects with a timeout ApiError when the server is too slow", async () => {
    const api = createApiClient({ baseUrl: BASE, fetch: hangingFetch(), mediumTimeoutMs: 10 });
    await expect(api.postMediumAlert(TRIGGER)).rejects.toMatchObject({
      kind: "timeout",
      status: 0,
      path: "/medium/alert",
    });
  });

  it("rethrows the caller's abort unchanged", async () => {
    const api = createApiClient({ baseUrl: BASE, fetch: hangingFetch() });
    const controller = new AbortController();
    const pending = api.postMediumAlert(TRIGGER, { signal: controller.signal });
    controller.abort();

    const err = await pending.catch((e: unknown) => e);
    expect(err).not.toBeInstanceOf(ApiError);
    expect(isAbortError(err)).toBe(true);
  });
});

describe("route coverage", () => {
  it("wraps every path and method in openapi.json", () => {
    const spec = JSON.parse(openapiText) as { paths: Record<string, Record<string, unknown>> };
    const documented = Object.entries(spec.paths)
      .flatMap(([path, ops]) => Object.keys(ops).map((m) => `${m.toUpperCase()} ${path}`))
      .sort();
    const wrapped = Object.values(API_ROUTES)
      .map((route) => `${route.method} ${route.path}`)
      .sort();
    expect(wrapped).toEqual(documented);
  });

  it("derives request and response types from the generated paths", () => {
    // Checked by `tsc -b` (tsconfig.test.json); a no-op at runtime.
    expectTypeOf<RouteResponse<"health">>().toEqualTypeOf<HealthResponse>();
    expectTypeOf<RouteResponse<"listStages">>().toEqualTypeOf<StagesResponse>();
    expectTypeOf<RouteResponse<"getBundle">>().toEqualTypeOf<StageBundle>();
    expectTypeOf<RouteResponse<"getReplayState">>().toEqualTypeOf<ReplayState>();
    expectTypeOf<RouteResponse<"getSeismicity">>().toEqualTypeOf<SeismicityResponse>();
    expectTypeOf<RouteResponse<"getFaultPlanes">>().toEqualTypeOf<FaultPlanesResponse>();
    expectTypeOf<RouteResponse<"postSlip">>().toEqualTypeOf<SlipAssessment>();
    expectTypeOf<RouteResponse<"getSlipReplay">>().toEqualTypeOf<SlipAssessment[]>();
    expectTypeOf<RouteResponse<"detectAlerts">>().toEqualTypeOf<AlertTrigger[]>();
    expectTypeOf<RouteResponse<"postForecast">>().toEqualTypeOf<ForecastResult>();
    expectTypeOf<RouteResponse<"getProvenance">>().toEqualTypeOf<ProvenanceInfo>();
    expectTypeOf<RouteResponse<"postMediumAlert">>().toEqualTypeOf<MediumMessage>();
    expectTypeOf<RouteResponse<"postMediumAsk">>().toEqualTypeOf<MediumMessage>();
    expectTypeOf<RouteBody<"postSlip">>().toEqualTypeOf<SlipRequest>();
    expectTypeOf<RouteBody<"detectAlerts">>().toEqualTypeOf<AlertDetectRequest>();
    expectTypeOf<RouteBody<"postForecast">>().toEqualTypeOf<ForecastRequest>();
    expectTypeOf<RouteBody<"postMediumAlert">>().toEqualTypeOf<AlertTrigger>();
    expectTypeOf<RouteBody<"postMediumAsk">>().toEqualTypeOf<MediumQuestionRequest>();
  });
});
