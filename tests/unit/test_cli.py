from __future__ import annotations

import sys

from app import cli


def test_run_pipeline_cli_passes_source_and_quota(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_run(
        limit: int,
        per_source_limit: int,
        source_key: str | None,
        max_pages: int,
    ) -> None:
        captured.update(
            limit=limit,
            per_source_limit=per_source_limit,
            source_key=source_key,
            max_pages=max_pages,
        )

    monkeypatch.setattr(cli, "_run", fake_run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "cli.py",
            "run-pipeline",
            "--limit",
            "5",
            "--per-source-limit",
            "2",
            "--source",
            "qingdao_qd_jyzc",
            "--max-pages",
            "4",
        ],
    )
    cli.main()
    assert captured == {
        "limit": 5,
        "per_source_limit": 2,
        "source_key": "qingdao_qd_jyzc",
        "max_pages": 4,
    }
