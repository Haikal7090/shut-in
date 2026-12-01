import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../../api/client";
import type { FaultPlanesResponse } from "../../api/types";
import { useFaultPlanes, type FaultPlanesClient } from "./useFaultPlanes";

function response(stage: number): FaultPlanesResponse {
  return {
    stage,
    planes: [],
    reference: { strike_deg: 15, dip_deg: 80, source: "Brisson & Lecampion (2026)" },
    angle_to_reference_deg: {},
    within_tolerance: {},
    plane_tolerance_deg: 30,
  };
}

describe("useFaultPlanes", () => {
  it("loads the planes of the stage and reloads on a stage change", async () => {
    const getFaultPlanes = vi.fn((stage: number) => Promise.resolve(response(stage)));
    const client: FaultPlanesClient = { getFaultPlanes };

    const { result, rerender } = renderHook(({ stage }) => useFaultPlanes(stage, { client }), {
      initialProps: { stage: 3 },
    });
    expect(result.current.loading).toBe(true);
    await waitFor(() => expect(result.current.faultPlanes?.stage).toBe(3));
    expect(result.current.loading).toBe(false);

    rerender({ stage: 2 });
    expect(result.current.faultPlanes).toBeNull();
    await waitFor(() => expect(result.current.faultPlanes?.stage).toBe(2));
    expect(getFaultPlanes.mock.calls.map(([stage]) => stage)).toEqual([3, 2]);
  });

  it("reports a failure without throwing and loads again on retry", async () => {
    const failure = new ApiError({
      kind: "network",
      message: "network down",
      method: "GET",
      path: "/fault-planes",
      url: "http://localhost:8000/fault-planes?stage=3",
    });
    const getFaultPlanes = vi
      .fn<FaultPlanesClient["getFaultPlanes"]>()
      .mockRejectedValueOnce(failure)
      .mockResolvedValue(response(3));

    const client: FaultPlanesClient = { getFaultPlanes };

    const { result } = renderHook(() => useFaultPlanes(3, { client }));
    await waitFor(() => expect(result.current.error).toBe(failure));
    expect(result.current.faultPlanes).toBeNull();

    act(() => result.current.retry());
    await waitFor(() => expect(result.current.faultPlanes?.stage).toBe(3));
    expect(result.current.error).toBeNull();
  });
});
