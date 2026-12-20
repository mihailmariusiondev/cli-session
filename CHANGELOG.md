# Changelog

## Unreleased

- `cli_session.installed.require_installed()`: every paced turn and every connection refuses (`NotInstalled`, an OSError, reason on stderr) unless the library sits under the user's mise installs dir. A consumer's test suite needs an autouse fixture that points `cli_session.installed.INSTALLS` at its own venv.
- CONTRACT.md (15 rules for agent-driven CLIs and the website-to-CLI recipe with REA) and `cli_session.cli` (exit table, envelope, usage-error hint).
- First version: cookies of a domain from the user's Chrome profile files (Chrome expiry converted, Default profile or a named one), the profile Chrome's User-Agent and version with a fixed fallback, a paced request that classifies the answer and renews the session from Chrome once on a signed-out read, a per-site cool-down file under flock, and an atomic 0600 cookie file.
