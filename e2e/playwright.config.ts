import { defineConfig, devices } from '@playwright/test';

// T-134: end-to-end tests of the critical partner journeys against the single-process e2e stack
// (backend/scripts/e2e_stack.py): real APIs, real worker, real database; a fake core platform and
// the reference customer client stand in for the family's side.
//
// The SPA must be built first:  cd frontend && flutter build web --dart-define=API_BASE_URL=http://localhost:8201
// Set E2E_REUSE=1 to run against a stack you started yourself.
const python =
  process.env.E2E_PYTHON ??
  (process.platform === 'win32' ? '.venv\\Scripts\\python.exe' : '.venv/bin/python');

export default defineConfig({
  testDir: './tests',
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false, // one stack, journeys that share it run one at a time
  workers: 1,
  retries: process.env.CI ? 1 : 0, // flake budget: under 1% (REQ-TEST-004); a retry is reported
  reporter: process.env.CI ? [['github'], ['html', { open: 'never' }]] : [['list']],
  use: {
    baseURL: 'http://localhost:8200',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1000 } } }],
  webServer: process.env.E2E_REUSE
    ? undefined
    : {
        command: `${python} scripts/e2e_stack.py`,
        cwd: '../backend',
        url: 'http://127.0.0.1:8204/health',
        timeout: 180_000,
        reuseExistingServer: !process.env.CI,
      },
});
