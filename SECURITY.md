# Security Policy

## Reporting a vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Use GitHub’s private vulnerability reporting for this repository:
`Security` tab → `Report a vulnerability` (GitHub Security Advisories).

Include:
- affected version/commit and component
- steps to reproduce or proof of concept
- impact assessment and suggested mitigation (if any)
- whether you need coordinated disclosure timing

We aim to acknowledge reports promptly and will coordinate a fix and disclosure.

## Supported versions

Security fixes target the `main` branch (latest release). Backports are considered case-by-case.

## Security expectations in QF

- Writes are permission/rule/Bend guarded and fail closed; production should keep `QF_BEND_REQUIRED=1` (default).
- Use `QF_DB_VERSION_STRICT=1` and apply migrations (`manage.py schema-migrate`) before running updated code.
- Change default credentials, use HTTPS/TLS, secure cookies and restrict admin permissions.
- Never commit `.env`, keys, tokens or production databases; store secrets in environment/secret managers.
- Custom widgets execute inside sandboxed iframes with CSP; do not weaken CSP or allow untrusted scripts.
- Validate uploads (MIME/size) and treat user content as untrusted; keep dependencies updated.
- Use isolated databases for tests/CI; never expose the builder or admin panel without authentication.

## Known security-relevant limitations / roadmap

See `docs/PLATFORM_GAPS.md` for open FOCUS security items (enterprise auth/SSO/2FA/API tokens, secrets vault, field encryption/masking, GDPR export/delete, upload/SSRF hardening, rate limits, audit tamper-evidence).
