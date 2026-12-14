import { describe, expect, it } from 'vitest';
import { coverageReport } from '../src/coverage.js';

describe('coverage report', () => {
  it("counts the Core API's lines, lists the others, and counts the services reached", () => {
    const r = coverageReport(
      [
        { name: 'Core API', covered: 300, total: 1000 },
        { name: 'web app', covered: 0, total: 900 },
        { name: 'ingestion worker', missing: 'ENOTFOUND at /test/setup' },
        { name: 'notification service', covered: 20, total: 400 },
      ],
      ['run-2'],
    );
    expect(r.code).toEqual({
      covered: 300,
      total: 1000,
      basis:
        'Lines inside functions that ran between /test/setup and /test/report, counting only the Core API, ' +
        'the service behind the project API: Core API 300/1000. ' +
        'Also measured, not counted: web app 0/900, notification service 20/400. ' +
        'Not measured: ingestion worker (ENOTFOUND at /test/setup). ' +
        'Sessions running at the same time also count: run-2.',
    });
    expect(r.component).toEqual({
      covered: 2,
      total: 3,
      basis:
        'Services with at least one line run: Core API, notification service. Not reached: web app. ' +
        'Not measured: ingestion worker (ENOTFOUND at /test/setup).',
    });
  });

  it('reports null when nothing was measured', () => {
    const r = coverageReport([{ name: 'Core API', missing: 'CODE_COVERAGE=off' }], []);
    expect(r.code).toMatchObject({ covered: null, total: null });
    expect(r.component).toMatchObject({ covered: null, total: null });
    expect(r.code.basis).toContain('Not measured: Core API (CODE_COVERAGE=off).');
  });

  it("reports null for the code when only the Core API's lines are missing", () => {
    const r = coverageReport(
      [
        { name: 'Core API', missing: 'failed' },
        { name: 'web app', covered: 5, total: 900 },
      ],
      [],
    );
    expect(r.code).toMatchObject({ covered: null, total: null });
    expect(r.code.basis).toContain('Also measured, not counted: web app 5/900.');
    expect(r.component).toMatchObject({ covered: 1, total: 1 });
  });
});
