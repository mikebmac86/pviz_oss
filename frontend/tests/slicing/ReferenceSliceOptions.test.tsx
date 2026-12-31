// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { createRef } from "react";

import {
  DEFAULT_REFERENCE_STATE,
  ReferenceSliceOptions,
  buildReferenceParams,
} from "@/components/slicing/ReferenceSliceOptions";

describe("affected-tests candidate calls", () => {
  it("are left out by default and sent when the box is ticked", () => {
    const base = { ...DEFAULT_REFERENCE_STATE, query: "UserService.create" };
    // as the request travels (JSON drops undefined)
    const sent = JSON.parse(JSON.stringify(buildReferenceParams("affected-tests", base)));
    expect(sent["affected-tests"]).not.toHaveProperty("includeCandidates");
    expect(
      buildReferenceParams("affected-tests", { ...base, includeCandidates: true })["affected-tests"],
    ).toMatchObject({ includeCandidates: true });
  });

  it("have a checkbox only in the affected-tests mode", () => {
    const onChange = vi.fn();
    const props = { state: DEFAULT_REFERENCE_STATE, onChange, disabled: false, error: null, queryRef: createRef<HTMLInputElement>() };
    const { rerender } = render(<ReferenceSliceOptions mode="affected-tests" {...props} />);
    fireEvent.click(screen.getByLabelText(/Also follow candidate calls/));
    expect(onChange).toHaveBeenCalledWith({ ...DEFAULT_REFERENCE_STATE, includeCandidates: true });
    rerender(<ReferenceSliceOptions mode="call-diagnostics" {...props} />);
    expect(screen.queryByLabelText(/Also follow candidate calls/)).toBeNull();
  });
});
