import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client";
import type { StagesResponse } from "../api/types";
import { useStages, type StagesClient } from "./useStages";

const STAGES: StagesResponse = {
  default_stage: 3,
  stages: [
    {
      stage: 3,
      t_start_utc: "2022-04-21T11:48:22Z",
      t_end_utc: "2022-04-24T15:00:00Z",
      t_demo_start_utc: "2022-04-21T16:30:00Z",
      telemetry_start_utc: "2022-04-21T11:48:22Z",
      telemetry_end_utc: "2022-04-21T17:09:00Z",
      catalogue_start_utc: "2022-04-21T12:00:00Z",
      catalogue_end_utc: "2022-04-24T15:00:00Z",
      n_ingested: 10,
      n_replay_events: 9,
    },
  ],
};

describe("useStages", () => {
  it("loads GET /stages once with an abort signal", async () => {
    const listStages = vi.fn<StagesClient["listStages"]>(() => Promise.resolve(STAGES));
    const client: StagesClient = { listStages };

    const { result } = renderHook(() => useStages({ client }));
    expect(result.current.loading).toBe(true);
    expect(result.current.stages).toBeNull();
    await waitFor(() => expect(result.current.stages?.default_stage).toBe(3));
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBeNull();
    expect(listStages).toHaveBeenCalledTimes(1);
    expect(listStages.mock.calls[0]?.[0]?.signal).toBeInstanceOf(AbortSignal);
  });

  it("reports a failure without throwing and loads again on retry", async () => {
    const failure = new ApiError({
      kind: "timeout",
      message: "timed out",
      method: "GET",
      path: "/stages",
      url: "http://localhost:8000/stages",
    });
    const listStages = vi
      .fn<StagesClient["listStages"]>()
      .mockRejectedValueOnce(failure)
      .mockResolvedValue(STAGES);
    const client: StagesClient = { listStages };

    const { result } = renderHook(() => useStages({ client }));
    await waitFor(() => expect(result.current.error).toBe(failure));
    expect(result.current.stages).toBeNull();
    expect(result.current.loading).toBe(false);

    act(() => result.current.retry());
    expect(result.current.loading).toBe(true);
    await waitFor(() => expect(result.current.stages?.default_stage).toBe(3));
    expect(result.current.error).toBeNull();
  });
});
