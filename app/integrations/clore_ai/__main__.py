import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import time

import httpx

from .client import CloreClient, CloreError
from .deploy import ensure_order, run_grouping, wait_for_ssh
from .pricing import market_renewal_price
from .renewal import enable_market_renewal, watch_renewal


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
        "image": "cloreai/jupyter:ubuntu24.04-v2" if ssh_first else "ollama/ollama",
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
    return order


def available_rtx(servers: list[dict]) -> list[dict]:
    candidates = []
    for server in servers:
        gpus = server.get("gpu_array") or []
        if server.get("rented") is not False or not any("RTX" in gpu.upper() for gpu in gpus):
            continue
        candidates.append({
            "id": server["id"],
            "gpus": gpus,
            "vram": (server.get("specs") or {}).get("gpuram"),
            "on_demand": (server.get("price") or {}).get("on_demand"),
        })
        if len(candidates) == 5:
            break
    return candidates


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage a test Clore rental.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("servers")
    commands.add_parser("orders")
    market = commands.add_parser("market-price", help="Calculate the renewal cap from the RU marketplace")
    market.add_argument("server_id", type=int)
    market.add_argument("--currency", default="CLORE-Blockchain")
    watch = commands.add_parser("watch-renewal", help="Refresh the market cap before each renewal")
    watch.add_argument("order_id", type=int)
    enable = commands.add_parser("enable-renewal", help="Enable ongoing renewal with a fresh market cap")
    enable.add_argument("order_id", type=int)
    cancel = commands.add_parser("cancel")
    cancel.add_argument("order_id", type=int)
    prepare = commands.add_parser("prepare", help="Prepare an existing rental and run grouping")
    prepare.add_argument("order_id", type=int)
    for name in ("preview", "rent", "deploy"):
        order = commands.add_parser(name)
        order.add_argument("server_id", type=int)
        order.add_argument("daily_price", type=float)
        renewal = order.add_mutually_exclusive_group()
        renewal.add_argument(
            "--auto-renew-max-price", type=float,
            help="Enable auto-renewal with this daily price cap in the selected currency",
        )
        if name != "preview":
            renewal.add_argument("--market-renew", action="store_true")
        order.add_argument("--ssh-first", action="store_true", help="Use the Clore image with built-in SSH")
        order.add_argument(
            "--currency",
            choices=("USD-Blockchain", "CLORE-Blockchain", "bitcoin"),
            default="USD-Blockchain",
        )
        order.add_argument("--public-key", type=Path, default=Path.home() / ".ssh" / "clore_test.pub")
    for command in (prepare, commands.choices["deploy"]):
        command.add_argument("--identity", type=Path, default=Path.home() / ".ssh" / "clore_test")
        command.add_argument("--local-port", type=int, default=11435)
        command.add_argument("--app-port", type=int, default=8001)
    args = parser.parse_args()
    try:
        if args.command in ("preview", "rent", "deploy"):
            if args.server_id < 1 or not 0 < args.daily_price < float("inf"):
                parser.error("server_id and daily_price must be positive")
            if args.auto_renew_max_price is not None and not (
                args.daily_price <= args.auto_renew_max_price < float("inf")
            ):
                parser.error("The renewal cap must be finite and at least the initial daily price")
            payload = build_order(
                args.server_id, args.daily_price, args.public_key,
                currency=args.currency, ssh_first=args.ssh_first or args.command == "deploy",
                auto_renew_max_price=args.auto_renew_max_price,
            )
            if args.command == "preview":
                print(json.dumps(payload, indent=2))
                return
        if args.command in ("deploy", "prepare"):
            ports = {args.local_port, args.app_port}
            if not args.identity.is_file() or any(not 1 <= port <= 65535 for port in ports):
                parser.error("Provide an existing SSH identity and valid local ports")
            if len(ports) != 2:
                parser.error("The tunnel and FastAPI ports must differ")
            for port in ports:
                with socket.socket() as listener:
                    listener.bind(("127.0.0.1", port))

        api_key = os.getenv("CLORE_API_KEY")
        if not api_key:
            parser.error("Set CLORE_API_KEY in the current terminal")
        with httpx.Client(base_url="https://api.clore.ai/v1/", timeout=20) as http:
            client = CloreClient(http, api_key)
            if args.command == "market-price":
                result = market_renewal_price(client.list_servers(), args.server_id, args.currency)
            elif args.command == "enable-renewal":
                result = enable_market_renewal(client, args.order_id)
            elif args.command == "watch-renewal":
                watch_renewal(client, args.order_id)
                return
            elif args.command == "servers":
                result = available_rtx(client.list_servers())
            elif args.command == "orders":
                result = client.list_orders()
            elif args.command == "cancel":
                result = client.cancel_order(args.order_id)
            elif args.command in ("deploy", "prepare"):
                if args.command == "deploy":
                    order, reused = ensure_order(client, payload, market_renew=args.market_renew)
                    order_id = order["id"]
                    if reused:
                        print(f"Using existing order {order_id}.", flush=True)
                    time.sleep(2)
                else:
                    order_id = args.order_id
                print(f"Order {order_id}; cancel it separately when finished.", flush=True)
                host, port = wait_for_ssh(client, order_id)
                run_grouping(host, port, order_id, args.identity, args.local_port, args.app_port)
                return
            else:
                order, reused = ensure_order(client, payload, market_renew=args.market_renew)
                result = {"code": 0, "order_id": order["id"], "reused": reused}
        print(json.dumps(result, indent=2))
    except KeyboardInterrupt:
        parser.exit(130, "Stopped locally. The rental is unchanged.\n")
    except (CloreError, httpx.HTTPError, OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Clore: {exc}\n")


if __name__ == "__main__":
    main()
