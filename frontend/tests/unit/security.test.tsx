import { render, screen } from "@testing-library/react";
import { Tooltip } from "radix-ui";
import { describe, expect, it } from "vitest";

import { ClaimItem } from "@/components/qa/ClaimItem";
import type { AnswerClaim } from "@/lib/api";

const HOSTILE = '<img src=x onerror="alert(1)"><script>alert(2)</script>Le port <b>Oran</b>';

describe("collected content", () => {
  it("renders a claim containing HTML as plain text", () => {
    const claim: AnswerClaim = {
      text: HOSTILE,
      epistemic_status: "reported_claim",
      citations: [
        {
          chunk_id: "c1",
          document_id: "d1",
          title: "<script>alert(3)</script>",
          url: "javascript:alert(4)",
          source_id: "src",
          reliability: "B",
          excerpt: "<img src=y>",
        },
      ],
    };
    const { container } = render(
      <Tooltip.Provider>
        <ul>
          <ClaimItem claim={claim} number={() => 1} />
        </ul>
      </Tooltip.Provider>,
    );
    expect(screen.getByTestId("claim-text").textContent).toBe(HOSTILE);
    expect(container.querySelector("img, script, b")).toBeNull();
    // A non-http(s) URL is never turned into a link.
    expect(container.querySelector('a[href^="javascript"]')).toBeNull();
  });

  it("shows the verifier verdict next to the claim", () => {
    const claim: AnswerClaim = {
      text: "Le port d'Oran reste ouvert.",
      epistemic_status: "reported_claim",
      verdict: "supported",
      citations: [],
    };
    render(
      <Tooltip.Provider>
        <ul>
          <ClaimItem claim={claim} number={() => 1} />
        </ul>
      </Tooltip.Provider>,
    );
    expect(screen.getByText("supported")).toBeTruthy();
    expect(screen.getByTestId("claim-text").textContent).toBe("Le port d'Oran reste ouvert.");
  });
});
