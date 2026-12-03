import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

import httpx

from .client import CloreClient, CloreError
from .pricing import market_renewal_price


MODEL = "qwen3:14b"
BOOTSTRAP = r"""
set -eu
export OLLAMA_HOST=127.0.0.1:11434
nvidia-smi -L
if ! command -v ollama >/dev/null; then
    apt-get update
    apt-get install -y curl zstd
    archive=$(mktemp)
    trap 'rm -f "$archive"' EXIT
    curl -4 -fL --connect-timeout 15 --max-time 600 --retry 4 \
        -o "$archive" https://ollama.com/download/ollama-linux-amd64.tar.zst
    zstd -t "$archive"
    tar --zstd -xf "$archive" -C /usr/local
fi
if ! curl -fsS "http://$OLLAMA_HOST/api/version" >/dev/null 2>&1; then
    ollama serve >/tmp/ollama.log 2>&1 &
    for attempt in $(seq 1 30); do
        if curl -fsS "http://$OLLAMA_HOST/api/version" >/dev/null 2>&1; then break; fi
        sleep 1
    done
    curl -fsS "http://$OLLAMA_HOST/api/version" >/dev/null || {
        tail -n 30 /tmp/ollama.log >&2
        exit 1
    }
fi
ollama pull "$1"
# Keep the SSH tunnel open while the local application is running.
exec sleep infinity
"""


def ensure_order(client: CloreClient, payload: dict, *, market_renew: bool = False) -> tuple[dict, bool]:
    server_id = payload["renting_server"]
    existing = [order for order in client.list_orders()["orders"] if order["si"] == server_id]
    if len(existing) > 1:
        raise CloreError("Multiple rentals for this server. Select an order ID explicitly.")
    if existing:
        return existing[0], True

    if market_renew:
        time.sleep(2)
        servers = client.list_servers()
        pricing = market_renewal_price(servers, server_id, payload["currency"])
        target = next(server for server in servers if server["id"] == server_id)
        if target.get("rented") is not False or target.get("auto_renew_allowed") is not True:
            raise CloreError(f"Server {server_id} is unavailable or does not allow auto-renewal")
        cap = pricing["auto_renew_max_price"]
        if payload["required_price"] > cap:
            raise CloreError(f"Initial daily price exceeds market renewal cap {cap}")
        payload = {key: value for key, value in payload.items() if key != "rental_hours"}
        payload.update(auto_renew=True, auto_renew_max_price=cap)

    time.sleep(2)
    client.create_order(payload)
    print("Rental accepted. Looking up order ID.", file=sys.stderr, flush=True)
    time.sleep(2)
    order = wait_for_order(client, server_id)
    return order, False


def wait_for_order(client: CloreClient, server_id: int, timeout: int = 180) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        orders = [order for order in client.list_orders()["orders"] if order["si"] == server_id]
        if len(orders) > 1:
            raise CloreError("Multiple matching rentals. Use prepare with the exact order ID.")
        if orders:
            return orders[0]
        time.sleep(3)
    raise CloreError("Order not found. Check orders before submitting another rental.")


def wait_for_ssh(client: CloreClient, order_id: int) -> tuple[str, int]:
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        orders = client.list_orders()["orders"]
        order = next((item for item in orders if item["id"] == order_id), None)
        if order is None:
            raise CloreError(f"Order {order_id} is no longer active")
        for mapping in order.get("tcp_ports") or []:
            match = re.fullmatch(r"22:(\d+)", mapping)
            for host in order.get("pub_cluster") or []:
                if not match or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
                    continue
                port = int(match[1])
                try:
                    with socket.create_connection((host, port), timeout=5) as connection:
                        if connection.makefile("rb").readline(256).startswith(b"SSH-"):
                            return host, port
                except OSError:
                    continue
        time.sleep(5)
    raise CloreError(f"SSH did not become ready for order {order_id}")


def run_grouping(
    host: str, port: int, order_id: int, identity: Path, local_port: int, app_port: int
) -> None:
    known_hosts = Path.home() / ".ssh" / f"known_hosts_clore_{order_id}"
    args = [
        "ssh", "-T", "-i", str(identity),
        "-o", "IdentitiesOnly=yes", "-o", "ExitOnForwardFailure=yes",
        "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3", "-o", f"UserKnownHostsFile={known_hosts.as_posix()}",
        "-p", str(port), "-L", f"127.0.0.1:{local_port}:127.0.0.1:11434",
        f"root@{host}", "bash", "-s", "--", MODEL,
    ]
    base_url = f"http://127.0.0.1:{local_port}"
    print(f"Order {order_id}: preparing {MODEL} via {host}:{port}", flush=True)
    with subprocess.Popen(args, stdin=subprocess.PIPE) as ssh:
        try:
            ssh.stdin.write(BOOTSTRAP.encode("ascii"))
            ssh.stdin.close()
            with httpx.Client(base_url=base_url, timeout=5, trust_env=False) as http:
                deadline = time.monotonic() + 1200
                while time.monotonic() < deadline:
                    if ssh.poll() is not None:
                        raise CloreError(f"SSH setup exited with code {ssh.returncode}")
                    try:
                        response = http.get("/api/tags")
                        response.raise_for_status()
                        if any(model["name"] == MODEL for model in response.json()["models"]):
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(3)
                else:
                    raise CloreError(f"Timed out waiting for {MODEL}")
                smoke = http.post("/api/generate", json={
                    "model": MODEL, "prompt": "Reply with OK.", "stream": False,
                    "think": False, "options": {"num_predict": 16},
                }, timeout=120)
                smoke.raise_for_status()
                if not smoke.json().get("response", "").strip():
                    raise CloreError("Ollama returned an empty smoke-test response")
                running = http.get("/api/ps")
                running.raise_for_status()
                model = next((item for item in running.json()["models"] if item["name"] == MODEL), {})
                vram = model.get("size_vram", 0)
                if not vram:
                    raise CloreError("Model responded but Ollama did not report GPU memory use")
                print(f"{MODEL} responded; GPU memory: {vram / 1024**3:.2f} GiB", flush=True)
            env = {**os.environ, "LLM_API_URL": base_url + "/api/generate", "LLM_MODEL": MODEL}
            env.pop("CLORE_API_KEY", None)
            subprocess.run(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(app_port)],
                env=env, check=True,
            )
        finally:
            if ssh.poll() is None:
                ssh.terminate()
