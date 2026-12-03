from decimal import Decimal
from statistics import median

from .client import CloreError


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
