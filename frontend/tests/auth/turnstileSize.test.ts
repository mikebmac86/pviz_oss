// SPDX-License-Identifier: AGPL-3.0-only
// The Turnstile widget must fit its box: "flexible" is at least 300 px wide, so a narrower box gets the compact one.
import { describe, expect, it } from "vitest";

import { FLEXIBLE_MIN_WIDTH, widgetSize } from "@/components/auth/TurnstileChallenge";

describe("widgetSize", () => {
  it("uses the flexible widget when the box is at least 300 px wide", () => {
    expect(widgetSize(FLEXIBLE_MIN_WIDTH)).toBe("flexible");
    expect(widgetSize(448)).toBe("flexible");
  });

  it("uses the compact widget in a narrower box (a 320 px phone inside a padded card)", () => {
    expect(widgetSize(240)).toBe("compact");
    expect(widgetSize(299)).toBe("compact");
  });

  it("keeps flexible when the width is not known yet", () => {
    expect(widgetSize(0)).toBe("flexible");
  });
});
