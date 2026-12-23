"""Smoke-test the built stack through its loopback-only Nginx port."""
import json
import os
import re
from http.client import HTTPConnection


def request(path, status=200, content_type=None, *, https=True):
    conn = HTTPConnection("127.0.0.1", int(os.environ["HTTP_PORT"]), timeout=10)
    try:
        headers = {"Host": os.environ["PUBLIC_HOST"]}
        if https:
            headers["X-Forwarded-Proto"] = "https"
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        body = response.read()
        actual = response.headers.get_content_type()
        print(f"{path}: {response.status} {actual}")
        if response.status != status or (content_type and actual != content_type):
            raise RuntimeError(f"{path}: expected {status} {content_type or ''}")
        if status == 200 and not body:
            raise RuntimeError(f"{path}: empty response")
        return body, response.headers
    finally:
        conn.close()


def main():
    health, _ = request("/health/", 200, "application/json")
    if json.loads(health).get("status") != "ok":
        raise RuntimeError("PostgreSQL or Redis is unavailable")
    html, _ = request("/dashboard", 200, "text/html")
    script = re.search(r'src="(/assets/[^"]+\.js)"', html.decode())
    if not script:
        raise RuntimeError("Built dashboard entry point missing")
    _, headers = request(script[1])
    if headers.get_content_type() not in ("text/javascript", "application/javascript"):
        raise RuntimeError("JavaScript asset returned an unexpected content type")
    request("/static/admin/css/base.css", 200, "text/css")
    request("/api/inverters/", 401, "application/json")
    _, redirect = request("/api/inverters/", 301, https=False)
    if redirect.get("Location") != f"https://{os.environ['PUBLIC_HOST']}/api/inverters/":
        raise RuntimeError("Unexpected HTTPS redirect")


if __name__ == "__main__":
    main()
