/**
 * Names for the API contract types generated in `src/types/api.d.ts` (`npm run gen:types`).
 *
 * Every type here is an alias of, or derived from, a generated type: the Pydantic models in
 * `core/shutin_core/schemas.py` stay the single source of truth (tech.md rule 2, Requirement 10.3).
 * Never declare a contract field by hand; regenerate instead.
 */
import type { components, paths } from "../types/api";

type Schemas = components["schemas"];

// --- Schema aliases (one per component schema) -------------------------------------------------
export type AlertDetectRequest = Schemas["AlertDetectRequest"];
export type AlertTrigger = Schemas["AlertTrigger"];
export type AlignmentResult = Schemas["AlignmentResult"];
export type BValueResult = Schemas["BValueResult"];
export type ErrorBody = Schemas["ErrorBody"];
export type FaultPlane = Schemas["FaultPlane"];
export type FaultPlanesResponse = Schemas["FaultPlanesResponse"];
export type FieldError = Schemas["FieldError"];
export type ForecastMagnitudeRow = Schemas["ForecastMagnitudeRow"];
export type ForecastRequest = Schemas["ForecastRequest"];
export type ForecastResult = Schemas["ForecastResult"];
export type HealthResponse = Schemas["HealthResponse"];
export type InsufficientData = Schemas["InsufficientData"];
export type KeyMoment = Schemas["KeyMoment"];
export type MediumMessage = Schemas["MediumMessage"];
export type MediumQuestionRequest = Schemas["MediumQuestionRequest"];
export type OmoriCurvePoint = Schemas["OmoriCurvePoint"];
export type ProvenanceInfo = Schemas["ProvenanceInfo"];
export type QualityTier = Schemas["QualityTier"];
export type ReferencePlane = Schemas["ReferencePlane"];
export type ReportRequest = Schemas["ReportRequest"];
export type ReportResponse = Schemas["ReportResponse"];
export type ReportResult = Schemas["ReportResult"];
export type ReplayState = Schemas["ReplayState"];
export type SeismicEvent = Schemas["SeismicEvent"];
export type SeismicStats = Schemas["SeismicStats"];
export type SeismicityResponse = Schemas["SeismicityResponse"];
export type Severity = Schemas["Severity"];
export type SlipAssessment = Schemas["SlipAssessment"];
export type SlipRequest = Schemas["SlipRequest"];
export type StageBundle = Schemas["StageBundle"];
export type StageSummary = Schemas["StageSummary"];
export type StagesResponse = Schemas["StagesResponse"];
export type TelemetryFrame = Schemas["TelemetryFrame"];
export type TimelineEntry = Schemas["TimelineEntry"];
export type ToolCitation = Schemas["ToolCitation"];
export type TrafficLightConfig = Schemas["TrafficLightConfig"];
export type TrafficLightLevel = Schemas["TrafficLightLevel"];
export type TrafficLightState = Schemas["TrafficLightState"];
export type WellTrajectoryPoint = Schemas["WellTrajectoryPoint"];

// --- Enumerations used as arguments ------------------------------------------------------------
/** σhmin scenario: `literature` (the default) or `isip_upper_bound` (ISIP-implied). */
export type Scenario = SlipRequest["scenario"];
/** Origin of a Medium message: the LLM or the rule-based fallback. */
export type MediumSource = MediumMessage["source"];
/** Worst location tier `GET /seismicity` includes. */
export type MinQuality = NonNullable<SeismicityResponse["min_quality"]>;
/** `GET /seismicity` mode: statistics or the event list. */
export type SeismicityMode = SeismicityResponse["mode"];

// --- Route-level types, derived from `paths` ---------------------------------------------------
export type ApiPath = keyof paths;
export type HttpMethod = "GET" | "POST";

/** The generated operation object of `method path` (`never` when the route has no such method). */
export type Operation<P extends ApiPath, M extends HttpMethod> = paths[P] extends {
  [K in Lowercase<M>]?: infer O;
}
  ? NonNullable<O>
  : never;

type JsonContent<T> = T extends { content: { "application/json": infer B } } ? B : never;

/** Body of the operation's HTTP 200 response. */
export type OkBody<O> = O extends { responses: { 200: infer R } } ? JsonContent<R> : never;
/** Query parameters of the operation (`never` when it takes none). */
export type QueryOf<O> = O extends { parameters: { query?: infer Q } } ? NonNullable<Q> : never;
/** JSON request body of the operation (`never` when it takes none). */
export type RequestBodyOf<O> = O extends { requestBody: infer B } ? JsonContent<B> : never;

/** `T` with the keys `K` optional (fields whose server-side default the client may omit). */
export type WithOptional<T, K extends keyof T> = Omit<T, K> & Partial<Pick<T, K>>;
