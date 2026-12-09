# Vendored: axe-core 4.14.1

- Source: https://www.npmjs.com/package/axe-core (repo: https://github.com/dequelabs/axe-core)
- License: MPL-2.0 (see LICENSE and LICENSE-3RD-PARTY.txt). The file is used unmodified; MPL-2.0 only
  requires that modifications to this file be shared under the same license.
- File: `axe.min.js` from the npm tarball, copied unmodified.
- Why vendored instead of a Python wrapper: axe-playwright-python 0.1.10 reads its bundled script without
  an explicit encoding and crashes on import on systems whose default encoding is not UTF-8 (e.g. Windows
  with a GBK locale). The wrapper only injects the script and calls `axe.run`, so we do that directly
  (render.py `run_axe`).
- To update: `npm pack axe-core@<version>`, copy `package/axe.min.js` and the license files here,
  update this file, and re-run `pytest`.
