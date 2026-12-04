from clore_ai import CloreAI
from clore_ai.exceptions import CloreAPIError
from decimal import Decimal
from statistics import median
from pathlib import Path
import sys
import time
import json
import httpx
import re
import socket
import subprocess


class CloreError(RuntimeError):
    pass


class CloreClient:
    def __init__(self, sdk: CloreAI):
        self.sdk = sdk


    def _call(self, operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except CloreAPIError as exc:
            details = exc.response or {}
            raise CloreError(details.get("error") or str(exc)) from exc


    def list_servers(self) -> list[dict]:
        servers = self._call(self.sdk.marketplace, available_only=False)
        return [server.model_dump(by_alias=True, exclude_none=True) for server in servers]


    def list_orders(self) -> dict:
        orders = self._call(self.sdk.my_orders)
        return {"code": 0, "orders": [
            order.model_dump(by_alias=True, exclude_none=True) for order in orders
        ]}


    def create_order(self, payload: dict) -> dict:
        # SDK 0.1.1 does not expose rental duration or renewal fields.
        return self._call(
            self.sdk._request, "POST", "create_order", data=payload, is_create_order=True
        )


    def cancel_order(self, order_id: int) -> dict:
        return self._call(self.sdk.cancel_order, order_id)

    def set_order_auto_renew(self, order_id: int, *, price_cap: float | None, enable: bool = False) -> dict:
        payload = {"order_id": order_id}
        if enable:
            if price_cap is None:
                raise ValueError("A price cap is required to enable auto-renewal")
            payload.update(rental_hours=None, auto_renew=True, auto_renew_max_price=price_cap)
        elif price_cap is None:
            payload["auto_renew"] = False
        else:
            payload["auto_renew_max_price"] = price_cap
        return self._call(self.sdk._request, "POST", "set_order_auto_renew", data=payload)


def market_renewal_price(servers: list[dict], server_id: int, currency: str) -> dict:
    target = next((server for server in servers if server["id"] == server_id), None)
    if not target or not target.get("gpu_array"):
        raise CloreError(f"Server {server_id} or its GPU configuration is missing from marketplace")
    gpu_config = sorted(target["gpu_array"])
    rates = []
    for server in servers:
        country = (server.get("specs", {}).get("net") or {}).get("cc")
        if (
            server.get("rented") is not False
            or country != "RU"
            or sorted(server.get("gpu_array") or []) != gpu_config
        ):
            continue
        rate = (server.get("price", {}).get("on_demand") or {}).get(currency)
        if isinstance(rate, (int, float)) and 0 < rate < float("inf"):
            rates.append(Decimal(str(rate)))
    if not rates:
        raise CloreError(f"No comparable free servers in RU priced in {currency}")
    daily_median = median(rates)
    return {
        "currency": currency,
        "comparable_servers": len(rates),
        "median_daily_price": float(daily_median),
        "auto_renew": True,
        "auto_renew_max_price": float(daily_median * Decimal("1.1")),
    }


def choose_server(servers: list[dict], currency: str, excluded: set[int]) -> tuple[int, float] | None:
    candidates = []
    for server in servers:
        if (
            server["id"] in excluded
            or server.get("rented") is not False
            or server.get("auto_renew_allowed") is not True
            or (server.get("specs", {}).get("net") or {}).get("cc") != "RU"
            or server.get("gpu_array") != ["RTX A4000"]
        ):
            continue
        price = (server.get("price", {}).get("on_demand") or {}).get(currency)
        if isinstance(price, (int, float)) and 0 < price < float("inf"):
            candidates.append((price, server["id"]))
    for price, server_id in sorted(candidates):
        if price <= market_renewal_price(servers, server_id, currency)["auto_renew_max_price"]:
            return server_id, price
    return None


def build_order(
    server_id: int,
    daily_price: float,
    public_key_path: Path,
    *,
    currency: str = "USD-Blockchain",
    ssh_first: bool = False,
    auto_renew_max_price: float | None = None,
) -> dict:
    public_key = public_key_path.read_text(encoding="utf-8").strip()
    if not public_key.startswith("ssh-ed25519 "):
        raise ValueError(f"Expected an Ed25519 public key: {public_key_path}")

    order = {
        "renting_server": server_id,
        "type": "on-demand",
        "currency": currency,
        "image": "cloreai/jupyter:ubuntu24.04-v2" if ssh_first else "ollama/ollama:latest",
        "required_price": daily_price,
        "rental_hours": 1,
        "auto_renew": False,
        "ports": {"22": "tcp"},
        "ssh_key": public_key,
    }
    if auto_renew_max_price is not None:
        order["auto_renew"] = True
        order["auto_renew_max_price"] = auto_renew_max_price
        del order["rental_hours"]
    if not ssh_first:
        order["autossh_entrypoint"] = True
        order["command"] = "#!/bin/sh\nexec ollama serve"
        order["env"] = {
            "NVIDIA_VISIBLE_DEVICES": "all",
            "OLLAMA_HOST": "127.0.0.1:11434",
            "OLLAMA_KEEP_ALIVE": "-1",
        }
    return order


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


REFRESH_BEFORE_SECONDS = 300
LOCK_WINDOW_SECONDS = 60


def enable_market_renewal(client: CloreClient, order_id: int) -> dict:
    order = next(
        (item for item in client.list_orders()["orders"] if item["id"] == order_id), None
    )
    if order is None or not order.get("term_end"):
        raise CloreError(f"Order {order_id} has no active on-demand term")
    if order["term_end"] - time.time() <= LOCK_WINDOW_SECONDS + 4:
        raise CloreError(f"Order {order_id}: renewal window already locked or too close")
    time.sleep(2)
    pricing = market_renewal_price(client.list_servers(), order["si"], order["currency"])
    time.sleep(2)
    if order["term_end"] - time.time() <= LOCK_WINDOW_SECONDS:
        raise CloreError(f"Order {order_id}: renewal window already locked or too close")
    client.set_order_auto_renew(order_id, price_cap=pricing["auto_renew_max_price"], enable=True)
    return {"order_id": order_id, "rental_hours": None, **pricing}


def refresh_renewal_cap(client: CloreClient, order: dict) -> dict:
    order_id = order["id"]
    try:
        pricing = market_renewal_price(client.list_servers(), order["si"], order["currency"])
    except (CloreError, httpx.HTTPError):
        time.sleep(2)
        client.set_order_auto_renew(order_id, price_cap=None)
        raise CloreError(f"Order {order_id}: no fresh market price. Auto-renewal disabled.")

    time.sleep(2)
    if order["term_end"] - time.time() <= LOCK_WINDOW_SECONDS:
        raise CloreError(f"Order {order_id}: too late to safely update this renewal")
    client.set_order_auto_renew(order_id, price_cap=pricing["auto_renew_max_price"])
    return {"order_id": order_id, "term_end": order["term_end"], **pricing}


def watch_renewal(client: CloreClient, order_id: int) -> None:
    updated_term = None
    print(f"Watching renewal price for order {order_id}", flush=True)
    while True:
        order = next(
            (item for item in client.list_orders()["orders"] if item["id"] == order_id), None
        )
        if order is None or order.get("auto_renew") is not True:
            raise CloreError(f"Order {order_id} is inactive or auto-renewal is disabled")
        term_end = order.get("term_end")
        if not term_end:
            raise CloreError(f"Order {order_id} has no renewal timestamp")
        remaining = term_end - time.time()
        if term_end != updated_term and remaining <= REFRESH_BEFORE_SECONDS:
            if remaining <= LOCK_WINDOW_SECONDS + 4:
                raise CloreError(f"Order {order_id}: renewal window already locked or too close")
            time.sleep(2)
            print(json.dumps(refresh_renewal_cap(client, order)), flush=True)
            updated_term = term_end
        wait = remaining if term_end == updated_term else remaining - REFRESH_BEFORE_SECONDS
        time.sleep(max(2, min(30, wait)))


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


def wait_for_model(http: httpx.Client, ssh: subprocess.Popen) -> None:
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


def verify_gpu_response(http: httpx.Client) -> None:
    smoke = http.post("/api/generate", json={
        "model": MODEL, "prompt": "Reply with OK.", "stream": False,
        "think": False, "keep_alive": -1, "options": {"num_predict": 16},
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


def serve_model(
    host: str, port: int, order_id: int, identity: Path, local_port: int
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
                wait_for_model(http, ssh)
                verify_gpu_response(http)
            print(f"LLM_BASE_URL={base_url}/v1\nLLM_MODEL={MODEL}", flush=True)
            exit_code = ssh.wait()
            if exit_code:
                raise CloreError(f"SSH tunnel exited with code {exit_code}")
        finally:
            if ssh.poll() is None:
                ssh.terminate()


def healthy(http: httpx.Client, local_port: int) -> bool:
    try:
        model = http.get(f"http://127.0.0.1:{local_port}/api/tags")
        return model.is_success and any(
            item.get("name") == MODEL for item in model.json()["models"]
        )
    except (httpx.HTTPError, ValueError, KeyError):
        return False


def monitor(client: CloreClient, order: dict, args) -> bool:
    """Return whether the order is still active and needs cancellation."""
    order_id = order["id"]
    command = [
        sys.executable, "-m", "clore_cli", "prepare", str(order_id),
        "--identity", str(args.identity),
        "--local-port", str(args.local_port),
    ]
    with subprocess.Popen(command) as worker, httpx.Client(timeout=5, trust_env=False) as http:
        try:
            startup_deadline = time.monotonic() + 1500
            ready = False
            failures = 0
            updated_term = None
            while True:
                time.sleep(10)
                current = next(
                    (item for item in client.list_orders()["orders"] if item["id"] == order_id),
                    None,
                )
                if current is None:
                    return False
                if current.get("auto_renew") is not True or worker.poll() is not None:
                    return True
                term_end = current["term_end"]
                if term_end != updated_term and term_end - time.time() <= REFRESH_BEFORE_SECONDS:
                    time.sleep(2)
                    refresh_renewal_cap(client, current)
                    updated_term = term_end
                if current.get("online") is not False and healthy(http, args.local_port):
                    ready = True
                    failures = 0
                elif ready or current.get("online") is False:
                    failures += 1
                    if failures >= 3:
                        return True
                elif time.monotonic() >= startup_deadline:
                    return True
        finally:
            if worker.poll() is None:
                worker.terminate()


def maintain(client: CloreClient, args) -> None:
    excluded = set()
    existing = [
        order for order in client.list_orders()["orders"] if order["si"] == args.server_id
    ]
    if len(existing) > 1:
        raise CloreError("Multiple orders for the preferred server")
    order = existing[0] if existing else None
    while True:
        if order is None:
            time.sleep(2)
            choice = choose_server(client.list_servers(), args.currency, excluded)
            if choice is None:
                print("No eligible replacement. Retrying in 60 seconds.", flush=True)
                time.sleep(60)
                excluded.clear()
                continue
            server_id, price = choice
            payload = build_order(server_id, price, args.public_key, currency=args.currency)
            time.sleep(2)
            order, _ = ensure_order(client, payload, market_renew=True)
        if order.get("auto_renew") is not True or order.get("rental_hours") is not None:
            time.sleep(2)
            enable_market_renewal(client, order["id"])
        print(f"Managing order {order['id']} on server {order['si']}", flush=True)
        still_active = monitor(client, order, args)
        if still_active:
            time.sleep(2)
            client.cancel_order(order["id"])
            time.sleep(2)
            if any(item["id"] == order["id"] for item in client.list_orders()["orders"]):
                raise CloreError("Old order still active. Replacement was not booked.")
        excluded.add(order["si"])
        order = None
