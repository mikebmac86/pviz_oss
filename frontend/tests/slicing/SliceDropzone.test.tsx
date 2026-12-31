// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/SliceDropzone.tsx: the slice form refuses incomplete input, sends a request the API
// accepts, waits for the job, and keeps one idempotency key across a retry.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { checkAgainst } from "../contract/schemaCheck";

const slicesApi = vi.hoisted(() => ({
  getSliceCapabilities: vi.fn(),
  submitSliceJob: vi.fn(),
  getSliceJob: vi.fn(),
}));
const jobsApi = vi.hoisted(() => ({ listJobs: vi.fn() }));
vi.mock("@/lib/api/slices", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/slices")>()),
  ...slicesApi,
}));
vi.mock("@/lib/api/jobs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/jobs")>()),
  listJobs: jobsApi.listJobs,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/slices" }));

import { SliceDropzone } from "@/components/slicing/SliceDropzone";
import { SLICE_MODES } from "@/config/sliceModes";
import type { SliceResultManifest } from "@/types/slicing";

const contract = JSON.parse(readFileSync(resolve(process.cwd(), "../tests/contract/slice_params.schema.json"), "utf-8"));

function manifest(status: SliceResultManifest["status"], extra: Partial<SliceResultManifest> = {}): SliceResultManifest {
  return { sliceJobId: "s1", status, artifacts: [], ...extra };
}

async function chooseMode(label: string) {
  await userEvent.setup().selectOptions(screen.getByLabelText("Slicing mode"), screen.getByRole("option", { name: label }));
}

const generate = () => userEvent.setup().click(screen.getByRole("button", { name: "Generate slices" }));

beforeEach(() => {
  for (const f of Object.values(slicesApi)) f.mockReset();
  jobsApi.listJobs.mockReset().mockResolvedValue({ items: [] });
  slicesApi.getSliceCapabilities.mockResolvedValue({ availableSliceIds: SLICE_MODES.flatMap((m) => m.slices) });
});

describe("required input", () => {
  it("refuses blast radius without a target node, then sends it once one is given", async () => {
    slicesApi.submitSliceJob.mockResolvedValue(manifest("complete"));
    render(<SliceDropzone initialJobId="job-1" />);
    await chooseMode("Blast Radius");
    await generate();
    expect(await screen.findByText("Fix required fields.")).toBeInTheDocument();
    expect(slicesApi.submitSliceJob).not.toHaveBeenCalled();

    await userEvent.setup().type(screen.getByLabelText(/Target node ID/), "src/app.ts");
    await generate();
    await waitFor(() => expect(slicesApi.submitSliceJob).toHaveBeenCalledTimes(1));
    const [payload] = slicesApi.submitSliceJob.mock.calls[0];
    expect(payload).toMatchObject({ bundleJobId: "job-1", mode: "blast-radius", slices: ["blast-radius"] });
    // what the form sent is what the API's model accepts
    const params = JSON.parse(JSON.stringify(payload.paramsBySlice));
    expect(checkAgainst(contract.slices["blast-radius"].schema, params["blast-radius"])).toEqual([]);
    expect(await screen.findByText("Slicing complete.")).toBeInTheDocument();
  });

  it("disables a mode the server cannot run", async () => {
    slicesApi.getSliceCapabilities.mockResolvedValue({ availableSliceIds: ["node-summary", "node-list"] });
    render(<SliceDropzone initialJobId="job-1" />);
    expect(await screen.findByRole("option", { name: "Hubs (not available)" })).toBeDisabled();
    expect(screen.getByRole("option", { name: "Nodes" })).toBeEnabled();
  });

  it("refuses a mode chosen before the server said it cannot run it", async () => {
    let answer: (v: { availableSliceIds: string[] }) => void = () => undefined;
    slicesApi.getSliceCapabilities.mockReturnValue(new Promise((r) => (answer = r)));
    render(<SliceDropzone initialJobId="job-1" />);
    await chooseMode("Hubs");
    await act(async () => answer({ availableSliceIds: ["node-summary", "node-list"] }));
    await generate();
    expect((await screen.findAllByText("This mode is not available on this server.")).length).toBeGreaterThan(0);
    expect(slicesApi.submitSliceJob).not.toHaveBeenCalled();
  });
});

describe("waiting for the job", () => {
  it("polls a queued job until it completes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    slicesApi.submitSliceJob.mockResolvedValue(manifest("queued"));
    slicesApi.getSliceJob.mockResolvedValueOnce(manifest("running")).mockResolvedValueOnce(manifest("complete"));
    render(<SliceDropzone initialJobId="job-1" />);
    await generate();
    expect(await screen.findByText("Queued. Waiting for a free slicer slot…")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(await screen.findByText("Slicing…")).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(await screen.findByText("Slicing complete.")).toBeInTheDocument();
    expect(slicesApi.getSliceJob).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });

  it("says when the source analysis has expired", async () => {
    slicesApi.submitSliceJob.mockResolvedValue(manifest("failed", { errorCode: "ARTIFACT_EXPIRED" }));
    render(<SliceDropzone initialJobId="job-1" />);
    await generate();
    expect(await screen.findByText("The source analysis has expired.")).toBeInTheDocument();
  });
});

describe("refusals and retries", () => {
  it("shows the API's refusal", async () => {
    slicesApi.submitSliceJob.mockRejectedValue({
      status: 409, code: "job_not_completed", message: "The analysis has not completed yet.", extra: {},
    });
    render(<SliceDropzone initialJobId="job-1" />);
    await generate();
    expect((await screen.findAllByText("The analysis has not completed yet.")).length).toBeGreaterThan(0);
  });

  it("retries a request lost to the network with the same idempotency key", async () => {
    slicesApi.submitSliceJob
      .mockRejectedValueOnce({ status: 0, code: "network_error", message: "Could not reach the server.", extra: {} })
      .mockResolvedValueOnce(manifest("complete"));
    render(<SliceDropzone initialJobId="job-1" />);
    await generate();
    expect((await screen.findAllByText("Could not reach the server.")).length).toBeGreaterThan(0);
    await generate();
    await waitFor(() => expect(slicesApi.submitSliceJob).toHaveBeenCalledTimes(2));
    const [first, second] = slicesApi.submitSliceJob.mock.calls;
    expect(second[1]).toBe(first[1]);
  });

  it("uses a new key once the request was answered for good", async () => {
    slicesApi.submitSliceJob.mockResolvedValue(manifest("complete"));
    render(<SliceDropzone initialJobId="job-1" />);
    await generate();
    await screen.findByText("Slicing complete.");
    await generate();
    await waitFor(() => expect(slicesApi.submitSliceJob).toHaveBeenCalledTimes(2));
    const [first, second] = slicesApi.submitSliceJob.mock.calls;
    expect(second[1]).not.toBe(first[1]);
  });
});
