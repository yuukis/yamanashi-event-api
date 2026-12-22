# AWS（Lambda）での運用

AWS Lambda で動かす場合の手順です。サーバーで Docker を使う場合は、[本番環境の構築と移行](deployment.ja.md)を参照してください。

ほかの地域向けに fork して使う場合は、先に [ほかの地域で使う](customize.ja.md) で設定を変更してください。

## 構成

| 関数 | 役割 | 実行 |
|---|---|---|
| `eventapi-sync` | connpass から取得し、S3 に保存 | 2 時間ごと（初期状態は**無効**） |
| `eventapi-feeds` | iCalendar とアーカイブを取得し、S3 に保存 | 1 時間ごと |
| `eventapi-warm` | API の実行環境を 4 つ待機させる（起動直後の待ちを減らすため） | 5 分ごと |
| `eventapi-lambda` | S3 を読んで応答（外部には接続しない） | API Gateway（HTTP API）から |

- 取得に失敗した場合は、前回のデータを残します。`Last-Modified` は、内容が変わったときだけ更新します
- 例外として、`feeds` にまだないフィードは API が直接取得します（設定に追加した直後など）
- `POST /admin/archive/refresh` は、取得した内容を S3 に保存します。すべての実行環境に反映されるまで最大 30 秒かかります

**同じ connpass API キーで、`sync` を 2 か所同時に動かさないでください。** 1 日 100 回の上限を超えます。

## GitHub の設定

`main` に push すると自動でデプロイします。

| 種類 | 名前 | 内容 |
|---|---|---|
| Secret | `CONNPASS_API_KEY` | 必須 |
| Secret | `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | 必須。S3、IAM、API Gateway、EventBridge Scheduler、CloudWatch Logs も作成できる権限が必要 |
| Secret | `EVENTS_REFRESH_TOKEN` | 管理用の更新 API を使う場合 |
| Variable | `AWS_SYNC_ENABLED` | `true` で `sync` の定期実行を有効化 |
| Variable | `AWS_SYNC_RESERVED_CONCURRENCY` | 同時実行数の予約でデプロイに失敗する場合は `none` |
| Variable | `AWS_WARM_COUNT` | 待機させる API の実行環境の数（既定は 4）。同時実行数の枠が小さい場合は減らす |
| Variable | `AWS_CUSTOM_DOMAIN_NAME` / `AWS_CERTIFICATE_ARN` | 独自ドメインを使う場合。証明書は ACM の東京リージョンで発行 |

## 新しく始める

1. `AWS_SYNC_ENABLED` を `true` にしてデプロイする
2. 最初のデータを取得する

   ```bash
   aws lambda invoke --function-name eventapi-feeds /dev/stdout
   aws lambda invoke --function-name eventapi-sync --invocation-type Event /dev/stdout
   ```

3. 数分待ってから、`ApiUrl` で応答を確認する。`sync` の 1 回目が終わるまでは、503 が返ります
4. 独自ドメインを使う場合は、次の「サーバーからの切り替え」の手順 6 と 7 を行う

## サーバーからの切り替え

サーバーで動かしている API を AWS に移す手順です。

1. `AWS_SYNC_ENABLED` を設定せずにデプロイし、`eventapi-feeds` を 1 回実行する

   ```bash
   aws lambda invoke --function-name eventapi-feeds /dev/stdout
   ```

2. サーバーの `sync` を止める。`web` は動かしたままにする
3. サーバーの 2 つのファイルを S3 に送る。`state` には当日のリクエスト数が入っているので、必ず一緒に送る

   ```bash
   aws s3 cp data/connpass-snapshot.json s3://<SnapshotBucketName>/
   aws s3 cp data/connpass-snapshot.state.json s3://<SnapshotBucketName>/
   ```

4. `ApiUrl` で、応答の内容と速度を確認する
5. `AWS_SYNC_ENABLED` を `true` にして、もう一度デプロイする
6. ACM で証明書を発行し、独自ドメインの変数を設定してデプロイする
7. DNS を `CustomDomainTarget` への CNAME に変更する

切り戻すときは、`AWS_SYNC_ENABLED` を `false` にしてデプロイし、S3 の 2 つのファイルをサーバーに戻してから、サーバーの `sync` を起動します。最後に DNS を戻します。

## 制約

- 5 件以上のアクセスが重なったときや、AWS が実行環境を入れ替えたときは、起動待ちで応答が数秒遅れることがあります。待機用のアクセス中（5 分ごとに約 1.5 秒）も同様です
- 圧縮前の応答が 6MB を超えると、gzip に対応していないクライアントではエラーになります。2026 年 12 月時点の最大は、全期間を指定した場合の約 4MB です
- 失敗しても通知は届きません。`/eventapi/` で始まるロググループと、各関数の `Errors` を確認してください
