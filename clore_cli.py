import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import httpx
from clore_ai import CloreAI
from app.integrations.clore_ai import (
    CloreClient,
    CloreError,
    build_order,
    enable_market_renewal,
    ensure_order,
    maintain,
    market_renewal_price,
    serve_model,
    wait_for_ssh,
    watch_renewal,
)


def available_rtx(servers: list[dict]) -> list[dict]:
    candidates = []
    for server in servers:
        gpus = server.get("gpu_array") or []
        if server.get("rented") is not False or not any("RTX" in str(gpu).upper() for gpu in gpus):
            continue
        specs = server.get("specs") or {}
        candidates.append({
            "id": server["id"],
            "gpus": gpus,
            "country": (specs.get("net") or {}).get("cc"),
            "vram": specs.get("gpuram"),
            "on_demand": (server.get("price") or {}).get("on_demand"),
        })
    return candidates


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage a test Clore rental.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("servers", help="List all available RTX servers")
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
    prepare = commands.add_parser("prepare", help="Prepare the model and keep its SSH tunnel open")
    prepare.add_argument("order_id", type=int)
    manager = commands.add_parser("maintain", help="Keep one RU RTX A4000 rental running (paid)")
    manager.add_argument("--server-id", type=int, default=122500)
    manager.add_argument("--currency", default="CLORE-Blockchain")
    manager.add_argument("--public-key", type=Path, default=Path.home() / ".ssh" / "clore_test.pub")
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
    for command in (prepare, commands.choices["deploy"], manager):
        command.add_argument("--identity", type=Path, default=Path.home() / ".ssh" / "clore_test")
        command.add_argument("--local-port", type=int, default=11435)
    return parser


def order_payload(args, parser) -> dict:
    if args.server_id < 1 or not 0 < args.daily_price < float("inf"):
        parser.error("server_id and daily_price must be positive")
    if args.auto_renew_max_price is not None and not (
        args.daily_price <= args.auto_renew_max_price < float("inf")
    ):
        parser.error("The renewal cap must be finite and at least the initial daily price")
    payload = build_order(
        args.server_id, args.daily_price, args.public_key,
        currency=args.currency, ssh_first=args.ssh_first,
        auto_renew_max_price=args.auto_renew_max_price,
    )
    return payload


def check_local_ports(args, parser) -> None:
    if not args.identity.is_file() or not 1 <= args.local_port <= 65535:
        parser.error("Provide an existing SSH identity and a valid tunnel port")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", args.local_port))


def execute(client: CloreClient, args, payload: dict | None) -> dict | list | None:
    if args.command == "maintain":
        maintain(client, args)
        return
    elif args.command == "market-price":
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
        serve_model(host, port, order_id, args.identity, args.local_port)
        return
    else:
        order, reused = ensure_order(client, payload, market_renew=args.market_renew)
        result = {"code": 0, "order_id": order["id"], "reused": reused}
    return result


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        payload = None
        if args.command in ("preview", "rent", "deploy"):
            payload = order_payload(args, parser)
            if args.command == "preview":
                print(json.dumps(payload, indent=2))
                return
        if args.command in ("deploy", "prepare", "maintain"):
            check_local_ports(args, parser)

        api_key = os.getenv("CLORE_API_KEY")
        if not api_key:
            parser.error("Set CLORE_API_KEY in the current terminal")
        with CloreAI(api_key=api_key, timeout=20, max_retries=0) as sdk:
            client = CloreClient(sdk)
            result = execute(client, args, payload)
        if result is not None:
            print(json.dumps(result, indent=2))
    except KeyboardInterrupt:
        parser.exit(130, "Stopped locally. The rental is unchanged.\n")
    except (CloreError, httpx.HTTPError, OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Clore: {exc}\n")


if __name__ == "__main__":
    main()
