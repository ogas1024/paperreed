from __future__ import annotations

import asyncio
import json
import tomllib
from pathlib import Path

import typer
from pydantic import ValidationError

from paperreed.api.app import create_app
from paperreed.api.container import build_container
from paperreed.cli.sandbox import SandboxScenario, seed_sandbox
from paperreed.core.backup import create_backup, restore_backup
from paperreed.core.config import get_settings
from paperreed.core.db import build_engine
from paperreed.core.storage import DomainError
from paperreed.modules.evaluation.schemas import CorpusFreezeConfig, EvalRunConfig
from paperreed.modules.evaluation.service import EvalLayer, EvaluationService
from paperreed.modules.identity.schemas import InitAdminRequest
from paperreed.worker.main import WorkerRunner

app = typer.Typer(name="paperreed", help="PaperReed system management & evaluation CLI.")
contracts_app = typer.Typer(help="OpenAPI contract export & drift check.")
admin_app = typer.Typer(help="Instance administrator commands.")
eval_app = typer.Typer(help="EXP-001 reproducible evaluation commands.")
backup_app = typer.Typer(help="OPS-002 sanitized backup & restore commands.")
sandbox_app = typer.Typer(help="Ephemeral manual-testing sandbox commands.")

app.add_typer(contracts_app, name="contracts")
app.add_typer(admin_app, name="admin")
app.add_typer(eval_app, name="eval")
app.add_typer(backup_app, name="backup")
app.add_typer(sandbox_app, name="sandbox")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def _default_contract_path() -> Path:
    return _repo_root() / "contracts" / "openapi.json"


@contracts_app.command("export")
def contracts_export(
    output: Path | None = typer.Option(None, help="Target openapi.json path."),
    check: bool = typer.Option(False, "--check", help="Fail if output differs from generated."),
) -> None:
    """Export FastAPI OpenAPI JSON or verify zero drift against committed file."""
    target = output or _default_contract_path()
    schema = create_app().openapi()
    rendered = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if check:
        if not target.exists():
            typer.echo(f"Missing contract file: {target}", err=True)
            raise typer.Exit(code=1)
        existing = target.read_text(encoding="utf-8")
        if existing != rendered:
            typer.echo(
                f"Contract drift detected in {target}. Run `paperreed contracts export`.",
                err=True,
            )
            raise typer.Exit(code=1)
        typer.echo(f"OK: {target} matches FastAPI OpenAPI schema.")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered, encoding="utf-8")
    typer.echo(f"Exported OpenAPI schema to {target}")


@admin_app.command("bootstrap")
def admin_bootstrap(
    username: str = typer.Option(..., "--username", prompt=True, help="Initial admin username."),
    password: str = typer.Option(
        ...,
        "--password",
        prompt=True,
        hide_input=True,
        confirmation_prompt=True,
        help="Initial admin password (min 8 chars).",
    ),
) -> None:
    """Initialize the first administrator account on an empty instance."""
    try:
        InitAdminRequest(username=username, password=password)
    except ValidationError:
        raise typer.BadParameter(
            "Use 3-64 letters, digits, dots, underscores or hyphens for the username "
            "and 8-128 characters for the password."
        ) from None
    container = build_container(get_settings())
    try:
        user = container.identity.init_admin(username=username, password=password)
        typer.echo(f"Created initial admin account: {user.username} ({user.id})")
    except DomainError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from None
    finally:
        container.dispose()


@eval_app.command("smoke")
def eval_smoke(
    offline: bool = typer.Option(True, "--offline/--online", help="Run offline smoke check."),
) -> None:
    """Verify tokenizer & evaluation runtime readiness without network calls."""
    import tiktoken

    from paperreed.core.text import cut_zh_exact, jieba_dict_sha256

    enc = tiktoken.get_encoding("cl100k_base")
    tokens = enc.encode("2D-DFT frequency decomposition PSNR")
    zh_words = cut_zh_exact("低光图像增强频域分解")
    dict_hash = jieba_dict_sha256()
    if not tokens or not zh_words:
        raise typer.Exit(code=1)
    mode = "offline" if offline else "online"
    typer.echo(
        f"Eval smoke ({mode}) OK: tiktoken={len(tokens)} tokens, "
        f"jieba={zh_words}, dict_sha256={dict_hash[:12]}..."
    )


@eval_app.command("freeze")
def eval_freeze(
    config: Path = typer.Option(..., "--config", help="Path to corpus.toml config."),
    base_dir: Path | None = typer.Option(None, "--base-dir", help="Repo root base directory."),
) -> None:
    """Import corpus into dedicated eval account and freeze pinned parse revisions."""
    raw = tomllib.loads(config.read_text(encoding="utf-8"))
    cfg = CorpusFreezeConfig.model_validate(raw)
    root = base_dir.resolve() if base_dir is not None else _repo_root()
    container = build_container(get_settings())
    worker = WorkerRunner(container, worker_id="eval-cli-worker")
    try:
        res = asyncio.run(
            container.evaluation.freeze_corpus(cfg, base_dir=root, worker_drain=worker.drain)
        )
        typer.echo(json.dumps(res.model_dump(mode="json"), ensure_ascii=False, indent=2))
    except DomainError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from None
    finally:
        container.dispose()


@eval_app.command("run")
def eval_run(
    config: Path = typer.Option(..., "--config", help="Path to dev.toml or test-locked.toml."),
    layer: str = typer.Option(
        "retrieval", "--layer", help="Evaluation layer: retrieval | fixed_rag | agent | all."
    ),
    run_id: str | None = typer.Option(None, "--run-id", help="Optional explicit run ID."),
    base_dir: Path | None = typer.Option(None, "--base-dir", help="Repo root base directory."),
) -> None:
    """Run EXP-001 Layer 1 (retrieval), Layer 2 (fixed RAG), and/or Layer 3 (agent)."""
    if layer not in ("retrieval", "fixed_rag", "agent", "all"):
        typer.echo(f"Invalid --layer: {layer}", err=True)
        raise typer.Exit(code=2)
    layer_lit: EvalLayer = layer
    raw = tomllib.loads(config.read_text(encoding="utf-8"))
    cfg = EvalRunConfig.model_validate(raw)
    root = base_dir.resolve() if base_dir is not None else _repo_root()
    container = build_container(get_settings())
    try:
        out_dir = asyncio.run(
            container.evaluation.run_evaluation(
                cfg,
                layer=layer_lit,
                base_dir=root,
                run_id=run_id,
            )
        )
        typer.echo(f"Evaluation completed: {out_dir}")
    except DomainError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from None
    finally:
        container.dispose()


def _resolve_run_dir(run: str, base_dir: Path | None) -> Path:
    p = Path(run)
    if p.is_dir():
        return p.resolve()
    root = base_dir.resolve() if base_dir is not None else _repo_root()
    candidate = root / "experiments" / "runs" / run
    if candidate.is_dir():
        return candidate.resolve()
    return p.resolve()


@eval_app.command("replay")
def eval_replay(
    run: str = typer.Option(..., "--run", help="Run ID or path to run directory."),
    offline: bool = typer.Option(True, "--offline/--online", help="Offline disk-only replay."),
    base_dir: Path | None = typer.Option(None, "--base-dir", help="Repo root base directory."),
) -> None:
    """Recompute BM25/vector/RRF scores & rankings from frozen run artifacts (zero network/DB)."""
    if not offline:
        typer.echo("Online replay is not supported; use --offline.", err=True)
        raise typer.Exit(code=2)
    run_dir = _resolve_run_dir(run, base_dir)
    res = EvaluationService.replay_offline(run_dir)
    typer.echo(json.dumps(res.model_dump(mode="json"), ensure_ascii=False, indent=2))
    if not res.verified:
        raise typer.Exit(code=1)


@eval_app.command("rescore")
def eval_rescore(
    run: str = typer.Option(..., "--run", help="Run ID or path to run directory."),
    verify: bool = typer.Option(True, "--verify/--no-verify", help="Verify checksums & summary."),
    sample: int = typer.Option(3, "--sample", help="Number of questions to audit in detail."),
    seed: int = typer.Option(42, "--seed", help="Deterministic sampling seed."),
    base_dir: Path | None = typer.Option(None, "--base-dir", help="Repo root base directory."),
) -> None:
    """Verify SHA256SUMS, recompute all summary metrics from rankings.jsonl, and sample audit."""
    run_dir = _resolve_run_dir(run, base_dir)
    res = EvaluationService.rescore_and_verify(run_dir, sample=sample, seed=seed)
    typer.echo(json.dumps(res.model_dump(mode="json"), ensure_ascii=False, indent=2))
    if verify and (not res.sha256_verified or not res.summary_matches):
        raise typer.Exit(code=1)


@backup_app.command("create")
def backup_create(
    output: Path = typer.Option(..., "--output", "-o", help="Output .tar.zst archive path."),
    timeout: float = typer.Option(30.0, "--timeout", help="Seconds to wait for in-flight tasks."),
) -> None:
    """Create a consistent, secret-scrubbed .tar.zst backup archive (OPS-002 / V13)."""
    settings = get_settings()
    db_url = settings.database_migration_url or settings.database_url
    engine = build_engine(db_url)
    try:
        res = create_backup(
            admin_engine=engine,
            data_dir=settings.data_dir,
            output_path=output.resolve(),
            timeout_sec=timeout,
        )
        typer.echo(
            json.dumps(
                {
                    "output_path": res.output_path,
                    "schema_revision": res.schema_revision,
                    "table_counts": res.table_counts,
                    "file_count": res.file_count,
                    "archive_bytes": res.archive_bytes,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    except DomainError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from None
    finally:
        engine.dispose()


@app.command("restore")
def restore_cmd(
    input_path: Path = typer.Option(..., "--input", "-i", help="Input .tar.zst backup archive."),
    require_empty: bool = typer.Option(
        True,
        "--require-empty/--allow-non-empty",
        help="Refuse restoring into a non-empty database or data directory.",
    ),
) -> None:
    """Restore a .tar.zst backup into an isolated empty database and data directory (OPS-002)."""
    settings = get_settings()
    db_url = settings.database_migration_url or settings.database_url
    engine = build_engine(db_url)
    try:
        res = restore_backup(
            admin_engine=engine,
            data_dir=settings.data_dir,
            input_path=input_path.resolve(),
            require_empty=require_empty,
        )
        typer.echo(
            json.dumps(
                {
                    "schema_revision": res.schema_revision,
                    "restored_tables": res.restored_tables,
                    "restored_files": res.restored_files,
                    "blocked_tasks": res.blocked_tasks,
                    "new_instance_id": res.new_instance_id,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    except DomainError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from None
    finally:
        engine.dispose()


@sandbox_app.command("seed")
def sandbox_seed(
    scenario: str = typer.Option(
        "demo", "--scenario", help="Seed scenario: demo (full fixture) | empty (admin only)."
    ),
    username: str = typer.Option("demo", "--username", help="Sandbox admin username."),
    password: str = typer.Option("demo123456", "--password", help="Sandbox admin password."),
    synthetic_only: bool = typer.Option(
        False,
        "--synthetic-only",
        help="Always generate synthetic PDFs instead of reading datasets/papers/.",
    ),
) -> None:
    """Seed an empty ephemeral sandbox database with maintainable UAT fixtures."""
    if scenario not in ("demo", "empty"):
        typer.echo(f"Invalid --scenario: {scenario} (expected 'demo' or 'empty')", err=True)
        raise typer.Exit(code=2)
    scenario_lit: SandboxScenario = scenario
    settings = get_settings()
    if settings.app_env == "production":
        typer.echo("Refusing to seed a production instance (APP_ENV=production).", err=True)
        raise typer.Exit(code=1)
    papers_dir = None if synthetic_only else _repo_root() / "datasets" / "papers"
    container = build_container(settings)
    try:
        res = seed_sandbox(
            container,
            username=username,
            password=password,
            scenario=scenario_lit,
            papers_dir=papers_dir,
        )
        typer.echo(
            json.dumps(
                {
                    "scenario": res.scenario,
                    "username": res.username,
                    "papers": res.paper_count,
                    "folders": res.folder_count,
                    "tags": res.tag_count,
                    "annotations": res.annotation_count,
                    "notes": res.note_count,
                    "projects": res.project_count,
                },
                ensure_ascii=False,
            )
        )
    except DomainError as exc:
        typer.echo(f"Error [{exc.code}]: {exc.message}", err=True)
        raise typer.Exit(code=1) from None
    finally:
        container.dispose()
