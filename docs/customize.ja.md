# ほかの地域で使う

このリポジトリは、山梨県の技術イベントを集めた API です。対象の地域やグループは設定ファイルにまとめてあるので、fork して書き換えれば、ほかの地域の API としても使えます。プログラムの変更は不要です。

日本国内での利用を前提にしています。「今日」「今週」などは日本時間で判定し、イベントは主に [connpass](https://connpass.com) から取得します。

## 1. 用意するもの

- **connpass の API キー**：connpass に申請して、自分のキーを取得します。利用制限（12 秒に 1 回、1 日 100 回）はキーごとにかかるので、ほかの人や別の環境と共有しないでください
- 動かす場所：Docker が使えるサーバー、または AWS

## 2. 設定を書き換える

`app/config.yaml` を編集します。各項目の詳しい説明は [Configuration](config.md) にあります。

| 項目 | 内容 |
|---|---|
| `metadata.title` / `description` / `version` | API の名前、説明、バージョン |
| `api_client.user_agent` | connpass に送る名前。**必ず自分のリポジトリの URL に変えてください**。変えないと、問い合わせが元の作者に届きます |
| `scope.prefecture` | 住所に含まれる文字列（例：`長野県`）。登録していないグループのイベントも、開催地で拾えます |
| `scope.connpass` | 対象のグループ。`https://<subdomain>.connpass.com/` の `<subdomain>` を書きます |
| `scope.icalendar` | connpass 以外の iCalendar フィード。使わなければ、項目ごと削除します |
| `scope.archives` | 過去のイベントをまとめた JSON。使わなければ、項目ごと削除します。**元の設定を残すと、山梨の過去のイベントが混ざります** |

全国で 1 つのグループを共有しているコミュニティは、イベント名に含まれる地域名で絞り込めます（[chapter entry](config.md#scopeconnpass)）。

最小限の設定は次のとおりです。

```yaml
metadata:
  title: 'Nagano Tech Events API'
  description: 'API for tech events in Nagano prefecture.'
  version: '0.1.0'

api_client:
  user_agent: 'NaganoTechEventAPI/{version} (+https://github.com/<ユーザー名>/<リポジトリ名>)'

scope:
  prefecture:
    - '長野県'
  connpass:
    - subdomain: 'some-group'
```

イベントに付くキーワード（`Python`、`もくもく会` など）は、`app/keywords.yaml` で追加や変更ができます。地域に固有の内容は含まれていないので、そのままでも使えます。

## 3. 動かす

まず [Docker Compose の手順](../README.md#docker-compose-installation) で、手元で動作を確認します。取得の間隔と回数は、`sync` が connpass の制限内に収めます。`sync` の 1 回目が終わるまでの数分間は、503 が返ります。

README にある `uvicorn` だけで動かす方法は、キャッシュがなければアクセスのたびに connpass へ問い合わせ、この制限を守りません。動作確認には使わないでください。

公開する場合は、次のどちらかを選びます。

| | サーバー（Docker） | AWS Lambda |
|---|---|---|
| 手順 | [本番環境の構築と移行](deployment.ja.md) | [AWS での運用](aws.ja.md) |
| 応答 | 安定して速い | 起動待ちで、ときどき数秒遅れる |
| 管理 | OS や証明書の更新が必要 | サーバーの管理は不要 |

**同じ connpass API キーで、`sync` を 2 か所同時に動かさないでください。** 1 日の上限を超えます。公開する環境で始める前に、手元の `sync` を `docker compose down` で止めてください。リクエスト数は環境ごとに数えるので、同じ日に続けて始める場合は、`data/` の `connpass-snapshot.json` と `connpass-snapshot.state.json` も移します。取得済みのデータもそのまま使えます。

起動した直後は、直近のイベントだけがそろいます。過去の履歴は、上限の範囲で 1 日ほどかけて取得します。

## 4. 山梨向けの内容を直す

動作には影響しませんが、公開する前に見直してください。

- `README.md`：名前、公開 URL、バッジ、連絡先、謝辞
- `docs/index.html`：GitHub Pages 用の API 仕様書。使わなければ削除します。使う場合は、設定を変えた後に作り直します（下記）

GitHub Actions は、必要な Secret を登録しなければ、テストだけが動きます。Docker Hub への公開（`dockerhub.yml`）と AWS へのデプロイ（`aws-deploy.yml`）は、自動でスキップされます。Docker Hub に公開する場合は、Secret に `DOCKERHUB_USERNAME` と `DOCKERHUB_TOKEN` を登録してください。イメージ名は `<ユーザー名>/<リポジトリ名>` になります。

`docs/index.html` は、依存パッケージをインストールした環境で、次のように作り直します。

```sh
python - <<'PY'
import json, re
from app.main import app

path = "docs/index.html"
html = open(path, encoding="utf-8").read()
spec = app.openapi()
start = html.index("var spec = ") + len("var spec = ")
_, length = json.JSONDecoder().raw_decode(html[start:])
html = html[:start] + json.dumps(spec) + html[start + length:]
title = spec["info"]["title"]
html = re.sub(r"<title>.*?</title>", lambda _: f"<title>{title} - ReDoc</title>", html)
open(path, "w", encoding="utf-8").write(html)
PY
```

## 5. テスト

テストは専用の設定（`tests/config.yaml`）を使うので、`app/config.yaml` を書き換えてもそのまま通ります。`tests/config.yaml` を変更する必要はありません。

## ライセンス

[Apache License 2.0](../LICENSE) です。`LICENSE` は残し、変更したことがわかるようにしてください。

## 元のリポジトリの更新を取り込む

```sh
git remote add upstream https://github.com/yuukis/yamanashi-event-api.git
git fetch upstream
git merge upstream/main
```

`app/config.yaml` と `README.md` は競合することがあります。自分の地域の内容を残してください。
