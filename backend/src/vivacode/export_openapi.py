import argparse
import base64
import json
import logging
import sys
from pathlib import Path

from pydantic import SecretStr

from vivacode.config import Settings
from vivacode.main import create_app


def _build_openapi_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://openapi:openapi@localhost:5432/openapi",
        session_secret=SecretStr("openapi-dummy-secret"),
        token_encryption_key=SecretStr(
            base64.urlsafe_b64encode(b"vivacode-openapi-dummy-key-32byt").decode("ascii")
        ),
        cron_secret=SecretStr("openapi-dummy-cron"),
        frontend_url="http://localhost:3000",
        llm_provider_override="fake",
    )


def export_openapi_schema(output: Path | None = None) -> None:
    """Generate the OpenAPI JSON schema and write it to stdout or a file."""
    logging.disable(logging.CRITICAL)
    try:
        application = create_app(settings=_build_openapi_settings())
        schema_json = json.dumps(application.openapi(), indent=2) + "\n"
    finally:
        logging.disable(logging.NOTSET)

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(schema_json, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(schema_json)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Export VivaCode OpenAPI schema as JSON.")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional output file path (UTF-8). Defaults to stdout.",
    )
    args = parser.parse_args(argv)
    export_openapi_schema(output=args.output)


if __name__ == "__main__":
    main()
