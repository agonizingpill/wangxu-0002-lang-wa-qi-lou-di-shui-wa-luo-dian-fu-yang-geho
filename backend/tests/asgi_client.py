"""Tiny dependency-free ASGI caller so HTTP tests need no httpx/TestClient."""
import json


class ASGICall:
    def __init__(self, response):
        self.status_code = response["status"]
        self.headers = {k.decode().lower(): v.decode() for k, v in response["headers"]}
        self._body = response["body"]
        self.text = self._body.decode()

    def json(self):
        return json.loads(self._body)


class ASGIClient:
    def __init__(self, app):
        self.app = app

    def request(self, method, path, headers=None, json_body=None):
        body = b"" if json_body is None else json.dumps(json_body).encode()
        hdrs = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
        if json_body is not None:
            hdrs.append((b"content-type", b"application/json"))
        scope = {
            "type": "http", "http_version": "1.1", "method": method, "path": path,
            "raw_path": path.encode(), "query_string": b"", "headers": hdrs,
            "client": ("testclient", 50000), "server": ("test", 80), "scheme": "http",
            "state": {},
        }
        captured = {}

        async def receive():
            if not captured.get("sent"):
                captured["sent"] = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                captured["status"] = message["status"]
                captured["headers"] = message["headers"]
            elif message["type"] == "http.response.body":
                captured.setdefault("body", b"")
                captured["body"] += message.get("body", b"")

        import asyncio
        asyncio.run(self.app(scope, receive, send))
        return ASGICall(captured)

    def get(self, path, headers=None):
        return self.request("GET", path, headers)

    def post(self, path, headers=None, json=None):
        return self.request("POST", path, headers, json)
