// Phase 2E-R: deterministic clock for node gates (mirror of the python sitecustomize freeze).
// Preload with NODE_OPTIONS=--require <this file>; the date is CASS_AS_OF (default 2026-12-31).
// Finding P2E-R05: verify_prod.js reads the real system date, so the same tree passes before a
// UTC midnight and fails after it. A gate bound to a wall clock is not reproducible evidence.
(function () {
  const asOf = process.env.CASS_AS_OF || "2026-12-31";
  const [y, m, d] = asOf.split("-").map(Number);
  const FIXED = Date.UTC(y, m - 1, d, 12, 0, 0);
  const RealDate = Date;
  class FrozenDate extends RealDate {
    constructor(...args) { super(...(args.length ? args : [FIXED])); }
    static now() { return FIXED; }
  }
  FrozenDate.UTC = RealDate.UTC;
  FrozenDate.parse = RealDate.parse;
  global.Date = FrozenDate;
})();
