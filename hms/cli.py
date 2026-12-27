"""QF command line interface.

Run ``qf --help`` after ``pip install -e .``.  Every command supports
``--json`` for CI-friendly machine-readable output and returns non-zero on
validation/test/deployment failures.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import click

from hms import __version__ as VERSION
from hms.services import qf_project
from hms.services.qf_project import QFProjectError


def _resolve_project(project_path: str | None, require: bool = True):
    return qf_project.load_project(project_path, require=require)


def _emit_json(payload: dict) -> None:
    click.echo(json.dumps(payload, indent=2, default=str, sort_keys=False))


def _fail(message: str, json_output: bool = False) -> None:
    if json_output:
        _emit_json({'ok': False, 'error': message})
        raise click.exceptions.Exit(1)
    raise click.ClickException(message)


def _project_or_fail(ctx, project_path: str | None, json_output: bool):
    try:
        return _resolve_project(project_path, require=True)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        raise  # pragma: no cover - _fail exits


def _add_common_options(func):
    func = click.option('--json', 'json_output', is_flag=True, default=False,
                        help='Emit machine-readable JSON output.')(func)
    func = click.option('--project', '-p', 'project_path', default=None,
                        type=click.Path(dir_okay=True, file_okay=True),
                        help='Project directory or qf.project.yaml.')(func)
    return func


@click.group(context_settings={'help_option_names': ['-h', '--help']})
@click.version_option(VERSION, '--version', prog_name='qf',
                      message='%(prog)s %(version)s')
def cli() -> None:
    """QF — declarative, metadata-driven low-code application platform."""


@cli.command('new')
@click.argument('name')
@click.option('--template', default='starter',
              help='Scaffold template: starter, warehouse_erp.')
@click.option('--directory', '--path', 'directory', default=None,
              type=click.Path(dir_okay=True, file_okay=False),
              help='Destination directory (default: ./<name>).')
@click.option('--force', is_flag=True, default=False,
              help='Replace a non-empty destination directory.')
@click.option('--database-url', default=None,
              help='Override the generated project database URL.')
@click.option('--json', 'json_output', is_flag=True, default=False)
def new_project(name: str, template: str, directory: str | None, force: bool,
                database_url: str | None, json_output: bool) -> None:
    """Create a new QF project from a bundled template."""
    try:
        result = qf_project.create_project(
            name, directory=directory, template=template, force=force,
            database_url=database_url)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    result['ok'] = True
    if json_output:
        _emit_json(result)
        return
    click.echo(f"Created {result['template']} project {result['name']} at "
               f"{result['path']}")
    click.echo(f"  database: {result['database_url']}")
    click.echo(f"  next: cd {Path(result['path']).name} && qf db reset && "
               "qf validate && qf test")


@cli.command('init')
@click.argument('name')
@click.option('--template', default='starter')
@click.option('--directory', '--path', 'directory', default=None,
              type=click.Path(dir_okay=True, file_okay=False))
@click.option('--force', is_flag=True, default=False)
@click.option('--database-url', default=None)
@click.option('--json', 'json_output', is_flag=True, default=False)
def init_project(name: str, template: str, directory: str | None, force: bool,
                 database_url: str | None, json_output: bool) -> None:
    """Alias for `qf new`."""
    new_project.callback(name, template, directory, force, database_url,
                         json_output)


@cli.command('templates')
@click.option('--json', 'json_output', is_flag=True, default=False)
def templates_command(json_output: bool) -> None:
    """List bundled project templates."""
    rows = []
    for name in qf_project.TEMPLATES:
        source = qf_project.template_source(name)
        rows.append({'name': name,
                     'available': bool(source and source.is_dir()),
                     'path': str(source) if source else None})
    if json_output:
        _emit_json({'ok': True, 'templates': rows})
        return
    for row in rows:
        click.echo(f"{row['name']:<14} {'available' if row['available'] else 'missing'}")


@cli.command('validate')
@_add_common_options
def validate_command(project_path: str | None, json_output: bool) -> None:
    """Validate YAML, schema, permissions, rules, services, pages and refs."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    try:
        result = qf_project.validate_project(project)
    except Exception as exc:
        _fail(f'validation failed: {exc}', json_output)
        return
    result['project'] = qf_project.project_summary(project)
    if json_output:
        _emit_json(result)
    else:
        if result['ok']:
            counts = result['counts']
            click.echo(
                f"OK {project.name}: {counts.get('tables', 0)} tables, "
                f"{counts.get('relations', 0)} relations, "
                f"{counts.get('pages', 0)} pages, "
                f"{counts.get('services', 0)} services")
        for error in result['errors']:
            click.echo(f'ERROR: {error}', err=True)
        for warning in result['warnings']:
            click.echo(f'WARN: {warning}', err=True)
        if not result['ok']:
            click.echo(f"Validation failed with {len(result['errors'])} error(s).",
                       err=True)
    if not result['ok']:
        raise click.exceptions.Exit(1)


@cli.command('lint')
@_add_common_options
def lint_command(project_path: str | None, json_output: bool) -> None:
    """Run project validation plus YAML hygiene checks."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    try:
        result = qf_project.validate_project(project)
    except Exception as exc:
        _fail(f'validation failed: {exc}', json_output)
        return
    warnings = list(result.get('warnings') or [])
    for path in qf_project.project_yaml_files(project):
        try:
            text = path.read_text(encoding='utf-8')
        except OSError as exc:
            result['errors'].append(f'{path}: {exc}')
            continue
        if '\r\n' in text:
            warnings.append(f"{path.relative_to(project.root)}: CRLF line endings")
        for number, line in enumerate(text.splitlines(), 1):
            if line.rstrip() != line:
                warnings.append(
                    f"{path.relative_to(project.root)}:{number}: trailing whitespace")
                break
    result['ok'] = not result['errors']
    result['warnings'] = warnings
    result['command'] = 'lint'
    if json_output:
        _emit_json(result)
    else:
        for error in result['errors']:
            click.echo(f'ERROR: {error}', err=True)
        for warning in warnings:
            click.echo(f'WARN: {warning}', err=True)
        if result['ok']:
            click.echo(f"LINT OK {project.name} "
                       f"({len(warnings)} warning(s))")
    if not result['ok']:
        raise click.exceptions.Exit(1)


@cli.command('fmt')
@click.option('--check', is_flag=True, default=False,
              help='Fail if any YAML file would change.')
@_add_common_options
def fmt_command(check: bool, project_path: str | None, json_output: bool) -> None:
    """Canonicalise project YAML files."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    try:
        result = qf_project.format_project(project, check=check)
    except Exception as exc:
        _fail(f'format failed: {exc}', json_output)
        return
    if json_output:
        _emit_json(result)
    else:
        action = 'would change' if check else 'formatted'
        click.echo(f"{action}: {len(result['changed'])} file(s), "
                   f"{result['unchanged']} unchanged")
        for path in result['changed']:
            click.echo(f"  {path}")
    if not result['ok']:
        raise click.exceptions.Exit(1)


@cli.command('test')
@click.option('--profile', default='test', show_default=True)
@_add_common_options
def test_command(profile: str, project_path: str | None,
                 json_output: bool) -> None:
    """Run generated project tests against an isolated temporary SQLite DB."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    try:
        result = qf_project.run_project_tests(
            project, profile=profile, json_output=json_output)
    except Exception as exc:
        _fail(f'test setup failed: {exc}', json_output)
        return
    if json_output:
        _emit_json(result)
    else:
        for item in result['tests']:
            if item.get('output'):
                click.echo(item['output'])
            if item.get('error'):
                click.echo(item['error'], err=True)
            status = 'PASS' if item['ok'] else 'FAIL'
            click.echo(f"{status} {item['test']}")
        if result.get('error') and not result['tests']:
            click.echo(f"ERROR: {result['error']}", err=True)
    if not result['ok']:
        raise click.exceptions.Exit(1)


@cli.command('dev')
@click.option('--host', default=None, help='Bind host (default 127.0.0.1).')
@click.option('--port', type=int, default=None, help='Bind port (default 5000).')
@click.option('--profile', default='development', show_default=True)
@click.option('--no-migrate', is_flag=True, default=False,
              help='Skip schema/seed preparation before serving.')
@_add_common_options
def dev_command(host: str | None, port: int | None, profile: str,
                no_migrate: bool, project_path: str | None,
                json_output: bool) -> None:
    """Run the project development server."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    host = host or os.environ.get('QF_HOST') or '127.0.0.1'
    port = int(port or os.environ.get('QF_PORT') or 5000)
    try:
        if not no_migrate:
            qf_project.run_db_subprocess('migrate', project, profile=profile)
        env = qf_project.project_env(project, profile=profile,
                                     auto_migrate=not no_migrate)
        for key, value in env.items():
            os.environ[key] = value
        os.makedirs(project.root / 'instance', exist_ok=True)
        from hms import create_app
        app = create_app()
        click.echo(f'Serving {project.name} at http://{host}:{port} '
                   f'(database: {env["DATABASE_URL"]})')
        app.run(host=host, port=port, debug=False, use_reloader=False)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
    except Exception as exc:
        _fail(f'dev server failed: {exc}', json_output)


@cli.group('db')
def db_group() -> None:
    """Manage the project SQLite database."""


def _db_command(action: str):
    def decorator(func):
        func = click.option('--profile', default='development',
                            show_default=True)(func)
        func = click.option('--database', default=None,
                            help='Override database URL for this command.')(func)
        func = click.option('--destructive', is_flag=True, default=False,
                            help='Allow safe-engine destructive table rebuilds.')(
            func)
        func = _add_common_options(func)
        return func
    return decorator


@db_group.command('reset')
@_db_command('reset')
def db_reset_command(profile: str, database: str | None, destructive: bool,
                     project_path: str | None, json_output: bool) -> None:
    """Drop everything, recreate the project schema and seed admin."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    try:
        result = qf_project.run_db_subprocess(
            'reset', project, database_url=database, profile=profile,
            destructive=destructive)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    failed = (result.get('migrations') or {}).get('failed') or []
    result['ok'] = not failed
    if json_output:
        _emit_json(result)
    else:
        schema = result.get('schema') or {}
        click.echo(f"Reset {result['database']}")
        click.echo(f"  tables created: {schema.get('tables_created', 0)}, "
                   f"indexes: {schema.get('indexes_created', 0)}")
        seed = result.get('seed') or {}
        if seed:
            click.echo(f"  pages synced: {seed.get('pages', 0)}, "
                       f"login: {seed.get('admin', 'admin')} / admin123")
        for item in failed:
            click.echo(
                f"ERROR: migration {item.get('id')}: {item.get('error')}",
                err=True)
    if failed:
        raise click.exceptions.Exit(1)


@db_group.command('migrate')
@_db_command('migrate')
def db_migrate_command(profile: str, database: str | None, destructive: bool,
                       project_path: str | None, json_output: bool) -> None:
    """Apply safe schema changes and pending declarative migrations."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    try:
        result = qf_project.run_db_subprocess(
            'migrate', project, database_url=database, profile=profile,
            destructive=destructive)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    failed = (result.get('migrations') or {}).get('failed') or []
    result['ok'] = not failed
    if json_output:
        _emit_json(result)
    else:
        schema = result.get('schema') or {}
        click.echo(f"Migrated {result['database']}")
        click.echo(f"  schema changes: {schema.get('applied', 0)}, "
                   f"skipped: {len(schema.get('skipped') or [])}")
        if result.get('migrations'):
            mig = result['migrations']
            click.echo(f"  migrations applied: {len(mig.get('applied') or [])}, "
                       f"failed: {len(mig.get('failed') or [])}")
        for item in failed:
            click.echo(
                f"ERROR: migration {item.get('id')}: {item.get('error')}",
                err=True)
    if failed:
        raise click.exceptions.Exit(1)


@db_group.command('status')
@_db_command('status')
@click.option('--strict', is_flag=True, default=False,
              help='Exit non-zero when the database is not in sync.')
def db_status_command(profile: str, database: str | None, destructive: bool,
                      strict: bool, project_path: str | None,
                      json_output: bool) -> None:
    """Show schema/migration status for the project database."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    try:
        result = qf_project.run_db_subprocess(
            'status', project, database_url=database, profile=profile,
            destructive=destructive)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    strict_failure = strict and not result.get('in_sync')
    result['ok'] = not strict_failure
    if json_output:
        _emit_json(result)
    else:
        tables = result.get('tables') or {}
        migrations = result.get('migrations') or {}
        click.echo(f"Database: {result['database']}")
        click.echo(f"  initialized: {'yes' if result.get('exists') else 'no'}")
        click.echo(f"  tables: {tables.get('live', 0)} / "
                   f"{tables.get('expected', 0)} expected")
        click.echo(f"  migrations: {migrations.get('total', 0)} total, "
                   f"{len(migrations.get('applied') or [])} applied, "
                   f"{len(migrations.get('pending') or [])} pending")
        click.echo(f"  in sync: {'yes' if result.get('in_sync') else 'no'}")
    if strict and not result.get('in_sync'):
        raise click.exceptions.Exit(1)


def _export(project_path: str | None, output: str | None, fmt: str,
            json_output: bool) -> None:
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    validation = qf_project.validate_project(project)
    if not validation['ok']:
        payload = {'ok': False, 'error': 'project validation failed',
                   'validation': validation}
        if json_output:
            _emit_json(payload)
        else:
            for error in validation['errors']:
                click.echo(f'ERROR: {error}', err=True)
        raise click.exceptions.Exit(1)
    try:
        result = qf_project.export_project(project, output=output, fmt=fmt)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    if json_output:
        _emit_json(result)
    else:
        click.echo(f"Exported {result['files']} file(s) to {result['path']} "
                   f"({result['bytes']} bytes)")


@cli.command('export')
@click.option('-o', '--output', default=None, type=click.Path())
@click.option('--format', 'fmt', default='zip', show_default=True)
@_add_common_options
def export_command(output: str | None, fmt: str, project_path: str | None,
                   json_output: bool) -> None:
    """Build a portable project archive."""
    _export(project_path, output, fmt, json_output)


@cli.command('build')
@click.option('-o', '--output', default=None, type=click.Path())
@click.option('--format', 'fmt', default='zip', show_default=True)
@_add_common_options
def build_command(output: str | None, fmt: str, project_path: str | None,
                  json_output: bool) -> None:
    """Validate and build a deployable project bundle (zip)."""
    _export(project_path, output, fmt, json_output)


@cli.group('pack')
def pack_group() -> None:
    """Inspect QF runtime packs and enable them for a project."""


@pack_group.command('list')
@_add_common_options
def pack_list_command(project_path: str | None, json_output: bool) -> None:
    """List runtime packs and whether they are enabled for the project."""
    try:
        project = _resolve_project(project_path, require=False)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    if project is not None and project.config_path is None and not project.legacy:
        project = None
    rows = qf_project.list_packs(project)
    if json_output:
        _emit_json({'ok': True, 'packs': rows})
        return
    for row in rows:
        state = 'runtime' if row['available'] else 'missing'
        if project is None:
            enabled = '-'
        else:
            enabled = 'enabled' if row['enabled'] else 'disabled'
        click.echo(f"{row['name']:<18} {state:<8} {enabled:<9} "
                   f"connectors={'yes' if row['connectors'] else 'no'}")


@pack_group.command('install')
@click.argument('pack_names', nargs=-1, required=True)
@_add_common_options
def pack_install_command(pack_names: tuple[str, ...],
                         project_path: str | None, json_output: bool) -> None:
    """Enable one or more runtime packs in the current project config."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    installed = []
    try:
        qf_project.validate_pack_names(pack_names)
        for name in pack_names:
            installed.append(qf_project.install_pack(project, name))
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    result = {'ok': True, 'installed': installed,
              'packs': project.packs}
    if json_output:
        _emit_json(result)
    else:
        for item in installed:
            action = ('already enabled' if item.get('already_enabled')
                      else 'enabled')
            click.echo(f"Pack {item['name']} {action} "
                       f"(runtime: {item['runtime_path']})")
        click.echo(f"Enabled packs: {', '.join(project.packs)}")


@cli.command('deploy')
@click.option('--adapter', default=None,
              help='Deploy adapter: local, docker, systemd (or config).')
@click.option('--dry-run', is_flag=True, default=False,
              help='Print planned files/commands without writing.')
@click.option('--host', default='127.0.0.1', show_default=True)
@click.option('--port', type=int, default=5000, show_default=True)
@_add_common_options
def deploy_command(adapter: str | None, dry_run: bool, host: str, port: int,
                   project_path: str | None, json_output: bool) -> None:
    """Generate deployment configuration using a pluggable adapter."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    if not dry_run:
        validation = qf_project.validate_project(project)
        if not validation['ok']:
            payload = {'ok': False, 'error': 'project validation failed',
                       'validation': validation}
            if json_output:
                _emit_json(payload)
            else:
                for error in validation['errors']:
                    click.echo(f'ERROR: {error}', err=True)
            raise click.exceptions.Exit(1)
    try:
        result = qf_project.deploy_project(
            project, adapter=adapter, dry_run=dry_run, host=host, port=port)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    if json_output:
        _emit_json(result)
    else:
        label = 'Planned' if dry_run else 'Wrote'
        click.echo(f"{label} {result['adapter']} deployment files: "
                   f"{', '.join(result['files'])}")
        for command in result['commands']:
            click.echo(f"  {command}")


@cli.command('doctor')
@click.option('--profile', default='development', show_default=True)
@_add_common_options
def doctor_command(profile: str, project_path: str | None,
                   json_output: bool) -> None:
    """Check environment, project configuration, database and validators."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    result = qf_project.doctor_project(project, profile=profile)
    if json_output:
        _emit_json(result)
    else:
        for check in result['checks']:
            status = 'PASS' if check['ok'] else ('FAIL' if check['required']
                                                 else 'WARN')
            click.echo(f"[{status}] {check['name']}: {check['detail']}")
        click.echo(f"Doctor: {result['passed']}/{result['total']} checks passed")
    if not result['ok']:
        raise click.exceptions.Exit(1)


@cli.group('generate')
def generate_group() -> None:
    """Generate declarative project modules."""


@generate_group.command('module')
@click.argument('name')
@click.option('--label', default=None)
@_add_common_options
def generate_module_command(name: str, label: str | None,
                            project_path: str | None,
                            json_output: bool) -> None:
    """Generate a CRUD ERP module (table, page, service, views, commands)."""
    project = _project_or_fail(click.get_current_context(), project_path,
                               json_output)
    try:
        result = qf_project.generate_module(project, name, label=label)
    except QFProjectError as exc:
        _fail(str(exc), json_output)
        return
    validation = qf_project.validate_project(project)
    result['validation'] = validation
    result['ok'] = validation['ok']
    if json_output:
        _emit_json(result)
    else:
        click.echo(f"Generated module {result['module']} -> "
                   f"{result['table']}, {result['page_file']}, "
                   f"{result['service_file']}")
        if not validation['ok']:
            for error in validation['errors']:
                click.echo(f'ERROR: {error}', err=True)
    if not validation['ok']:
        raise click.exceptions.Exit(1)


@cli.command('_internal-db', hidden=True)
@click.option('--action', required=True, type=click.Choice(
    ['reset', 'migrate', 'status']))
@click.option('--project', 'project_path', required=True)
@click.option('--database', default=None)
@click.option('--destructive', is_flag=True, default=False)
def internal_db_command(action: str, project_path: str, database: str | None,
                        destructive: bool) -> None:
    project = qf_project.load_project(project_path)
    try:
        result = qf_project.internal_db_action(
            action, project, database_url=database, destructive=destructive)
    except Exception as exc:
        click.echo(json.dumps({'ok': False, 'error': str(exc)}))
        raise click.exceptions.Exit(1)
    click.echo(json.dumps(result, default=str))


def main() -> None:
    cli()


if __name__ == '__main__':
    main()
