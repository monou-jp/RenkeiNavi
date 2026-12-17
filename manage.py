#!/usr/bin/env python3
"""RenkeiNavi 管理コマンド

  python manage.py init                       DB作成と初期マスタ投入（初回はブラウザの初期設定画面でもOK）
  python manage.py create-admin USER NAME     管理者を作成（パスワードは対話入力）
  python manage.py demo                       デモ用ダミーデータで初期化（既存データは消えます）
  python manage.py backup [--keep 30]         バックアップを作成し、古いものを削除（cron・タスクスケジューラ用）
  python manage.py restore FILE               バックアップから復元
  python manage.py reset-password USER        パスワード再設定（対話入力）
"""
import argparse
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(description="RenkeiNavi 管理コマンド")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("init")
    p = sub.add_parser("create-admin")
    p.add_argument("username")
    p.add_argument("display_name")
    p = sub.add_parser("demo")
    p.add_argument("--yes", action="store_true", help="確認なしで実行")
    p = sub.add_parser("backup")
    p.add_argument("--keep", type=int, default=30)
    p = sub.add_parser("restore")
    p.add_argument("file")
    p = sub.add_parser("reset-password")
    p.add_argument("username")
    args = ap.parse_args()

    from renkei.models import init_db, User, Session, db
    from renkei.seed import seed_defaults
    init_db()
    seed_defaults()

    if args.cmd == "init":
        print("初期化しました。python app.py で起動し、ブラウザで初期設定を行ってください。")
    elif args.cmd == "create-admin":
        from renkei.core import hash_password, password_problem
        pw = getpass.getpass("パスワード: ")
        prob = password_problem(pw)
        if prob:
            sys.exit(prob)
        User.create(username=args.username, display_name=args.display_name, role="admin", password_hash=hash_password(pw))
        print("管理者を作成しました")
    elif args.cmd == "demo":
        from renkei.config import DEMO
        if not DEMO:
            sys.exit("専用の保存先を指定し RENKEI_DEMO=1 を設定してください")
        if not args.yes and input("既存データをすべて消してデモデータを投入します。よろしいですか？ [y/N] ").lower() != "y":
            return
        from renkei.demo import load_demo, DEMO_PASSWORD
        load_demo()
        print(f"デモデータを投入しました。ユーザー admin / renkei / doctor / iji / kanri、パスワード {DEMO_PASSWORD}")
    elif args.cmd == "backup":
        from renkei.backup import make_backup, prune_backups
        if args.keep < 1:
            sys.exit("--keep は1以上です")
        path = make_backup("auto")
        removed = prune_backups(args.keep)
        print(f"バックアップ: {path}（古いもの {removed} 件を削除）")
    elif args.cmd == "restore":
        from renkei.backup import restore_from
        before = restore_from(args.file)
        print(f"復元しました（復元前の状態: {before}）")
    elif args.cmd == "reset-password":
        from renkei.core import hash_password, password_problem
        u = User.get_or_none(User.username == args.username)
        if not u:
            sys.exit("ユーザーが見つかりません")
        pw = getpass.getpass("新しいパスワード: ")
        prob = password_problem(pw)
        if prob:
            sys.exit(prob)
        u.password_hash, u.must_change_pw, u.failed_count, u.locked_until = hash_password(pw), True, 0, None
        with db.atomic():
            u.save()
            Session.delete().where(Session.user == u).execute()
        print("再設定しました（次回ログイン時に変更を求めます）")
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
