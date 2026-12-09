# Vendored: @argos-ci/browser 6.6.1

- Source: https://www.npmjs.com/package/@argos-ci/browser (repo: https://github.com/argos-ci/argos-javascript, packages/browser)
- License: MIT (see LICENSE)
- File: `dist/index.iife.js` from the npm tarball, copied unmodified as `argos-browser.iife.js`.
- Why vendored: the package is JavaScript and this project is Python. The IIFE bundle defines
  `window.__ARGOS__` (beforeAll / beforeEach / waitFor / afterEach / afterAll), the same global the
  official Argos Playwright SDK injects. Typed API: `dist/index.d.mts` in the same tarball.
- To update: `npm pack @argos-ci/browser@<version>`, copy `package/dist/index.iife.js` here, update this file,
  and re-run `pytest` (the browser tests exercise the stabilization).
