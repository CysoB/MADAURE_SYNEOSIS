import { act, render, screen, waitFor } from "@testing-library/react";
import { type OnUrlUpdateFunction, withNuqsTestingAdapter } from "nuqs/adapters/testing";
import { describe, expect, it, vi } from "vitest";

import { eventParams, useAnalystContext } from "@/lib/context";

function Probe() {
  const [ctx, setCtx] = useAnalystContext();
  return (
    <div>
      <span data-testid="params">{JSON.stringify(eventParams(ctx))}</span>
      <button onClick={() => void setCtx({ country: ["DZ"], cat: ["protest"], entity: "e-1" })}>set</button>
    </div>
  );
}

describe("analyst context", () => {
  it("reads the URL into the shared context", () => {
    render(<Probe />, {
      wrapper: withNuqsTestingAdapter({
        searchParams: "?country=DZ,TN&from=2026-12-01T00:00:00.000Z&dateField=published",
      }),
    });
    const params = JSON.parse(screen.getByTestId("params").textContent ?? "{}");
    expect(params).toMatchObject({
      country: ["DZ", "TN"],
      date_from: "2026-12-01T00:00:00.000Z",
      date_field: "published",
    });
  });

  it("writes context changes back to the URL", async () => {
    const onUrlUpdate = vi.fn<OnUrlUpdateFunction>();
    render(<Probe />, { wrapper: withNuqsTestingAdapter({ onUrlUpdate }) });
    await act(async () => screen.getByText("set").click());
    await waitFor(() => expect(onUrlUpdate).toHaveBeenCalled());  // URL writes are batched
    const search = onUrlUpdate.mock.calls.at(-1)?.[0].searchParams;
    expect(search?.get("country")).toBe("DZ");
    expect(search?.get("cat")).toBe("protest");
    expect(search?.get("entity")).toBe("e-1");
  });
});
