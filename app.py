#!/usr/bin/env python3
"""RenkeiNavi 起動スクリプト

    python app.py                 # http://127.0.0.1:8080 で起動
    python app.py --port 8000
    RENKEI_DATA=data/demo RENKEI_DEMO=1 python app.py   # ローカルデモ
"""
import argparse
import os
import sys
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler, make_server

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from renkei import create_app  # noqa: E402
from renkei.config import HOST, PORT, get_bool  # noqa: E402


class _ThreadingServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, fmt, *args):
        if get_bool("ACCESS_LOG", "RENKEI_ACCESS_LOG", False):
            super().log_message(fmt, *args)


application = None


def get_wsgi_app():
    """waitress / mod_wsgi / CGI などから使う WSGI アプリ"""
    global application
    if application is None:
        application = create_app()
    return application


def main():
    ap = argparse.ArgumentParser(description="RenkeiNavi サーバ")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--port", type=int, default=PORT)
    args = ap.parse_args()
    app = get_wsgi_app()
    try:
        import waitress  # 入っていれば waitress を使う（より堅牢）
        print(f"RenkeiNavi: http://{args.host}:{args.port}/ (waitress)")
        waitress.serve(app, host=args.host, port=args.port, threads=8)
    except ImportError:
        print(f"RenkeiNavi: http://{args.host}:{args.port}/ (標準ライブラリのスレッドサーバ)")
        httpd = make_server(args.host, args.port, app, server_class=_ThreadingServer, handler_class=_QuietHandler)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
