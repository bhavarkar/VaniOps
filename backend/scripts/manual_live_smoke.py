"""Manual, explicitly authorized live Gemini connectivity smoke test (DO NOT RUN IN CI).

Refuses to execute unless:
1. ``--authorize-live-test`` CLI flag is passed.
2. ``VANIOPS_ALLOW_LIVE_MODEL_CALLS=true`` is set in environment.
3. ``VANIOPS_VOICE_PROVIDER=gemini_live`` and ``VANIOPS_OFFLINE_MODE=false``.
4. Resource project and isolated ADC quota project both equal ``vaniops-hackathon``.
5. Model identifier is in ``SUPPORTED_GEMINI_LIVE_MODELS``.

Enforces 1 connection attempt, 1 session, <= 60s total duration, 1 short synthetic
utterance, no retry, no fallback, no grounding, no Firestore, and no writes.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.audit import AuditLogger
from app.config import (
    AUTHORIZED_GCP_PROJECT_ID,
    SUPPORTED_GEMINI_LIVE_MODELS,
    ConfigurationError,
    load_isolated_adc_credentials,
    load_settings,
)
from app.repository import InMemoryEnterpriseRepository
from app.tools import EnterpriseToolRegistry
from app.voice_provider import VertexGeminiLiveProvider

MAX_SMOKE_DURATION_SECONDS = 60.0
SYNTHETIC_SMOKE_UTTERANCE = "VaniOps synthetic check: CNC-04 fault E-402."


async def _collect_until_turn(session) -> list[dict]:
    events = []
    async for ev in session.events():
        events.append(ev)
        if ev.get("type") in {"turn_complete", "usage", "error"}:
            break
    return events


async def run_live_smoke(
    *,
    credentials_loader: Callable[[], tuple[object, str]] | None = None,
    provider_factory: Callable[..., VertexGeminiLiveProvider] | None = None,
) -> list[dict]:
    settings = load_settings()
    if settings.gcp_project_id != AUTHORIZED_GCP_PROJECT_ID:
        raise ConfigurationError("Unauthorized GCP project.")
    if settings.gemini_live_model not in SUPPORTED_GEMINI_LIVE_MODELS:
        raise ConfigurationError("Unverified Gemini Live model identifier.")
    if (
        settings.offline_mode
        or not settings.allow_live_model_calls
        or settings.voice_provider_mode != "gemini_live"
    ):
        raise ConfigurationError(
            "Live test requires VANIOPS_OFFLINE_MODE=false, "
            "VANIOPS_VOICE_PROVIDER=gemini_live, and VANIOPS_ALLOW_LIVE_MODEL_CALLS=true."
        )
    if settings.repository_mode != "synthetic_in_memory" or settings.enable_cloud_firestore:
        raise ConfigurationError("Firestore must remain disabled during M2 live smoke test.")
    if settings.enable_write_tools:
        raise ConfigurationError("Enterprise write tools must remain disabled.")

    loader = credentials_loader or load_isolated_adc_credentials
    creds, _ = loader()

    audit = AuditLogger()
    repo = InMemoryEnterpriseRepository()
    registry = EnterpriseToolRegistry(repo, settings, audit)
    if provider_factory is not None:
        provider = provider_factory(settings, registry, audit, credentials_loader=lambda: (creds, AUTHORIZED_GCP_PROJECT_ID))
    else:
        provider = VertexGeminiLiveProvider(
            settings,
            registry,
            audit,
            credentials_loader=lambda: (creds, AUTHORIZED_GCP_PROJECT_ID),
        )

    max_timeout = min(MAX_SMOKE_DURATION_SECONDS, float(settings.effective_max_session_duration_seconds))
    session = None
    try:
        async def _execute_single_session() -> list[dict]:
            nonlocal session
            session = await provider.open_session(session_id="manual-live-smoke")
            await session.send_text(SYNTHETIC_SMOKE_UTTERANCE)
            return await _collect_until_turn(session)

        return await asyncio.wait_for(_execute_single_session(), timeout=max_timeout)
    finally:
        if session is not None:
            await session.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manual VaniOps Gemini Live smoke test.")
    parser.add_argument(
        "--authorize-live-test",
        action="store_true",
        help="Explicitly authorize a single live Gemini API session in vaniops-hackathon.",
    )
    args = parser.parse_args(argv)
    if not args.authorize_live_test:
        print("REFUSED: Pass --authorize-live-test to permit a live Gemini session.", file=sys.stderr)
        return 2
    if os.environ.get("VANIOPS_ALLOW_LIVE_MODEL_CALLS", "").lower() != "true":
        print("REFUSED: VANIOPS_ALLOW_LIVE_MODEL_CALLS=true is required.", file=sys.stderr)
        return 2
    if os.environ.get("VANIOPS_VOICE_PROVIDER", "").lower() != "gemini_live":
        print("REFUSED: VANIOPS_VOICE_PROVIDER=gemini_live is required.", file=sys.stderr)
        return 2
    if os.environ.get("VANIOPS_OFFLINE_MODE", "true").lower() != "false":
        print("REFUSED: VANIOPS_OFFLINE_MODE=false is required.", file=sys.stderr)
        return 2

    events = asyncio.run(run_live_smoke())
    for ev in events:
        print(ev)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
