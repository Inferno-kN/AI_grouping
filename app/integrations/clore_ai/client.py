import httpx


class CloreError(RuntimeError):
    pass


class CloreClient:
    def __init__(self, http: httpx.Client, api_key: str):
        self.http = http
        self.api_key = api_key


    def _request(self, method: str, endpoint: str, payload: dict | None = None) -> dict:
        response = self.http.request(
            method, endpoint, headers={"auth": self.api_key}, json=payload
        )
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise CloreError(f"{endpoint}: invalid response")
        if data.get("code") != 0:
            raise CloreError(f"{endpoint}: {data.get('error') or data.get('code')}")
        return data


    def list_servers(self) -> list[dict]:
        return self._request("GET", "marketplace")["servers"]


    def list_orders(self) -> dict:
        return self._request("GET", "my_orders")


    def create_order(self, payload: dict) -> dict:
        return self._request("POST", "create_order", payload)


    def cancel_order(self, order_id: int) -> dict:
        return self._request("POST", "cancel_order", {"id": order_id})

    def set_order_auto_renew(
        self, order_id: int, *, price_cap: float | None, enable: bool = False
    ) -> dict:
        payload = {"order_id": order_id}
        if enable:
            if price_cap is None:
                raise ValueError("A price cap is required to enable auto-renewal")
            payload.update(rental_hours=None, auto_renew=True, auto_renew_max_price=price_cap)
        elif price_cap is None:
            payload["auto_renew"] = False
        else:
            payload["auto_renew_max_price"] = price_cap
        return self._request("POST", "set_order_auto_renew", payload)
