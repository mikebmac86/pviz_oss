// SPDX-License-Identifier: AGPL-3.0-only
// Shared test setup: DOM matchers (toBeInTheDocument, toHaveTextContent, ...) and a clean DOM after each test.
import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => {
  cleanup();
});
