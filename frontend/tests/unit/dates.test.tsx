import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ThreeDates } from "@/components/ui/dates";
import { formatUtc } from "@/lib/format";

describe("three dates", () => {
  it("keeps event, publication and collection dates distinct, in UTC", () => {
    render(
      <ThreeDates
        dates={{
          event_time: "2026-12-10T23:30:00+01:00",
          published_at: "2026-12-11T08:00:00Z",
          collected_at: null,
        }}
      />,
    );
    expect(screen.getByText("Événement")).toBeInTheDocument();
    expect(screen.getByTestId("date-event_time")).toHaveTextContent("2026-12-10 22:30 UTC");
    expect(screen.getByTestId("date-published_at")).toHaveTextContent("2026-12-11 08:00 UTC");
    expect(screen.getByTestId("date-collected_at")).toHaveTextContent("inconnue");
  });

  it("formats day-only and invalid values", () => {
    expect(formatUtc("2026-01-02T03:04:05Z", false)).toBe("2026-01-02");
    expect(formatUtc("not a date")).toBe("inconnue");
  });
});
