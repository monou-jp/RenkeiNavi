#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RenkeiNavi CGI 起動スクリプト（レンタルサーバ用）

レンタルサーバの CGI 環境で Bottle アプリケーションを実行します。
"""
import os
import sys

# 標準出力を UTF-8 に設定（CGI環境での文字化け・例外防止）
if sys.version_info >= (3, 7):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import bottle

# アプリケーションルートを sys.path に追加
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app import get_wsgi_app  # noqa: E402

application = get_wsgi_app()

if __name__ == "__main__":
    bottle.run(app=application, server="cgi")
