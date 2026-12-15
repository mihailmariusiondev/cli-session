# CLI contract

Rules for command-line tools that an agent drives (site CLIs, registers, archivers). Short on purpose: each rule is something an agent got wrong against a real tool, or a check can fail. Tools that are servers or one-shot archivers keep the rules that apply to them. `cli_session.cli` holds the exit table, the envelope and the usage-error hint in code.

## Rules

1. **One envelope for every outcome.** With `--json` stdout is exactly one JSON object, usage errors included; diagnostics go to stderr. Keys: `schema_version, ok, outcome, exit_code, data, error`; `error` is null or `{code, message, retryable, write_happened, next_step}`. Extra keys are fine, missing ones are not. `exit_code` equals the process exit status.
2. **One exit table.** 0 ok, preview or empty. 1 local failure. 2 usage. 3 session or auth. 4 upstream, drift or not found by key. 5 blocked or cooling down. 6 sent, outcome unconfirmed. Print it in `--help`.
3. **Writes preview first.** Without `--confirm` a write sends nothing and prints the exact request (`outcome: "preview"`, exit 0). Hidden aliases (`--send`, `--commit`, `--yes`) may map to it; `--dry-run` prints even with `--confirm`.
4. **A write is never retried.** The error says `write_happened: true|false|"unknown"`. An unclear result exits 6 and `next_step` is the read command that settles it.
5. **A read after a write is fresh.** A write drops the cache entry of what it changed; every command that can answer from a cache has `--fresh` and every read says `cache_hit` and `retrieved_utc`.
6. **A usage error names the bad word and the fix.** Exit 2 before any request; `message` contains the bad flag or command exactly as typed; `next_step` is a full corrected command when a valid word is close (`cli_session.cli.hint`), else the `--help` to run. Do not hide argparse's message behind a generic one.
7. **One flag vocabulary.** `--limit --cursor --all --lang --since --fresh --out --fields --confirm --dry-run --json`. The synonyms agents reach for are hidden aliases on the same flag: `--language` for `--lang`, `--amount --count --max` for `--limit`, `--all-pages` for `--all`. Sibling tools share one search vocabulary (real estate: `--deal sale|rent`, `--kind apartments|houses|land` also accepting `--property --estate --category` and the singular values, `--county --city`, `--price-min --price-max --surface-min --surface-max` also accepting `--min-price` style, `--rooms --floor --seller --currency --sort`).
8. **Bounded output.** Every list command has a default `--limit`, `--fields a,b` to project columns, and `next_cursor` plus `truncated` in `data` when it cut. An agent must never need `| head -c`: a cut JSON object is a lost result. In shell, use `set -o pipefail` and read `ok` and `exit_code` from the envelope.
9. **`doctor` is offline and writes nothing.** No network, no state file touched (not even a session refresh), exit 0, 3 or 5, and `data.next_command` says what to run next. `doctor --live` does one small read. A hidden `health-check` that calls the site breaks this rule.
10. **Closed error codes.** `usage, auth, blocked, cooling_down, not_found, upstream, drift, conflict, local`, with `retryable` set. `next_step` says who acts when it is the owner ("sign in in the browser", not "retry").
11. **Validate before sending.** Enums, ids (reject `? # % /` and whitespace) and paths are checked before any request; output paths are made absolute.
12. **No browser at runtime.** The session comes from the owner's browser files on disk or a `.env`; credentials never travel on argv or into output.
13. **Help teaches the path.** Task commands first, one example each, the exit table in the epilog; the skill description names the site, the jobs, the trigger words in the owner's languages and "never a browser".
14. **An offline suite, real misses included.** Sockets disabled, synthetic fixtures. Each wrong call an agent really made (a flag from a sibling tool, a positional where a flag belongs) becomes a test that exits 2 with a working `next_step`.
15. **Checked as installed.** A black-box check runs the installed command: envelope on success and on a bogus flag, the exit codes, and `doctor` inside a network-less namespace with the state directories compared before and after (mtime and size). A tool is done when that check is green and one paced live read worked.

## Building a CLI from a website with REA

Capture is build-time work in the owner's browser; the finished CLI never starts one (rule 12). Every command below is a real `rea` command (`rea --help`, `rea <command> --help`, `--schema` for the input shape).

1. **Scope.** Write the jobs as literal commands (`search`, `detail`, `reply`) and pick the first two. Name the site's origins and its API origins; both go in every `--allowed-origins`.
2. **Record.** In the signed-in owner browser with a loopback debugging port: `rea list-browser-targets http://127.0.0.1:<port>` to get a `targetId`, then `rea observe-web-session http://127.0.0.1:<port> <targetId> --allowed-origins https://site.example --observation-ms 60000` while the owner (or `rea capture-browser-scenario <scenario.json>`, a declared Playwright scenario) performs the job once. A HAR exported from the browser's network panel works too. Do the write on a test account only.
3. **Endpoint list.** `rea inspect-web-network-capture capture.har har --detail summary --evidence_output evidence.json` lists the requests, methods, statuses and body shapes; read it to pick the endpoints behind each command, the headers that matter and which are session-bound.
4. **Find what the page did not call.** `rea analyze-web-bundle http://127.0.0.1:<port> <targetId> --evidence_output bundle.json` extracts the static endpoints of the page's scripts; `rea compare-static-and-observed-endpoints compare.json` (inline JSON or a file holding the bundle evidence, the HAR evidence and the origin) shows static routes the recording never exercised. Those are the cheap next commands.
5. **Fixtures and inventory.** Keep in the repo: `endpoints.json` (method, path template, access class: implemented, account, not executed), redacted response fixtures (cookies, tokens, owner ids, chat ids and personal queries replaced by synthetic values; a public repo gets nothing real), and the capture date. The offline suite and `drift` run on these.
6. **Build.** One command per real endpoint, a task command above the raw `api` layer when a job takes several calls. Follow rules 1 to 11; reads first, writes behind `--confirm` and proven on a test account.
7. **Drift.** `doctor --live` or `drift --live` does one small real read and compares shapes with the fixtures. When it reports drift, repeat step 2 and 3 on the changed page, diff the endpoint list against `endpoints.json`, update fixtures and code together.

Throwaway curl, CDP or Playwright scripts are fine for a first look; what is kept is the endpoint list and fixtures from step 3 and 5, not the script.
