import { render, screen } from "@testing-library/react";
import { Tooltip } from "radix-ui";
import { describe, expect, it } from "vitest";

import { bandOption, toCsv } from "@/components/charts/options";
import { Sparkline } from "@/components/ui/kpi";
import { RatingBadge } from "@/components/ui/rating";

describe("chart data", () => {
  it("keeps a missing value empty, and neutralises spreadsheet formulas", () => {
    const csv = toCsv({ columns: ["Jour", "N"], rows: [["2026-12-01", null], ["=HYPERLINK(1)", 0]] });
    expect(csv.split("\r\n")).toEqual(['"Jour";"N"', '"2026-12-01";', `"'=HYPERLINK(1)";0`]);
  });

  it("says that a day has no data instead of showing a zero", () => {
    const option = bandOption([{ day: "2026-12-01", value: null, mean: null, low: null, high: null }]);
    const { formatter } = option.tooltip as { formatter: (i: { dataIndex: number }[]) => string };
    expect(formatter([{ dataIndex: 0 }])).toContain("aucune donnée");
  });
});

describe("KPI and rating", () => {
  it("breaks the sparkline around a day without data", () => {
    const values = [1, 2, null, 3, 4];
    const { container } = render(<Sparkline points={values.map((value, i) => ({ day: `2026-12-0${i + 1}`, value }))} />);
    expect(container.querySelector("path")?.getAttribute("d")?.match(/M/g)).toHaveLength(2);
  });

  it("shows letter and figure side by side, or says the claim is not rated", () => {
    const rating = { source_reliability: "B", credibility: 2, credibility_reason: "r", confidence: "moyenne", confidence_reason: "c" } as const;
    render(<Tooltip.Provider><RatingBadge rating={rating} /><RatingBadge rating={null} /></Tooltip.Provider>);
    expect(screen.getByLabelText("Cotation B2")).toBeInTheDocument();
    expect(screen.getByText("non cotée")).toBeInTheDocument();
  });
});
