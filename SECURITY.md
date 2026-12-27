# Security policy

## Reporting a vulnerability

Report it privately through the repository's GitHub security advisory form ("Report a vulnerability" under the Security tab). Do not open a public issue for it. Expect a first answer within a week.

Useful reports name the version (`CHANGELOG.md`) and what happened. Leave out anything personal: no cookies, session tokens, passwords or raw page captures in issues, advisories or attachments. Redact them first; if a capture is needed, ask for a private channel.

## Scope
The library reads a Chrome profile's cookie store from disk, keeps cookie files for the programs that use it and, when asked to sign in again, passes a login from Bitwarden to a page of the running Chrome. A bug that writes to the Chrome profile, saves a cookie file readable by other users, shows or stores that login, sends it to a page of another site, sends a request through an environment proxy, or reaches the network in the offline test suite is a security issue.
