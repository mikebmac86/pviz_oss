// Unit and component tests (Vitest + Testing Library). `npm test` runs them once; CI runs them in the
// frontend job. Tests live in tests/ (not app/: every file there is a route to Next).
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: {
    alias: { "@": fileURLToPath(new URL("./", import.meta.url)) },
  },
  oxc: { jsx: { runtime: "automatic" } },
  test: {
    environment: "jsdom",
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}", "tests/sliceviewer/*.test.js"], // the 3D viewer's tests are plain JS, like the code they test
    restoreMocks: true,
    unstubGlobals: true,
    unstubEnvs: true,
    // Node 25 and later define a global `localStorage` that does not work without --localstorage-file and hides
    // jsdom's, so every test that touches storage failed on Node 26. The flag keeps Node's out of the workers.
    execArgv: ["--no-experimental-webstorage"],
    // `npm run test:coverage`: line coverage of the application code (not measured in CI).
    coverage: {
      provider: "v8",
      include: ["app/**/*.{ts,tsx}", "components/**/*.{ts,tsx}", "lib/**/*.{ts,tsx}"],
      exclude: ["**/*.generated.ts"], // data, not code: loading it "covers" every line
      reporter: ["text-summary", "json-summary", "text"],
      reportsDirectory: "coverage",
    },
  },
});
