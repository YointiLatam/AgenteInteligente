"""Latency stress test of ``POST /chat/stream`` on a running API.

Usage: ``EVAL_API_KEY=... poetry run python -m evals.latency --concurrency 10 --requests 100``.

Latency is the time until the ``done`` event. Only loopback targets are accepted unless
``--allow-remote`` is given. Exit codes: 0 pass, 1 failed, 2 not run.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import math
import os
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter
from urllib.parse import urlsplit

import httpx

DEFAULT_URL = "http://127.0.0.1:8000"
DEFAULT_PROMPT = "¿En qué horario atiende la oficina?"


@dataclass(frozen=True)
class Sample:
    seconds: float
    first_token_seconds: float | None
    error: str | None = None


def is_local(url: str) -> bool:
    host = urlsplit(url).hostname
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def percentile(values: list[float], percent: float) -> float:
    """Nearest-rank percentile of a non-empty list."""
    ordered = sorted(values)
    return ordered[max(1, math.ceil(percent / 100 * len(ordered))) - 1]


async def _one_request(client: httpx.AsyncClient, prompt: str) -> Sample:
    started = perf_counter()
    first_token: float | None = None
    error: str | None = "no_done_event"
    try:
        async with client.stream("POST", "/chat/stream", json={"prompt": prompt}) as response:
            if response.status_code != 200:
                error = f"http_{response.status_code}"
            else:
                async for line in response.aiter_lines():
                    if line == "event: token" and first_token is None:
                        first_token = perf_counter() - started
                    elif line == "event: error":
                        error = "error_event"
                        break
                    elif line == "event: done":
                        error = None
                        break
    except httpx.HTTPError as failure:
        error = type(failure).__name__
    return Sample(perf_counter() - started, first_token, error)


async def run_load(
    args: argparse.Namespace, api_key: str, transport: httpx.AsyncBaseTransport | None
) -> list[Sample]:
    slots = asyncio.Semaphore(args.concurrency)
    async with httpx.AsyncClient(
        base_url=args.base_url,
        headers={"X-API-Key": api_key},
        timeout=args.timeout,
        limits=httpx.Limits(max_connections=args.concurrency),
        trust_env=False,  # no proxy between the test and a local API
        transport=transport,
    ) as client:

        async def limited() -> Sample:
            async with slots:
                return await _one_request(client, args.prompt)

        return await asyncio.gather(*(limited() for _ in range(args.requests)))


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def main(
    argv: Sequence[str] | None = None, *, transport: httpx.AsyncBaseTransport | None = None
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_URL)
    parser.add_argument("--concurrency", type=_positive, default=5)
    parser.add_argument("--requests", type=_positive, default=50)
    parser.add_argument("--threshold", type=float, default=2.5, help="P95 limit in seconds")
    parser.add_argument("--max-error-rate", type=float, default=0.01)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--allow-remote", action="store_true")
    args = parser.parse_args(argv)

    if not args.allow_remote and not is_local(args.base_url):
        print("NOT RUN: the target is not localhost; pass --allow-remote only if authorized.")
        return 2
    api_key = os.environ.get("EVAL_API_KEY", "")
    if not api_key:
        print("NOT RUN: set EVAL_API_KEY to an API key accepted by the target.")
        return 2

    samples = asyncio.run(run_load(args, api_key, transport))
    succeeded = [sample for sample in samples if sample.error is None]
    error_rate = 1 - len(succeeded) / len(samples)
    print(f"requests: {len(samples)}, concurrency: {args.concurrency}")
    print(f"error rate: {error_rate:.1%}")
    for name, count in Counter(s.error for s in samples if s.error).items():
        print(f"  {name}: {count}")
    p95 = math.inf
    if succeeded:
        totals = [sample.seconds for sample in succeeded]
        p95 = percentile(totals, 95)
        print(f"total: P50 {percentile(totals, 50):.3f}s, P95 {p95:.3f}s")
        firsts = [s.first_token_seconds for s in succeeded if s.first_token_seconds is not None]
        if firsts:
            print(
                f"first token: P50 {percentile(firsts, 50):.3f}s, P95 {percentile(firsts, 95):.3f}s"
            )
    passed = p95 <= args.threshold and error_rate <= args.max_error_rate
    print(f"{'PASS' if passed else 'FAIL'} (P95 threshold {args.threshold}s)")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
