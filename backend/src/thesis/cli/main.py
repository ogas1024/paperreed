from __future__ import annotations

import json
from pathlib import Path

import typer

from thesis.api.app import create_app
from thesis.api.container import build_container
from thesis.core.config import get_settings
from thesis.core.storage import DomainError

app = typer.Typer(name="thesis", help="Thesis system management & evaluation CLI.")
contracts_app = typer.Typer(help="OpenAPI contract export & drift check.")
admin_app = typer.Typer(help="Instance administrator commands.")
eval_app = typer.Typer(help="EXP-001 reproducible evaluation commands.")

app.add_typer(contracts_app, name="contracts")
app.add_typer(admin_app, name="admin")
app.add_typer(eval_app, name="eval")


def _default_contract_path() -> Path:
    return Path(__file__).resolve().parents[4] / "contracts" / "openapi.json"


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
                f"Contract drift detected in {target}. Run `thesis contracts export`.",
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

    from thesis.core.text import cut_zh_exact, jieba_dict_sha256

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
