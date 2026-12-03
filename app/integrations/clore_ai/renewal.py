import json
import time

import httpx

from .client import CloreClient, CloreError
from .pricing import market_renewal_price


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
