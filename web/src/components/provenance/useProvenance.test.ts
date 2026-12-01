import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../../api/client";
import type { ProvenanceInfo } from "../../api/types";
import { useProvenance, type ProvenanceClient } from "./useProvenance";

function provenance(offsetH: number): ProvenanceInfo {
  return {
    datasets: ["DOE GDR submission 1379. CC-BY.", "DOE GDR submission 1558. CC-BY."],
    clock_offset_h: offsetH,
    stress_sources: {},
    alignment: {
      offset_h: offsetH,
      n_pre_start_30min: 0,
      n_post_start_30min: 10,
      pre_start_ratio: 0,
      passed: true,
    },
  };
}

describe("useProvenance", () => {
  it("loads the provenance of the stage and reloads on a stage change", async () => {
    const getProvenance = vi.fn<ProvenanceClient["getProvenance"]>((stage) =>
      Promise.resolve(provenance(-(stage ?? 0))),
    );
    const client: ProvenanceClient = { getProvenance };

    const { result, rerender } = renderHook(({ stage }) => useProvenance(stage, { client }), {
      initialProps: { stage: 3 },
    });
    expect(result.current.loading).toBe(true);
    await waitFor(() => expect(result.current.provenance?.clock_offset_h).toBe(-3));
    expect(result.current.loading).toBe(false);

    rerender({ stage: 2 });
    expect(result.current.provenance).toBeNull();
    await waitFor(() => expect(result.current.provenance?.clock_offset_h).toBe(-2));
    expect(getProvenance.mock.calls.map(([stage]) => stage)).toEqual([3, 2]);
    expect(getProvenance.mock.calls[0]?.[1]?.signal).toBeInstanceOf(AbortSignal);
  });

  it("reports a failure without throwing and loads again on retry", async () => {
    const failure = new ApiError({
      kind: "network",
      message: "network down",
      method: "GET",
      path: "/provenance",
      url: "http://localhost:8000/provenance?stage=3",
    });
    const getProvenance = vi
      .fn<ProvenanceClient["getProvenance"]>()
      .mockRejectedValueOnce(failure)
      .mockResolvedValue(provenance(-5));
    const client: ProvenanceClient = { getProvenance };

    const { result } = renderHook(() => useProvenance(3, { client }));
    await waitFor(() => expect(result.current.error).toBe(failure));
    expect(result.current.provenance).toBeNull();
    expect(result.current.loading).toBe(false);

    act(() => result.current.retry());
    await waitFor(() => expect(result.current.provenance?.clock_offset_h).toBe(-5));
    expect(result.current.error).toBeNull();
  });
});
