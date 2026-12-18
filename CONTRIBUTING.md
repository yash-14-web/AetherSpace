# Contributing to AetherSpace

Thank you for helping build AetherSpace — a focused collaboration workspace for small teams. We welcome thoughtful improvements to its usability, reliability, security and documentation.

These guidelines apply to human contributors and AI-assisted development. Read [AGENTS.md](AGENTS.md) and the [mandatory development rules](README.md#mandatory-development-rules) before beginning work.

## 1. Find the right contribution

| Contribution | Where to start |
| --- | --- |
| Bug or usability problem | Check the existing [issues](https://github.com/yash-14-web/AetherSpace/issues) and report a reproducible case. |
| Feature or design improvement | Discuss the objective, scope, user flow and acceptance criteria with the project owner before implementation. |
| Documentation | Verify the current implementation against the relevant module specification and propose corrections. |
| Security vulnerability | Follow the private reporting procedure in [SECURITY.md](SECURITY.md). Do not expose vulnerability details in a public issue. |
| Dependency update | Explain the advisory or compatibility reason; isolate and verify the change. |

Use synthetic data in reports, screenshots and recordings. Do not include credentials, private messages, customer data or confidential workspace information.

## 2. Development workflow

1. **Audit.** Read every file in `docs/` before implementing a major module. For any module change, read the relevant specification. Inspect existing behavior, routes, services, permissions and every page that uses a shared component before editing it.
2. **Plan:** Agree on the scope, expected behavior, risks and verification approach. For UI changes, obtain approval of the mockup when required.
3. **Implement:** Make the smallest coherent change on the owner-approved branch. Do not bypass existing safeguards or build duplicate systems.
4. **Verify:** Run approved, targeted checks and prepare manual test steps. Report all failures and checks not performed.
5. **Owner acceptance:** The owner performs required interactive, multi-user and external-service verification. Implementation and verification are separate statuses.
6. **Synchronize:** Update the module specification, schema documentation where applicable, affected public guides, [Development Tracker](docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md), both MCPT records and README in the same change.
7. **Review:** Submit a clear pull request or other owner-approved delivery. No unauthorized commit, push, merge or release.

The [consolidated handover](docs/CHAT_TRANSFER/MCPT_DEVELOPMENT_HANDOVER_15-12-2026.md) lists protected files and the design, schema and migration gates. Obtain owner approval for model changes and migration generation, then separate approval before execution.

The current integration branch is `staging/meet-hub-test`. Confirm the intended base and working branch with the owner; do not make changes to `main` directly or silently switch branches.

## 3. Local development

AetherSpace uses Python/Django, Django templates, Tailwind CSS, Alpine.js, PostgreSQL and Django Channels. Check the [current dependency status](README.md#getting-started) before choosing Python and installing the versions declared by the checkout.

- Install Git and the approved Python runtime. Node.js is needed when rebuilding CSS or working with Playwright.
- Read the [local setup guide](docs/08_LOCAL_DEVELOPMENT_SETUP.md) and [environment variable reference](docs/13_ENVIRONMENT_VARIABLES.md).
- Obtain access to an approved development Supabase project and storage configuration. Never use production data or silently substitute a different database.
- Copy `.env.example` to a local `.env` and set your own development configuration securely.

Example on Windows PowerShell:

```powershell
git clone https://github.com/yash-14-web/AetherSpace.git
cd AetherSpace
git fetch origin
git switch staging/meet-hub-test
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

On macOS/Linux, activate with `source .venv/bin/activate` and copy the example with `cp -n .env.example .env`. Do not overwrite an existing configured environment file.

After securely configuring the approved development environment, use the setup guide to apply necessary migrations and prepare static assets. Apply migrations only to an authorized database with owner approval. Do not run tests against live data.

```bash
python manage.py check
daphne -b 127.0.0.1 -p 8000 aetherspace.asgi:application
```

Visit `http://127.0.0.1:8000/`. Use Daphne for workflows that depend on WebSockets. Build CSS with the repository's existing `npm run build:css` script when applicable. Follow the guide for additional service setup and initial account creation.

## 4. Engineering standards

| Area | Required practice |
| --- | --- |
| Architecture | Keep Django full-stack conventions; use Django templates and established app responsibilities. |
| Central services | Reuse existing endpoints, validation, markdown rendering, mentions and hover-card behavior. Do not create competing implementations without approval. |
| Authorization | Enforce workspace membership, role permissions and object ownership on the server for every relevant operation. UI visibility is not authorization. |
| Data integrity | Validate important inputs; use transactions for related writes, safe uniqueness constraints and appropriate query optimization. |
| Storage | Keep binary uploads in approved object storage; keep database metadata separate and honor private access controls. |
| UI | Follow the AetherSpace design system, accessible readable text, consistent light/dark themes, responsive layouts and meaningful error/empty/loading states. |
| Dependencies | Use supported dependencies and document changes; avoid additional paid services unless explicitly approved. |
| Secrets | Never commit `.env`, tokens, database passwords, SMTP credentials or secret/service-role keys. |
| Documentation | Update the corresponding `docs/05_MODULES/` specification and other affected documentation in the same work. |

## 5. Verification checklist

Use the smallest meaningful verification scope for the change. On a safe, isolated test environment, examples include:

```bash
python -B manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test tasks bugs
```

Run automated suites only with explicit owner authorization. Select relevant test modules and follow the owner’s limits. For real-time and permission-sensitive changes, include negative cases, cross-workspace isolation, two-user behavior, failure recovery and browser/device considerations where relevant. Never treat a mocked or single-session test as proof of live multi-user functionality.

Prepare Playwright scripts when required; the owner runs interactive/browser verification in accordance with [AGENTS.md](AGENTS.md) and the [release policy](docs/decisions/RELEASE_AND_VERIFICATION_POLICY.md).

## 6. Version control and pull requests

- Keep one logical concern per change. Prefer focused, descriptive commits, such as `docs: refresh contributor guidance` or `fix: validate workspace membership`.
- Review `git status` and `git diff` before a commit.
- For requested review changes, update the existing PR branch rather than opening a duplicate PR. Only amend or rewrite an unshared commit when explicitly authorized; never force-push a shared branch casually.
- Obtain explicit owner approval before committing, pushing, merging or releasing.
- Do not mix dependency remediation, unrelated product features and pure documentation in one PR.

### Pull request template

```markdown
## Summary
<!-- What changed and why? -->

## Scope
<!-- Linked task/bug, impacted modules and exclusions. -->

## Verification
- [ ] Relevant checks executed
- [ ] Permission and security impacts reviewed
- [ ] Documentation synchronized
- [ ] No credentials, personal data or unrelated changes included

## Owner verification
<!-- Exact manual steps, expected results and remaining gates. -->

## Risks and rollback
<!-- Compatibility concerns, database impact and rollback plan, if applicable. -->
```

## 7. Definition of done

A contribution is complete when the approved scope works, associated security and performance considerations are addressed, required checks are reported accurately, documentation is synchronized, and outstanding owner or release gates remain explicitly identified.

Do not mark an unverified feature production-ready.

## 8. Working together

Keep discussion respectful, constructive and focused on the product. Ask questions early, communicate blockers honestly and provide actionable review feedback. Contributors are credited through Git history and the repository's [contributor list](https://github.com/yash-14-web/AetherSpace/graphs/contributors).

The project is distributed under the [MIT License](LICENSE).
