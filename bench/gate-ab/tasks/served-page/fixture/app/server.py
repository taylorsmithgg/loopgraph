import argparse
import re
from wsgiref.simple_server import WSGIRequestHandler, make_server

from .api import order_json
from .pages import order_page


def app(environ, start_response):
    path = environ.get("PATH_INFO", "")
    try:
        if m := re.fullmatch(r"/orders/(\d+)", path):
            body, kind = order_page(int(m.group(1))), "text/html"
        elif m := re.fullmatch(r"/api/orders/(\d+)", path):
            body, kind = order_json(int(m.group(1))), "application/json"
        else:
            raise KeyError(path)
    except KeyError:
        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"not found"]
    start_response("200 OK", [("Content-Type", kind)])
    return [body.encode()]


class Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    with make_server("127.0.0.1", args.port, app, handler_class=Quiet) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
