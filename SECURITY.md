# Security Policy

## Reporting a Vulnerability

We take security and user privacy seriously. **Please do not open a public GitHub issue for security vulnerabilities, exposed credentials, or exploit reports.**

Instead, please report security issues privately using one of the following channels:

1. **GitHub Private Security Advisory (Preferred):**
   - Navigate to the repository's **Security** tab on GitHub (`https://github.com/Manish3697/quant-hydra/security/advisories/new`) and submit a private advisory report.
2. **Direct Maintainer Report:**
   - Open a minimal placeholder note asking for a private contact channel if advisories are unavailable, without posting reproduction payloads, keys, or affected endpoints publicly.

## What to Include

- A clear description of the vulnerability and potential impact.
- Exact affected file paths, endpoints, or dependencies.
- Minimal step-by-step reproduction instructions or a proof-of-concept patch.

## Response Expectations

- We aim to acknowledge vulnerability reports within **72 hours** and provide an initial remediation plan or fix timeline as soon as the issue is reproduced.
- We ask for coordinated disclosure until a fix is merged and released.

## Scope Notes

- Quant Hydra operates on public exchange market feeds and simulated paper trading by default.
- Never place real exchange API keys or private secrets into tracked repository files; always store local configuration in ignored `.env` files.
