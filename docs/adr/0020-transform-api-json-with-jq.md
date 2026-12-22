# Transform API JSON with `--jq`

## Status

Accepted

## Context

Agents sometimes need a subset or reshape of a Gitea JSON response without a
second projection layer or ad hoc Python. jq is the usual tool for that job.
The default PyPI wheel (`gaxi`) stays free of native dependencies; the optional
`gaxi[jq]` extra pulls in the PyPI **`jq`** package (Python binding to libjq).
The Nix `gaxi` package depends on **`python3Packages.jq`** unconditionally.

## Decision

- Add `--jq <expr>` as an **output** option on `OutputOptions`. It does not
  change the default format (`toon`) or replace `--output json|yaml`.
- Apply jq only to the **decoded successful JSON API body** for verb commands
  (`get`, `post`, `put`, `patch`, `delete`) classified as `collection` or
  `object`, before any projection. `--jq` and `--fields` are mutually exclusive.
- Lazy-import the Python binding (`jq>=1.11`, compatible with libjq 1.11 in
  nixpkgs 26.05). Never shell out to the `jq` executable. Feed jq only the
  decoded API JSON body through `input_value`. The bridge does not inject process
  environment, credentials, or libjq `$ENV` into the program; agents must not
  assume host env vars are visible inside jq. Missing extra, import failure, or
  a broken binding becomes a structured `GaxiError` with an install hint and
  request context when a request was resolved, not a traceback.
- **Result cardinality:** compile jq with the binding's value API; collect all
  emitted results via `input_value`. One result renders as that value. Zero or
  multiple results render as a JSON array of results (for every output format's
  JSON value, then encoded to TOON/YAML accordingly).
- **TOON mapping** for transformed JSON is generic and deterministic: objects
  become mappings; one-level arrays of uniform flat objects may become tables
  only when every field name is safe (non-empty printable token without comma,
  braces, newlines, or control characters); nested objects inside row values are
  JSON-encoded, not nested TOON tables; arrays of scalars become compact lists;
  other arrays become JSON-lines; root scalars and non-object roots use the key
  `result`.
- Do **not** apply jq to API error documents, batch results, status/text/binary
  responses, `--raw`, `--save`, `--dry-run`, or non-API commands. Passing
  `--jq` on those paths is a structured usage or domain error. API errors keep
  their existing shape and exit code. jq compile and runtime failures are
  structured errors with `help[]` that suggest inspecting the response without
  repeating the broken `--jq` expression.
- PyPI: optional extra `gaxi[jq]` (installs the `jq` wheel). Nix: `jq` binding
  in the application closure as above.

## Rejected alternatives

- **Shelling out to the `jq` binary:** extra process, harder redaction and
  packaging, and divergent behavior across installations.
- **Making `--jq` imply `--output json`:** couples transformation to format and
  breaks TOON-first AXI defaults.
- **Applying jq after projection:** would not match jq semantics on the API
  document and would fight `--fields`.
- **Silently ignoring `--jq` on unsupported paths:** agents could not tell
  whether transformation ran.

## Consequences

- CI and release workflows run `uv sync --all-groups --all-extras --frozen` so
  jq tests execute in the gate.
- Credential redaction is applied to the final stdout string (after jq
  rendering and format encoding). gaxi does not rely on jq or libjq to redact
  secrets; callers still must not pipe sensitive env into jq programs.
- Agents must install `gaxi[jq]` when using `--jq` on PyPI builds.
