import { defineConfig } from "@playwright/test";
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";

// The real server and dashboard run against a fake Google API on this machine,
// so these tests need no credentials and use no quota.
const root = path.resolve(__dirname, "..");
const python = process.env.PYTHON ?? path.join(root, process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python");
const GOOGLE = 18900;
const READY = 18901; // a server that already has a key
const FRESH = 18902; // a new installation without credentials

function server(name: string, port: number, env: string) {
  const home = path.join(__dirname, ".e2e", name);
  // Worker processes load this file again; only the first load may reset the data.
  if (!process.env.TEST_WORKER_INDEX) {
    rmSync(home, { recursive: true, force: true });
    mkdirSync(home, { recursive: true });
    writeFileSync(path.join(home, ".env"), env, { mode: 0o600 });
  }
  return {
    command: `"${python}" -m voice_studio.server`,
    url: `http://127.0.0.1:${port}/api/v1/health`,
    reuseExistingServer: false,
    env: {
      VOICE_STUDIO_HOME: root,
      VOICE_ENV_FILE: path.join(home, ".env"),
      VOICE_DATA_ROOT: path.join(home, "data"),
      VOICE_PORT: String(port),
      VOICE_DISABLE_KEYRING: "1",
      GOOGLE_GEMINI_BASE_URL: `http://127.0.0.1:${GOOGLE}`,
    },
  };
}

export default defineConfig({
  testDir: path.join(__dirname, "e2e"),
  outputDir: path.join(__dirname, "test-results"),
  fullyParallel: true,
  workers: 4,
  timeout: 30_000,
  expect: { timeout: 8_000 },
  use: { baseURL: `http://127.0.0.1:${READY}`, trace: "retain-on-failure" },
  webServer: [
    { command: `"${python}" "${path.join(root, "backend/tests/fake_google.py")}" ${GOOGLE}`, port: GOOGLE, reuseExistingServer: false },
    server("ready", READY, "GEMINI_API_KEY=test-key-0123456789-abcdefghij\n"),
    server("fresh", FRESH, ""),
  ],
});
