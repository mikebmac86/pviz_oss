// SPDX-License-Identifier: AGPL-3.0-only
// The component that hosts the 3D viewer: it builds the viewer inside one element, offers a file picker only where the
// page says so, loads a sample from the static files, and leaves nothing behind when it goes away.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { SAMPLES_BASE, SliceViewer } from "@/components/sliceviewer/SliceViewer";

const DIR = resolve(__dirname, "../../public/samples/slice-viewer");
const INDEX = [
  { file: "flask-blast-radius.json", type: "blast-radius", typeTitle: "Blast radius: what depends on a file", label: "flask · Flask", nodes: 55 },
  { file: "bookstack-dups.json", type: "duplicates", typeTitle: "Duplicated code: groups of copies", label: "bookstack · duplicates", nodes: 590, full: "bookstack-dups.full.json", fullNodes: 1169 },
];
let requested: string[] = [];

beforeEach(() => {
  requested = [];
  // jsdom has no canvas, no layout and no ResizeObserver
  const ctx = new Proxy({}, { get: (_t, n) => (n === "measureText" ? () => ({ width: 40 }) : () => {}), set: () => true });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(ctx as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ left: 0, top: 0, width: 800, height: 600, right: 800, bottom: 600, x: 0, y: 0, toJSON: () => ({}) });
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      requested.push(url);
      if (url.endsWith("/index.json")) return new Response(JSON.stringify(INDEX));
      const file = decodeURIComponent(url.split("/").pop() ?? "");
      return new Response(readFileSync(resolve(DIR, file), "utf8"));
    }),
  );
});

const at = (container: HTMLElement, id: string) => container.querySelector<HTMLElement>(`#${id}`)!;
const ready = (container: HTMLElement) => waitFor(() => expect(container.querySelectorAll("#sample option").length).toBeGreaterThan(1));

describe("SliceViewer", () => {
  it("on the public page has the samples and no way to load a file of your own", async () => {
    const { container } = render(<SliceViewer fileLoading={false} />);
    await ready(container);
    expect(requested[0]).toBe(`${SAMPLES_BASE}/index.json`);
    expect(at(container, "fileBlock").hidden).toBe(true);
    expect(at(container, "emptyHelp")).toHaveTextContent(/sign in to load your own/i);
    expect(container.querySelectorAll("#sample optgroup")).toHaveLength(2); // one heading per slice type
  });

  it("on the signed-in page also has the file picker", async () => {
    const { container } = render(<SliceViewer fileLoading />);
    await ready(container);
    expect(at(container, "fileBlock").hidden).toBe(false);
    expect(container.querySelector("input#file")).toBeInTheDocument();
  });

  it("loads a sample from the static files and shows it; a trimmed one offers Reduced and Full", async () => {
    const { container } = render(<SliceViewer fileLoading={false} />);
    await ready(container);
    const select = at(container, "sample") as HTMLSelectElement;
    select.value = "flask-blast-radius.json";
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => expect(at(container, "title")).toHaveTextContent(/blast radius/i));
    expect(requested).toContain(`${SAMPLES_BASE}/flask-blast-radius.json`);
    expect(at(container, "detailRow").hidden).toBe(true); // complete: nothing to choose

    select.value = "bookstack-dups.json";
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => expect(at(container, "title")).toHaveTextContent(/duplicated code/i));
    expect(at(container, "detailRow").hidden).toBe(false);
    const detail = at(container, "detail") as HTMLSelectElement;
    detail.value = "full";
    detail.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => expect(requested).toContain(`${SAMPLES_BASE}/bookstack-dups.full.json`));
  });

  it("says what went wrong when a sample cannot be fetched, and keeps working", async () => {
    const { container } = render(<SliceViewer fileLoading={false} />);
    await ready(container);
    vi.stubGlobal("fetch", vi.fn(async () => new Response("no", { status: 404 })));
    const select = at(container, "sample") as HTMLSelectElement;
    select.value = "flask-blast-radius.json";
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => expect(at(container, "message")).toHaveTextContent(/404/));
    expect(select.value).toBe(""); // picking the same sample again tries again
  });

  it("leaves nothing behind when it goes away", async () => {
    const { container, unmount } = render(<SliceViewer fileLoading />);
    await ready(container);
    const host = container.querySelector(".sv")!;
    unmount();
    expect(host.childElementCount).toBe(0);
  });
});
