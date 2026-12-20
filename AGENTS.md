# cli-session
Python library with the session code every own site CLI needs: cookies and User-Agent from the user's Chrome profile files, a curl_cffi connection that uses the user's Chrome session, request classification with one renewal from Chrome, pacing and cool-down, atomic 0600 cookie files. Each CLI keeps its endpoints, parsers, envelope, exit codes and identity check.

## Commands
| Task | Command |
|------|---------|
| Test | `uv sync --locked --python 3.12 && uv run --locked pytest` |
| Test one | `uv run --locked pytest tests/test_cli_session.py -k <name>` |
| Build | `uv build --wheel` |

## Runtime
- `uv`, Python >=3.11. Package `cli_session` under `src/`; dependencies `curl_cffi` and `yt-dlp` (its cookie reader), both pinned.
- Consumers pin it as a git URL on a commit: `cli-session @ git+https://github.com/mihailmariusiondev/cli-session@<commit>`.

## Gotchas
- The suite has no network (`--disable-socket`): tests replace `cli_session.session.send` and `cli_session.jar.chrome_cookies`, and `cli_session.pacing.time` for the clock.
- Never write to the Chrome profile and never start a browser; the cookie store is read through yt-dlp's reader on the profile dir itself (`<user-data dir>/Default` or a named profile), never the user-data dir.
- A write is never repeated: only an idempotent request is re-sent after a renewal, once.
- Public repo: tests and docs use synthetic domains, cookies and paths only.
- Live requests run only from a mise install (`installed.require_installed()` in `Pacer.turn()` and `send()`); a consumer's conftest needs an autouse fixture that monkeypatches `cli_session.installed.INSTALLS` to its venv, or its offline suite fails.
