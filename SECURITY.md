# Security Policy

AetherSpace is a team collaboration platform. Protecting workspace data, account access and the integrity of collaboration records is a core responsibility of its maintainers.

This document describes how to report security issues and the expectations for secure development and deployment. It is not a claim of certification, a security guarantee, or a substitute for the application's privacy policy and terms.

## Supported versions

AetherSpace is currently undergoing development and staging verification. Security fixes are intended for the active owner-designated development/release line.

| Version or branch | Security maintenance |
| --- | --- |
| Active staging and maintained development line | Accepted for investigation and remediation |
| Future tagged releases | Support policy will be defined when released |
| Historical branches, abandoned forks and outdated installations | No continuing maintenance commitment |

Use an approved, up-to-date checkout and current supported dependencies. Do not infer production availability from the existence of a branch or a passing local check.

## Reporting a vulnerability

Please report suspected vulnerabilities privately.

1. Visit the [repository security page](https://github.com/yash-14-web/AetherSpace/security).
2. If **Report a vulnerability** is available, use GitHub's private vulnerability reporting form.
3. If private reporting is unavailable, contact the project owner/maintainer through an established private communication channel. If no private contact is known, open an issue that asks only for a private reporting contact; do not include the vulnerability details.

For ordinary bugs that do not expose a security concern, use the [public issue tracker](https://github.com/yash-14-web/AetherSpace/issues).

Include:

- A short description and suspected impact.
- The relevant component, version/commit and environment.
- Safe, reproducible steps using a test account or data you control.
- Sanitized evidence, expected and actual behavior, and any suggested mitigation.
- A safe way for maintainers to follow up.

Never upload live credentials, session cookies, signed download URLs, database connection strings, private workspace content or personal information.

### Responsible disclosure

Test only systems, accounts and data you are authorized to access. Do not disrupt service, probe other users' data, attempt destructive actions, or publish exploit details before remediation has been coordinated. Stop testing and notify the maintainer if you encounter data you are not authorized to view.

The maintainers will triage reports according to impact, reproducibility and available resources, coordinate remediation and communicate follow-up where possible. No fixed response deadline or bounty is promised.

## Security design and engineering expectations

The following are design requirements and implementation areas; actual effectiveness must be verified in the target deployment.

| Area | Expected controls |
| --- | --- |
| Authentication | Django authentication, email verification, account approval where applicable, safe password reset and session handling. |
| Authorization | Server-side RBAC, workspace membership and object ownership checks on requests and real-time operations. |
| Application security | CSRF protection for state-changing requests; input validation; escaped/sanitized user content; ORM queries and safe error handling. |
| File access | Private storage for collaboration attachments, short-lived signed access, authorized file operations and storage quota enforcement. |
| Database security | Least-privilege access, controlled migrations, documented row-level security where implemented, and restricted production credentials. |
| Abuse prevention | Rate limiting, upload limits, safe session handling, and appropriate logging and access restrictions. |
| Operational security | TLS in deployment, environment-managed credentials, dependency monitoring, protected operational settings and owner-approved changes. |

Actual privacy practices and usage rules are described in the application's `/privacy/` and `/terms/` pages. Internal engineering details are maintained in [Security and Privacy](docs/07_SECURITY_AND_PRIVACY.md), the [RBAC architecture](docs/04_AUTHENTICATION_AND_RBAC.md), and the [release policy](docs/decisions/RELEASE_AND_VERIFICATION_POLICY.md).

## Credentials and sensitive data

- Keep real environment files outside version control. Maintain placeholders only in the tracked example configuration.
- Never expose server-only Supabase credentials, database passwords, Django secret keys, JWT signing material, email credentials or Redis connection secrets to clients or logs.
- Do not embed secrets in screenshots, recordings, issue descriptions, test fixtures or public documentation.
- If a secret is exposed, report it immediately, revoke or rotate it as appropriate, assess affected access and coordinate repository/history cleanup as needed. Removing the file from the latest commit alone does not revoke a credential.
- Use dedicated development/test credentials and data, separate from deployment environments.

## Vulnerability and dependency management

The maintainers should review GitHub Dependabot alerts, security advisories and other dependency audit findings regularly, and prioritize confirmed security issues.

For dependency remediation:

1. Identify the affected dependency, existing version, advisory and fixed supported release. Check upstream release notes and current project constraints, rather than blindly following a minimum version.
2. Prepare an isolated dependency change. Update dependency declarations and lockfiles consistently where relevant; do not introduce unrelated upgrades.
3. Install in a safe development environment and verify compatibility, including affected application functionality and relevant security/regression tests.
4. Review any migration or deployment implications before applying changes.
5. Obtain owner approval and merge through the approved workflow. Verify monitoring and alert status after the update reaches the relevant repository branch and deployment.

Never dismiss an alert merely to improve a dashboard. If an alert is genuinely inapplicable, document the evidence and approval before dismissal. A dependency update in a separate branch does not establish that production is patched.

Useful references:

- [Django security releases and support roadmap](https://www.djangoproject.com/download/)
- [Django security announcements](https://www.djangoproject.com/weblog/)
- [GitHub private vulnerability reporting guidance](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately)
- [Repository security alerts](https://github.com/yash-14-web/AetherSpace/security/dependabot)

## Security incident handling

Where an issue is suspected or confirmed, notify the owner, contain the affected operation where appropriate, protect evidence, determine impact, rotate affected credentials when necessary, restore safe operation and document the corrective action. Avoid disclosing sensitive details in public issues or release notes.

## Release security gate

Before exposing a deployment to real users, the owner should verify dependency status, access boundaries, deployment configuration, backups/rollback readiness, logs, private storage access, and required live multi-user checks. Record unresolved findings and release exceptions explicitly.

Development completion, passing system checks and a successful demo do not independently establish production security or legal compliance.

See [CONTRIBUTING.md](CONTRIBUTING.md) for development and review expectations.
