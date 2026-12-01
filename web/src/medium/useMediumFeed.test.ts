import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ApiError, type MediumAskInput, type MediumReply, type RequestOptions } from "../api/client";
import { useMediumFeed, type MediumFeedClient, type UseMediumFeedOptions } from "./useMediumFeed";

const T0_MS = Date.UTC(2022, 3, 21, 18, 0, 0);

function reply(text: string): MediumReply {
  return {
    message: { t_utc: new Date(T0_MS).toISOString(), severity: "info", text, citations: [], source: "llm" },
    source: "llm",
    fallbackReason: null,
  };
}

interface AskCall {
  input: MediumAskInput;
  signal: AbortSignal | undefined;
  resolve: (value: MediumReply) => void;
  reject: (err: unknown) => void;
}

function pendingClient() {
  const calls: AskCall[] = [];
  const client: MediumFeedClient = {
    postMediumAsk: (input: MediumAskInput, options: RequestOptions = {}) =>
      new Promise<MediumReply>((resolve, reject) => {
        options.signal?.addEventListener("abort", () => reject(options.signal?.reason), { once: true });
        calls.push({ input, signal: options.signal, resolve, reject });
      }),
  };
  return { client, calls };
}

function setup() {
  const { client, calls } = pendingClient();
  const hook = renderHook((p: UseMediumFeedOptions) => useMediumFeed(p), {
    initialProps: { stage: 3, tMs: T0_MS, scenario: "isip_upper_bound", client },
  });
  return { ...hook, calls, client };
}

describe("useMediumFeed", () => {
  it("asks at the replay instant, one question at a time, and adds the answer on top", async () => {
    const { result, calls } = setup();
    act(() => result.current.append(reply("alert")));

    act(() => result.current.ask("  Why is the light yellow?  "));
    act(() => result.current.ask("A second question"));
    expect(calls).toHaveLength(1);
    expect(calls[0]!.input).toEqual({
      stage: 3,
      t_utc: T0_MS,
      question: "Why is the light yellow?",
      scenario: "isip_upper_bound",
    });
    expect(result.current.asking).toBe(true);

    await act(async () => calls[0]!.resolve(reply("answer")));
    expect(result.current.asking).toBe(false);
    expect(result.current.messages.map((m) => [m.kind, m.message.text])).toEqual([
      ["answer", "answer"],
      ["alert", "alert"],
    ]);
    expect(result.current.latest?.question).toBe("Why is the light yellow?");
  });

  it("says plainly, without numbers, when The Medium did not answer", async () => {
    const { result, calls } = setup();
    act(() => result.current.ask("Is Fault-1 close to slipping?"));
    const timeout = new ApiError({
      kind: "timeout",
      message: "POST /medium/ask timed out after 20000 ms",
      method: "POST",
      path: "/medium/ask",
      url: "http://api.test/medium/ask",
    });
    await act(async () => calls[0]!.reject(timeout));
    expect(result.current.asking).toBe(false);
    expect(result.current.askError).toMatch(/^The Medium did not answer \(/);
    expect(result.current.askError).not.toMatch(/\d/);
    expect(result.current.messages).toHaveLength(0);
  });

  it("clears the feed and abandons the question on a stage change", () => {
    const { result, calls, rerender, client } = setup();
    act(() => result.current.append(reply("stage 3 alert")));
    act(() => result.current.ask("Anything moving?"));

    rerender({ stage: 2, tMs: T0_MS, scenario: "literature", client });
    expect(result.current.messages).toHaveLength(0);
    expect(result.current.asking).toBe(false);
    expect(calls[0]!.signal?.aborted).toBe(true);
  });
});
