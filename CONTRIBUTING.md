# Contributing to QF

Thanks for helping build QF/Qflow. The core rule is simple: **extend the generic language/runtime/builder, not an individual screen.**

## Development setup

```bash
git clone https://github.com/Pxys-io/QF.git
cd QF
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py reset-db
TZ=UTC bash tests/run_all.sh
```

Bend (optional locally, required for Bend-guarded writes/proofs):

```bash
curl -fsSL https://bend-lang.com/install.sh | sh
cd qf/bend && bend PROOF.bend
```

## Ground rules

- **Definitions are the source of truth.** Screens/tabs/views/fields/actions/widgets/queries/commands live in YAML.
- **No page-specific Python routes/templates/callbacks.** If a requirement cannot be expressed, add a generic primitive and cover it with tests, docs and builder support.
- **Declarative writes.** Commands should use QF `fields`/`validate`/`audit`/`events`/`steps`; use service connectors only for genuine domain mechanics and mark them explicitly.
- **Safe expressions only.** Never add arbitrary Python eval/imports; extend `safe_eval` allowlist with tests.
- **Permissions and fail-closed validation.** Every write path must enforce permission/CRUD/rule/Bend checks and produce friendly errors for malformed input.
- **No external SaaS/token dependency for core behavior.** Prefer local DB, stdlib/open-source dependencies and pluggable offline-capable adapters.
- **Isolated tests only.** Tests use `/tmp` SQLite DBs; never run destructive commands against a live DB.
- **Schema changes require migrations.** Use `manage.py schema-migration-new --slug ...`, fill operations, run `schema-migrate --dry-run` then tests; never edit an applied migration (checksum drift is detected).
- **Update docs.** New/changed language surfaces must update `docs/` and relevant `Plan/*`/builder vocabulary/manifest.

## Workflow

1. Open/find a FOCUS issue (or create one with context, scope, acceptance criteria).
2. Branch from `main`: `feat/<issue>-<slug>`.
3. Make small, focused commits with clear messages.
4. Add targeted tests (render/action/DB side-effect/permission/regression) + run relevant tests.
5. Run full `TZ=UTC bash tests/run_all.sh` before opening a PR.
6. If you add/change a QF primitive, update `Plan/16-qf-language-registry.md`, builder vocab/manifest and docs.
7. PR description: what changed, why, tests/commands run, evidence/results, migration/version notes, docs updated.

## Reporting bugs / requesting features

Use the GitHub issue templates/forms or open an issue with:
- expected vs actual behavior
- minimal YAML/repro + test command
- environment (`python --version`, DB, Bend version)
- logs/errors (redact secrets)

Security issues: do **not** open public issues — follow [SECURITY.md](SECURITY.md).

## Code of conduct

Be respectful, constructive and collaborative. Harassment, discrimination or abusive behavior is not tolerated. Maintainers may moderate contributions/comments to keep the project healthy.

## License

By contributing you agree your contributions are licensed under the [MIT License](LICENSE).
