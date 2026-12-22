# Changelog

## Unreleased

## 1.5.3

- `--jq` is now visible through runtime capability discovery. Before, an agent
  that learned the CLI from `gaxi capabilities` and `gaxi capability` had no
  signal that `--jq` existed unless it read `--help` or the README.
  `gaxi capability <key>` now adds `transform: --jq <expr>` inside the existing
  `capability` mapping when the resolved success response is a JSON collection
  or object. `gaxi capabilities` adds a `--jq '<expr>'` command template to
  `help[]` for the first JSON-capable operation on the page, carrying any
  confirmation flag it needs, and stays within three suggestions. Both hints
  use the same resolved response kind the classifier uses at runtime, so they
  appear exactly where `--jq` is accepted. Status, file, text, redirect, and
  unavailable capabilities show neither hint. The capabilities table schema and
  `--jq` behavior are unchanged.

## 1.5.2

- Added `--jq <expr>` to transform a successful JSON API body with jq before
  rendering. Output format is unchanged (TOON default; `--output json|yaml` applies
  to the transformed value). `--jq` and `--fields` are mutually exclusive. The
  Python `jq` binding is an optional extra (`gaxi[jq]` on PyPI; bundled in the
  Nix `gaxi` package). jq runs only on successful verb responses classified as
  JSON collections or objects; errors, batches, `--raw`, `--save`, `--dry-run`,
  and non-API commands reject the flag or leave API errors untransformed. One jq
  result renders directly; zero or many render as a JSON array. TOON uses a
  deterministic generic JSON-to-document mapping. See ADR 0020.

## 1.5.1

- Under Python 3.14, the offline test suite could fail with an unraisable
  `_TemporaryFileCloser.__del__` warning. Pytest 9 reports that when
  `urllib.error.HTTPError` bodies are read but the error handle is left open;
  attribution often landed on whatever test ran last, including
  `test_the_version_is_the_one_declared_in_the_project_metadata`, even though
  the leak came from the transport test that exercises HTTP error responses.
  After a buffered transport read or a drained `read_all()` stream, only
  `urllib.error.HTTPError` wrappers are closed, including when the body read
  raises. Ordinary cleanup `Exception`s are suppressed so read bytes and read
  errors are preserved; `BaseException`s still propagate. Consumed streamed
  `HTTPError` references are cleared before the read attempt. Other responses
  and streams keep the base transport behavior, including no close on
  unrelated stream bodies.

## 1.5.0

- `gaxi capability` shows each input's description. The inputs table had
  only name, location, type, and required, so the compiled descriptions never
  reached the caller. On a project route, `issue_id` is the issue's internal
  id, not its number, and nothing in the output said so. The table now has a
  `description` column. An OpenAPI 3 parameter without its own description
  uses its schema's, and each body property shows its own description. Text
  is collapsed onto one line and clipped to the 160 character summary limit,
  so a long spec description cannot swell the table. A Swagger 2.0 body
  property defined only by a `$ref` now shows the referenced schema's type and
  description, where it showed `string` and an empty cell. A `$ref` that cannot
  be followed, such as an external or dangling one, keeps the property's own
  metadata, so the detail view still renders with exit 0. Swagger 2.0 and
  OpenAPI 3 compilation is otherwise unchanged.
- The default Issue projection is now `id, number, title, state`. It was
  `number, title, state, updated_at`, so the internal `id` landed in
  `omitted[]`, and reading it meant `--output json` or `--fields`. `id` is the
  value a project route takes as `issue_id`. `updated_at` is dropped to keep
  the default at four fields, so it now needs `--fields`. Collection headers
  change to `{id,number,title,state}`. The next-step detail hint still uses
  `<number>`, because the planner now skips a leading identifier that cannot
  fill the placeholder. A batch with a failed row keeps four columns in total,
  so its table shows `id` and `number` where it showed `number` and `title`.
- Project issue routes accept the issue's `owner/repo#N` reference for
  `issue_id`. Before, `issue_id` took only the internal id, which the web UI
  never shows, so a caller who knew the issue number had to look the id up by
  hand. Name the issue with an assignment on the placeholder path:
  `gaxi post '/repos/acme/widgets/projects/3/issues/{issue_id}/move' issue_id=acme/widgets#250 column_id=7 --allow-unknown`.
  The percent-encoded reference still works in a concrete path, for example
  `.../issues/acme%2Fwidgets%23250/move`, and a bare integer is still the
  internal id and makes no lookup. The placeholder rule covers project routes'
  `issue_id` only; an `issue_id=` on any other route is still an unknown input.
  The bridge
  looks the issue up through the advertised `GET /repos/{owner}/{repo}/issues/{index}`,
  filling that capability's own path template, and substitutes its `id` before
  the mutation is sent. The lookup runs only after the policy and transport
  checks, so a refused mutation, such as one without `--allow-unknown`, sends
  no request at all, lookup included. A reference that does not resolve fails
  with exit 1 and a structured error, and the mutation is not sent. An
  unencoded `owner/repo#N` in a path now fails with the assignment form as its
  next command. A placeholder with no value, or an `issue_id=` on a path that
  already names the issue, is a usage error with exit 2. An empty or blank
  `issue_id=` counts as no value, and it is refused before any request. Only
  the advertised POST add-to-column and move routes take a reference. The same
  templates also advertise DELETE, which never looks an issue up: a removal is
  sent with its path as given. `--dry-run` still performs the lookup, because
  the request it prints needs the id, and it shows the resolution as
  `issue_ref: acme/widgets#250 -> 1091`. Its help says so. A hint the bridge
  prints keeps the caller's `--dry-run`, `--allow-unknown`, and `--yes`, so a
  replayed dry run stays a dry run and never sends the mutation. The
  `gaxi capability` output lists the reference form in `help[]` for these
  routes. The
  server's spec does not say the reference is accepted, so the bridge does.

## 1.4.5

- `gaxi capability` no longer fails on OpenAPI 3.0 instances for any operation
  whose success response names a schema entity, whether that is a single
  `$ref` or a collection of `$ref` items. On a Gitea OpenAPI 3 instance that
  covers most capability detail views, not only a few POSTs. Examples are
  GET collections such as `get:/repos/{owner}/{repo}/projects`, single GETs
  such as `get:/repos/{owner}/{repo}/projects/{id}`, and POSTs such as
  `post:/orgs/{org}/projects`. The entity-field lookup built a Swagger 2
  pointer, `#/definitions/<Entity>`, for every entity. OpenAPI 3 keeps named
  schemas under `#/components/schemas/`, so the pointer did not resolve, and
  the command failed with `unresolvable reference #/definitions/Project`. Only
  `capability` read entity fields, so `gaxi post` on the same operations was
  never affected. `Description.schema_ref` now builds the pointer for the
  document's dialect, and the policy no longer knows the schema layout.
  Swagger 2.0 output is unchanged.

## 1.4.4

- Instances that publish their API as OpenAPI 3.0 compile again. Gitea 28
  advertises `/openapi3.v1.json` from `/api/swagger`, and the compiler read it
  as Swagger 2. OpenAPI 3 keeps parameter types under `schema`, so every path
  and query parameter had type `None`, and 499 of 537 capabilities were reported
  unavailable with `unsupported parameter type None`. The compiler now reads
  parameter types, formats, enums, defaults, and array items from `schema`;
  binds a JSON `requestBody` as the body parameter, named by
  `x-originalParamName` (default `body`) and honouring `required`; takes a
  response schema from `content` when the response has no Swagger 2 `schema`;
  and takes the base path from `servers`. On Gitea 28, 533 of 537 capabilities
  now compile. The four that remain unavailable send a `text/plain`,
  `application/octet-stream`, or `multipart/form-data` request body. The bridge
  sends bodies as JSON, so those capabilities name their media type instead of
  binding the wrong encoding. File uploads on OpenAPI 3 instances are among them
  until multipart bodies are supported. Swagger 2.0 compilation is unchanged.
  Descriptions declaring another version are still rejected, and the error and
  `--version` now name both supported dialects. Cached descriptions are
  recompiled on load, so existing caches need no migration.

## 1.4.3

- Added a root `README.md`. It records the Nix flake, clone, and GitHub
  release-wheel install paths, plus the configuration and commands the CLI
  already implements.

## 1.4.2

- `--output json` on a successful API response now prints the response body
  itself. The default projection and the 160-character truncation ran before
  encoding, so a machine reading a field the projection drops (for example
  `status` or `conclusion` on an actions run) always saw an empty value. JSON
  is the machine format, so that path skips the default projection and
  truncation. Explicit `--fields` still selects, and each selected path is the
  JSON value rather than a projected logical-document column. TOON is
  unchanged. YAML still encodes the projected logical result, including
  `count`, `omitted[]`, and `help[]`. Errors, status results, and non-JSON
  bodies stay structured documents in every format.

## 1.4.1

- The `python-codeforge` quality gate moves to `1.1.0` and is now installed from
  the published GitHub release wheel rather than a Git tag. A Git dependency has
  no distributable artefact to hash, so `uv export` could not emit hashes for it
  and a strict dependency audit could not cover the gate's own tree; the release
  wheel is immutable and `uv.lock` now records its SHA-256. The tag pin is
  unchanged in spirit — the URL names the same version — so the gate itself
  behaves as before.
- `release-mirror` now builds `gaxi-<version>-py3-none-any.whl` from the tagged
  tree and attaches it to the GitHub release, the same way Codeforge publishes
  its own. Consumers of `gaxi` gain what this repository just gained from
  Codeforge: a hashable pin instead of a Git revision. The wheel's filename
  carries the version declared in `pyproject.toml`, so a tag that disagrees with
  the declared version fails the build step rather than publishing a mislabelled
  asset.

## 1.4.0

- Issue-dependency creation is now classified as an ordinary additive mutation
  (`confirmation: none`) rather than falling through to `unknown`, so linking two
  issues no longer demands `--allow-unknown`. The safeguard stays reserved for
  operations whose semantics policy genuinely does not know.
- `gaxi capability` now lists each success-response entity's available fields in
  `entity_fields[]`, with a `projected` flag for fields included in the default
  projection, so callers can choose `--fields` correctly before the first
  request instead of inferring the schema from live responses.
- Entity-field walking in `gaxi capability` now tracks visited Swagger
  definition refs and stops on cycles (for example `Repository.parent`), so
  capabilities with recursive schemas no longer crash with `RecursionError`.
- Entity-field cycle detection now scopes visited refs to the current path
  instead of a shared set, so sibling `$ref`s to the same definition (for
  example `resolver` and `user` on `PullReviewComment`) still list nested
  fields such as `user.login` in the default projection.
- Projected responses now list top-level response fields dropped by the active
  projection in `omitted[N]:` metadata, mirroring the existing `truncated[]`
  contract so callers can widen `--fields` on the first attempt instead of
  discovering missing fields only after inspection. Each omitted field name is
  escaped for TOON so commas, quotes, and control characters cannot corrupt the
  compact comma-separated line.
- Unbound body properties that share a name with a resolved path parameter now
  default from that path value before a request is sent, except identifier
  fields such as `index` that often refer to a different entity in the body.
  Issue-dependency creation no longer forwards empty `owner`/`repo` values and
  receives a misleading repository 404. Mutation retry suggestions now carry
  path-defaulted body fields and name any remaining unbound body properties as
  `<placeholder>` values so the help line is runnable.
- Comment, pull request, and label default projections now include the field
  callers most often need on those endpoints: `body` on comments (truncated per
  the shared limit), `merged` on pull requests instead of `updated_at`, and
  `exclusive` on labels. This removes the common second `--fields` re-fetch when
  reading comment text, checking whether a closed PR merged, or reading label
  exclusivity. Comment list defaults are a documented exception to the usual
  list-default prohibition on `body` (ADR 0019).
- Empty comment collections now keep the same four-field default header as
  non-empty results, so `user.login` is not dropped when the response has no
  rows.

## 1.3.0
- Batch mutations are now discoverable without reading `--help`. A successful
  single-bodied create whose entity has a detail route suggests the same request
  carrying several bodies, placed directly after the `get <detail>` suggestion so
  it survives the three-suggestion cap. The template repeats the body that was
  just sent, with `<field>` placeholders, and is withheld when repeating it
  faithfully would be lossy or long: a body with a nested value, or with more than
  three fields, gets no suggestion rather than a command that silently drops
  fields. The generated Agent Skill gained a "Batch mutations" section, since the
  skill — not `--help` — is what an agent reads before its first call, and it
  previously described `--input-json` as one body only. The `post` help example
  that demonstrated batching was `--input-json @issues.json`, distinguishable from
  the single-body example above it only by a plural filename; it is now an inline
  array so the shape is visible in the help text itself.

## 1.2.0
- Unknown-field validation errors now rank the reported `known` names by
  closeness to the requested field and add a `did_you_mean` detail when one
  candidate is a clear near miss. Projection aliases are limited to real
  response-name pairs (for example `index`/`number`, `login`/`username`), not
  planner path-param identity synonyms such as `login`→`assignee`.
- `--input-json` now accepts a JSON array or NDJSON (one object per line) to
  send one request per element against the same resolved capability. Batch output
  is a collection result (`count: N of N total` plus a table). Partial failures
  continue through the batch, include per-row error fields, and exit non-zero when
  any element fails. Destructive batches still require `--yes` once for the
  whole invocation; `--save` and `--raw` are rejected for batch requests.
  Per-element transport and policy failures are recorded as row errors instead of
  aborting the batch. `put`, `patch`, and `delete` help now declare collection
  output alongside `post`. Batch truncation `help[]` now suggests read-only detail
  fetches for truncated rows instead of replaying the mutation.
- Batch confirmation retries now preserve the original ``--input-json`` payload
  in ``help[]``, and mixed-result tables treat any row with an ``error`` field as
  a failure even when the value is falsey. Batch retry help now single-quotes
  JSON payloads so shell metacharacters are not expanded when copied, keeps
  ``@file`` and ``-`` sources instead of inlining file contents, and collection
  batch elements render a ``count`` column instead of blank default rows.
- Mixed-result field promotion now retains ``error`` and ``status`` columns when
  observed fallback already selected them, so all-error and 204/404 delete batches
  no longer render zero-column tables.
- Bridge options are now a frozen record grouped by consumer seam (`request`,
  `discovery`, `setup`, `output`, `auth`). Coercion and validation live in
  `gaxi.options.build_options` instead of `cli._options`. `--path` maps to
  `setup.path` and no longer aliases `--save`; `cli.main` constructs a new
  session per invocation instead of mutating `session.options` mid-run.
- Add ``--no-help`` and ``GAXI_NO_HELP`` to omit ``help[]`` suggestions from
  structured output without changing any other part of the result shape.
  ``--help`` documents remain ungated because they are an explicit request for
  usage text.
- Structured error output now honours ``--output`` once parsing has succeeded,
  so agents can request JSON or YAML for failures as well as successes.
- Contextual disclosure now lives in `gaxi.suggestions`: one module owns ordering,
  de-duplication, the suggestion cap, and rendering through `naming.executable()`.
  Raising sites name an intent; `Planner` remains the request-shaped source and
  feeds `build()` rather than capping locally. Three separate caps in `render`,
  `results`, and `commands/capabilities` collapse to `MAX_SUGGESTIONS`.
- Field-selection precedence now lives in `gaxi.fields.fields` instead of being
  split across `results`, `policy`, and `projection`. Result shaping calls one
  function; `projection` keeps truncation and dotted-path resolution only.
- Downloading a response body (`--save`) now lives in `gaxi.download` instead of
  result shaping. Streaming, digesting, atomic replace, and the file receipt are
  owned by `save(response, path, overwrite) -> Receipt`; `results` keeps only
  classification-to-document work.
- HTTP status thresholds and integer query parsing now live in `gaxi.http`
  instead of being re-declared across classify, capability, discovery, invoke,
  planner, swagger, and command modules. Removed unused surface that only tests
  reached (`Capability.declares`, `Classification.decode_error`,
  `Param.collection_format`, `invoke.TEXT_LIMIT`, `capability.LAST_REDIRECT`).
- Collection `help[]` detail suggestions now name placeholders after the
  projected identifier column when that column is the detail route parameter or
  a declared synonym (for example `<number>` for `{index}`), instead of blindly
  adopting any identifier-shaped field such as `<id>` on a `{tag}` route.
- `--debug` now logs description-discovery HTTP requests on stderr, not only
  capability calls. Cold cache discovery is typically two requests (discovery
  page plus description document, on the order of hundreds of kilobytes) and is
  cached for ``GAXI_CACHE_TTL`` seconds (default 3600).
- A 403 with a resolved credential now names the credential source in the
  error and suggests checking the authenticated identity instead of
  re-authenticating. `auth add` remains the suggestion for 401 and for 403 when
  no credential was attached.
- After a mutation that returns an object, `help[]` now points at the created
  entity's detail route with the identifier taken from the response payload,
  instead of unrelated sibling collection routes. When the payload carries no
  usable identifier, suggestions fall back to the previous collection-sibling
  behaviour.
- Put a seam between the HTTP exchange and the rendered result. `invoke.fetch`
  resolves, binds, sends, and classifies one request into a `Fetched` value;
  `run_request` is now fetch-then-render. The home view uses three fetches
  instead of hand-decoding responses, so JSON parsing and `X-Total-Count`
  handling live in `classify` alone. The open-issues aggregate keeps the
  `type=issues` qualifier so pull requests are not double-counted. When `/user`
  returns JSON without a `login`, the home view reports the credential as
  unverified.
- Fixed `release-prepare` retitling an unrelated pull request into the release.
  It looked up the standing release pull request with
  `GET /pulls?state=open&head=release/next`, but Gitea's list-pulls declares no
  `head` input and ignores the parameter instead of rejecting it, so the query
  returned every open pull request and `.[0]` took whichever came first. It
  patched pull request #24 — an unrelated fix — into `Release 1.1.1`, and
  merging that left `release/next` with no pull request at all. The head branch
  is now filtered client-side, and the step runs under `set -euo pipefail` and
  refuses empty release notes, the same guard the version lookup already had.

- Stopped running every quality gate twice. `check` triggered on an unfiltered
  `push` as well as `pull_request`, so each commit on a branch ran all three
  jobs for the branch and then the same three for its pull request, and a
  release tag re-ran the suite a third time on a commit already checked twice.
  Measured on the 1.1.0 release commit, the six checks took 264s of wall clock
  against 314s of job time — effectively serialised, half of it duplicated.
  `push` is now limited to `master`, where there is no pull request to stand in
  for it; branch work is gated by `pull_request` alone.
- Recognised `release` as a commit type. `release-prepare` writes
  `release: X.Y.Z`, a type its own checker did not know, so the pipeline
  generated a commit it would report as untyped. That commit is the one the tag
  lands on and so normally falls outside `tag..HEAD`, but a release whose
  tagging failed leaves it inside the window, where the noise would appear
  exactly while someone is debugging the failure.

## 1.1.0

- Mirrored releases to the public GitHub repository. Publishing a tag now pushes
  the tagged commit and the tag to `jonjitsu/gaxi` and opens a GitHub release
  whose body is the same changelog section Gitea publishes, read from the tagged
  tree rather than from master. It is a separate workflow from `release-tag`
  rather than a step inside it: the canonical tag already exists by then, so a
  GitHub outage must not fail the release, and a retry of `release-tag` would
  trip its refusal to retag. Nothing is force-pushed, so a diverged mirror fails
  loudly instead of overwriting work.

- Fixed the release workflows reading the version through a module path that no
  longer exists. They still ran `python -c 'import release; …'` after the
  mechanics moved into `automation/ci/`, and because a failed command
  substitution inside `echo` does not fail the step, the version came out empty
  instead of erroring: the first run opened a pull request titled `Release` and
  committed `release:`. The bump itself was correct, but `release-tag` would
  have tried to create an empty tag. Both workflows now read the version through
  `invoke release-version`, so the shell holds no knowledge of the module
  layout, and the steps run under `set -euo pipefail` and refuse an empty
  version.
- Documented the commit and release contract in `AGENTS.md`: the Conventional
  Commits types the bump is derived from, that the changelog is hand-written
  under `## Unreleased` and published verbatim as release notes, and that the
  proposed version tracks accumulated work rather than being chosen up front.

- Automated releasing behind a standing release pull request. Every merge to
  `master` refreshes a `release/next` branch carrying the version bump, the
  relocked `uv.lock`, and the `## Unreleased` section retitled to the version
  being cut; merging that pull request is the release, and a second workflow
  tags the merge commit. The bump therefore passes the ordinary gate as a
  reviewed change, so the commit that gets tagged is the commit CI tested, and
  no workflow pushes to `master`. The bump level comes from the Conventional
  Commits types since the last tag, and any commit whose type is unrecognised is
  reported rather than silently counted as a patch. Release mechanics live in
  `automation/ci/` — version arithmetic, commit reading, changelog promotion
  and the project file kept apart — and are driven by `invoke release-prepare`
  and `invoke release-notes` from `automation/ci/tasks/`, which the root
  `tasks.py` puts on the path. Keeping the automation outside `src/` means it
  is never packaged, so the wheel stays a single top-level `gaxi`. The changelog
  itself is still written by hand as work lands; releasing renames its section
  rather than deriving prose from commit subjects.
- Released gaxi as a Nix package: `packages/gaxi` builds the console script with
  `buildPythonApplication` against nixpkgs' Python 3.13 and gates on the offline
  suites (`tests/gaxi/{unit,properties}`), and the root `package.nix` maps it to
  `packages.default` so `nix build`, `nix run` and `nix flake check` work from a
  clean checkout. The runtime closure is the interpreter alone.
- Declared the project MIT: a `LICENSE` file, a PEP 639 `license`/`license-files`
  pair in `pyproject.toml` (which raises the build requirement to
  `setuptools>=77`), and `meta.license` on the Nix package. The wheel now carries
  `License-Expression: MIT` and ships the license text.
- Cut the flake down to what gaxi actually needs. `nixpkgs` was following
  `toolbox`, a private local flake, so nothing outside that machine could build
  the package and `nix develop` failed outright; the inputs are now `nixpkgs`
  (pinned to `nixos-26.05`) and `blueprint`, and the lock drops from 21 nodes to
  3. The devshell is a plain `mkShell` carrying the gaxi toolchain — Python
  3.13, uv, ruff, nixfmt, Node for pyright, git — in place of the borrowed
  trading-project shell and its IDE, `jsh`, and `ibkr-gateway` packages.
- Moved the `jsh` developer shell into its own flake at `dev/`, entered with
  `nix develop ./dev`. It still builds on the local `toolbox` flake and now
  carries gaxi's toolchain instead of the trading project's, but because it is a
  separate flake the root `nix build`, `nix flake check` and `nix flake show`
  never reach it and stay buildable without toolbox checked out.
- Made the executable-path tests name their home directory instead of reading
  it. They cleared the environment and then compared against `Path.home()`,
  which falls back to the account database once HOME is gone; the two agree on a
  developer machine but not in a Nix build sandbox, where HOME is
  `/homeless-shelter`.
- Added a `Nix package` job to the `check` workflow: it builds `.#gaxi` (whose
  check phase runs the offline suites), runs the installed console script, and
  evaluates every flake output with `nix flake check --no-build`.
- Fixed the built-in `Issue` and `PullRequest` projections: they named `index`,
  the Go struct field, where Gitea's JSON key is `number`. The identifier was
  silently filtered out of every issue and pull-request list default, leaving
  `{title,state,updated_at}` with nothing to address a detail request with, and
  `--fields index` failed validation. Default list output for both entities now
  begins with `number` (ADR 0001, ADR 0007).
- Renamed the bridge to `gaxi`: the console script, the import package, the
  `GAXI_*` environment variables, and the `.gaxi-cache` directory all change with
  no compatibility alias (ADR 0017).
- Raised the supported interpreter floor to Python 3.13 (ADR 0016).
- Replaced the Makefile and `scripts/` with the `python-codeforge` Invoke gate:
  `uv run invoke verify` runs the quality gates and the CLI-documentation
  freshness check (ADR 0016).
- Moved the suites to `tests/gaxi/{unit,properties,integration}` under pytest,
  with the live-instance suite marked `network`.
- Annotated the whole package and both suites; `mypy --strict` and `pyright` in
  strict mode pass (ADR 0018).
- Split `gaxi.capability`, `gaxi.results`, `gaxi.invocation`, and `gaxi.jsonbody`
  out of the modules that had accumulated them (ADR 0018).
- Renamed `GaxError` to `GaxiError`, completing the rename in ADR 0017.
- `--save` now streams a successful response straight to disk; the classifier no
  longer drains the body first (ADR 0018).
- Raised statement and branch coverage to 100% and removed four unreachable
  branches the coverage run exposed (ADR 0018).
- A path that carries an origin (`gaxi get https://host/api/v1/user`) is still
  refused, but the suggested command is now directly runnable: it drops the origin
  and, when the catalog is reachable, the instance base path too. Previously it
  prefixed a slash to whatever was typed.
- A path that repeats the instance base path (`/api/v1/user`) names that as the
  reason and suggests the capability it would have matched.

## 1.0.0

First implementation of the clean-sheet design.

- Hybrid capability model: Swagger 2.0 compilation, versioned semantic policy,
  runtime inspection, conservative fallback, and origin-scoped overlays.
- Verb commands (`get`, `post`, `put`, `patch`, `delete`) over concrete
  API-relative paths, with `--as`/`--operation` disambiguation.
- Schema-routed `name=value` input binding, `query:`/`body:`/`form:` qualifiers,
  repeated array assignments, file inputs, and `--input-json`.
- Independent `effect`, `confirmation`, and `retry` properties; `--yes`,
  `--allow-unknown`, and `--dry-run`; no interactive prompts.
- Content-first TOON results with `--output json|yaml`, a 160-character
  truncation contract, `--fields`, `--full`, and bounded pagination defaults.
- Explicit transport modes: structured text, `--raw`, `--save` with atomic
  rename and a receipt, bounded GET redirects, and refused mutation redirects.
- Discovery surface: live home view, `capabilities`, `capability`, `context`,
  `skill`, `setup`, and `auth`.
