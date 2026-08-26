import json
import shlex
import subprocess
from typing import Any, Dict, List, Optional


class GMGNCliError(RuntimeError):
    pass


def _json_from_stdout(stdout: str) -> Any:
    """Parse `--raw` output defensively.

    GMGN documents --raw as single-line JSON. We still scan from the last
    non-empty line backwards so harmless CLI notices cannot make the radar
    silently treat a healthy query as empty data.
    """
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    for line in reversed(lines):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    raise GMGNCliError("GMGN CLI returned no parseable JSON")


def _unwrap_rank(payload: Any) -> List[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data", payload)
    if isinstance(data, dict):
        rank = data.get("rank")
        if isinstance(rank, list):
            return [row for row in rank if isinstance(row, dict)]
    return []


def _unwrap_list(payload: Any) -> List[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data", payload)
    if isinstance(data, dict):
        rows = data.get("list")
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    rows = payload.get("list")
    if isinstance(rows, list):
        return [row for row in rows if isinstance(row, dict)]
    return []


class GMGNCliClient:
    """Small wrapper around GMGN's official gmgn-cli.

    All methods in this M1 client are API-key-only/read-only queries. There
    is intentionally no swap, wallet, signing, private-key, or order method.
    """

    def __init__(self, command: str = "gmgn-cli", timeout_seconds: int = 30):
        self.command = shlex.split(command)
        self.timeout_seconds = timeout_seconds

    def _run(self, args: List[str], raw: bool = True) -> Any:
        cmd = [*self.command, *args]
        if raw:
            cmd.append("--raw")
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "unknown GMGN CLI error").strip()
            raise GMGNCliError(f"GMGN CLI failed ({proc.returncode}): {detail[:1000]}")
        return _json_from_stdout(proc.stdout) if raw else proc.stdout

    def config_check(self) -> bool:
        proc = subprocess.run(
            [*self.command, "config", "--check"],
            capture_output=True,
            text=True,
            timeout=self.timeout_seconds,
            check=False,
        )
        return proc.returncode == 0

    def trending(self, chain: str, interval: str, limit: int = 100) -> List[Dict[str, Any]]:
        # Explicit filters keep the query useful for early discovery while
        # excluding obvious contract failures. We intentionally do not force
        # `renounced` on Base here: early tokens can still be in creator-hold
        # stage, and the later deterministic risk gate records/rejects unsafe
        # concentration / honeypot / rug signals instead of hiding them.
        filters: List[str]
        if chain == "sol":
            filters = ["renounced", "frozen", "not_wash_trading"]
        else:
            filters = ["not_honeypot", "verified"]

        args = [
            "market", "trending",
            "--chain", chain,
            "--interval", interval,
            "--order-by", "volume",
            "--limit", str(limit),
        ]
        for tag in filters:
            args += ["--filter", tag]
        return _unwrap_rank(self._run(args))

    def token_info(self, chain: str, address: str) -> Dict[str, Any]:
        payload = self._run(["token", "info", "--chain", chain, "--address", address])
        if isinstance(payload, dict):
            data = payload.get("data", payload)
            return data if isinstance(data, dict) else {}
        return {}

    def token_security(self, chain: str, address: str) -> Dict[str, Any]:
        payload = self._run(["token", "security", "--chain", chain, "--address", address])
        if isinstance(payload, dict):
            data = payload.get("data", payload)
            return data if isinstance(data, dict) else {}
        return {}

    def smartmoney(self, chain: str, limit: int = 200) -> List[Dict[str, Any]]:
        # `--side buy` is documented as a client-side filter. It still keeps
        # the returned JSON smaller and makes our intent explicit.
        return _unwrap_list(
            self._run([
                "track", "smartmoney",
                "--chain", chain,
                "--side", "buy",
                "--limit", str(limit),
            ])
        )
