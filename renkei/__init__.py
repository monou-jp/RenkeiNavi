"""RenkeiNavi — 地域医療連携 紹介・逆紹介・返書管理システム（門王 OSS）"""


def create_app(db_path=None):
    import os
    import threading
    import time
    from .models import init_db, db
    from .seed import seed_defaults
    from .core import app, DATA_DIR, demo_mode, get_setting
    from .config import get_float
    init_db(db_path)
    seed_defaults()
    if demo_mode():
        from .models import User
        if not User.select().exists():
            from .demo import load_demo
            load_demo()
        elif get_setting("demo_database") != "1":
            raise RuntimeError("デモには専用の空のDBを指定してください")
    elif get_setting("demo_database") == "1":
        raise RuntimeError("デモDBは通常運用に使えません。別のDBを指定してください")
    # ルート登録（import で app にぶら下がる）
    from . import routes_main, routes_referral, routes_reverse, routes_facility, routes_stats, routes_support, routes_csv, routes_admin  # noqa

    if not getattr(app, "_rn_hooks", False):
        app._rn_hooks = True
        lock = threading.Lock()
        stamp = os.path.join(DATA_DIR, "demo_reset.stamp")

        @app.hook("before_request")
        def _demo_reset():
            """デモモード：DEMO_RESET_HOURS ごとにダミーデータへ戻す"""
            hours = get_float("DEMO_RESET_HOURS", "RENKEI_DEMO_RESET_HOURS", 0.0)
            if not demo_mode() or hours <= 0:
                return
            last = os.path.getmtime(stamp) if os.path.exists(stamp) else 0
            if time.time() - last < hours * 3600:
                return
            with lock:
                last = os.path.getmtime(stamp) if os.path.exists(stamp) else 0
                if time.time() - last < hours * 3600:
                    return
                from .demo import load_demo
                load_demo()
                with open(stamp, "w") as f:
                    f.write(time.strftime("%Y-%m-%d %H:%M:%S"))

        @app.hook("after_request")
        def _close_db():
            if not db.is_closed():
                db.close()
    return app
