# RenkeiNavi（れんけいナビ）

地域連携室で紹介・逆紹介を受け付け、担当医ごとに返書の期限と送付状況を管理するWebアプリです。連携先台帳、訪問記録、CSV取込、月次集計、印刷用帳票を備えています。データはサーバー上のSQLiteに保存します。

**初めて試すときは架空データだけを使ってください。** 紹介率の式や返書期限はサンプルです。実運用の前に院内規程と適用する制度に合わせて確認してください。

## 手元で試す

Python 3.14、Git、CookieとJavaScriptが有効なブラウザを用意します。Gitの代わりにGitHubの「Code → Download ZIP」で展開した場合は、展開先でインストールから始めます。

```sh
git clone https://github.com/monou-jp/RenkeiNavi.git
cd RenkeiNavi
```

### Windows（PowerShell）

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:RENKEI_DATA = "$PWD\data\demo"
$env:RENKEI_DEMO = "1"
.\.venv\Scripts\python.exe app.py
```

### Linux / macOS

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
RENKEI_DATA="$PWD/data/demo" RENKEI_DEMO=1 .venv/bin/python app.py
```

[http://127.0.0.1:8080/](http://127.0.0.1:8080/) を開きます。初回はデータ生成に少し時間がかかります。ポート使用中なら `app.py --port 8081` で起動し直してください。

1. 地域連携室の `renkei` / `demo1234` でログインし、ダッシュボードから期限超過の返書を開きます。
2. 「CSV取込・出力」で「連携先台帳」を選び、[サンプル](samples/連携先台帳_取込サンプル.csv)をアップロードします。列の対応を確認して取り込み、台帳で「見本クリニック」を検索します。
3. ログアウトして `doctor` で担当の返書、`admin` で病院設定を確認できます。パスワードは共通です。デモでは画面からのバックアップ操作を停止しています。

終了は Ctrl+C です。既知のパスワードがあるためデモをネットワークに公開しないでください。

## 空のDBから始める

デモを停止し、**新しいターミナル**で同じフォルダを開きます。`config.py` と `RENKEI_*` が未設定の新規導入を想定しています。以下のいずれかを実行します。

- Windows では `.\.venv\Scripts\python.exe app.py`
- Linux / macOS では `.venv/bin/python app.py`

同じURLで病院名、管理者名、パスワードを登録します。初回登録者が管理者になるため、この作業が済むまで他の人からアクセスできない状態にします。標準の保存先は `data/renkei.db` です。上記のデモ用DBとは分かれています。

## 関連資料

- [変更履歴](CHANGELOG.md)で、各版の機能の変更、不具合の修正、集計結果や権限への影響を確認できます。
- [操作ガイド](docs/usage.md)には役割別の権限、初期設定、日常業務、集計式、CSV、APIをまとめています。
- [運用ガイド](docs/operations.md)では設定、バックアップ、復元、更新、トラブル対応を説明します。
- [脆弱性の非公開報告](SECURITY.md)と[開発・貢献手順](CONTRIBUTING.md)もご確認ください。

## ライセンス

Copyright © 2026 門王 (monou.jp)

OSS版は **AGPL-3.0-or-later** です。GNU Affero General Public License 第3版またはそれ以降の版を選択できます。[ライセンス全文](LICENSE)をご確認ください。無保証です。改変版をネットワーク越しに利用させる場合は、第13条に従い利用者が対応するソースを無償で取得できるようにしてください。

ソースコード公開を条件としない有償の独自ライセンスも提供します。希望される方は[門王](https://monou.jp/)へご相談ください。適用範囲は個別契約で定め、第三者のライブラリには各ライセンスが適用されます。
