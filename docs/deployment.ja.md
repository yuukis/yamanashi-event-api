# 本番環境の構築と移行

Ubuntu のサーバーに Docker と Nginx で構築する手順です。`api.example.com` は実際のドメインに置き換えてください。コマンドは sudo を使える管理用ユーザーで実行します。

ほかの地域向けに fork して使う場合は、先に [ほかの地域で使う](customize.ja.md) で設定を変更し、以下のリポジトリの URL と配置先（`/opt/yamanashi-event-api`）を読み替えてください。

## 構成

| サービス | 役割 |
|---|---|
| `web` | API。`data/` のスナップショットを読んで応答する |
| `sync` | connpass から 2 時間ごとに取得し、`data/connpass-snapshot.json` に保存する |
| `feeds` | iCalendar とアーカイブを 1 時間ごとに取得し、`data/feeds-snapshot.json` に保存する |

- 本番のファイルは root 所有にし、開発用ユーザーから `.env` を読めないようにする
- 開発用ユーザーを `docker` グループに入れない（実質的に root 権限と同じになるため）
- アプリは `127.0.0.1` だけで待ち受け、外部には Nginx から HTTPS で公開する
- **同じ connpass API キーで、`sync` を 2 か所同時に動かさない。** 1 日 100 回の上限を超えます（AWS の `eventapi-sync` も含む）
- `data/` のバックアップは不要。失っても、connpass から 1 日ほどで作り直せる

## 新しいサーバーに構築する

Docker、Nginx、certbot がなければ、先にインストールします。

```bash
sudo apt update
sudo apt install docker.io docker-compose-v2 nginx certbot python3-certbot-nginx
```

ファイアウォールは、SSH、HTTP、HTTPS だけを許可してください。

### 1. アプリの配置

```bash
sudo install -d -m 700 /opt/yamanashi-event-api
sudo git clone https://github.com/yuukis/yamanashi-event-api.git /opt/yamanashi-event-api
sudo -i
cd /opt/yamanashi-event-api
install -m 600 .env.example .env
install -d -m 700 -o 10001 -g 10001 data
nano .env
docker compose build --pull
```

`.env` には次の値を設定します。移行の場合は、旧サーバーと同じ値にします。

- `CONNPASS_API_KEY`
- `EVENTS_REFRESH_TOKEN`（管理用の更新 API を使う場合）
- `PORT=8001`（既定の 8000 は、同じサーバーでの開発用に空けておく）

以降の `docker compose` と `data/` の操作は、この root のシェルで、このディレクトリから実行します。

### 2. Nginx と証明書

```bash
cp deploy/nginx.conf.example /etc/nginx/sites-available/api.example.com
nano /etc/nginx/sites-available/api.example.com
ln -s /etc/nginx/sites-available/api.example.com /etc/nginx/sites-enabled/
nginx -t && systemctl reload nginx
```

DNS がすでにこのサーバーを向いている場合は、`certbot --nginx -d api.example.com --redirect` で証明書を取得します。移行の場合は、次の手順に従ってください。

## 旧サーバーから移行する

API は読み取り専用なので、旧サーバーの `web` を動かしたまま、公開を止めずに移行できます。止めるのは `sync` だけです。

`BIND_ADDRESS` は変更しないでください。アプリは接続元が Nginx だけである前提で、転送ヘッダーを信頼します。

旧サーバーで古い版（1.9.0 以前）を動かしている場合は、移行が終わるまで `git pull` をしないでください。`data/` の所有者や待ち受けアドレスなど、構成が変わっています。

1. 新しいサーバーで、上の「新しいサーバーに構築する」を済ませる（アプリはまだ起動しない）
2. DNS を切り替える前に、TXT レコードで証明書を取得する。表示された値を DNS に登録し、反映を確認してから Enter を押す

   ```bash
   certbot -a manual -i nginx --preferred-challenges dns -d api.example.com --redirect
   ```

3. 旧サーバーの `sync` を止める。`web` は動かしたままにする

   ```bash
   sudo docker compose stop sync    # 古い環境では docker-compose
   ```

4. 手元の PC を経由して、2 つのファイルを新しいサーバーの管理用ユーザーに送る。`state` には当日のリクエスト数が入っているので、必ず一緒に送る

   ```bash
   scp -3 old-server:<配置場所>/data/connpass-snapshot.json old-server:<配置場所>/data/connpass-snapshot.state.json new-server:
   ```

5. 新しいサーバーの root のシェルで、配置して起動する（`<管理用ユーザー>` は置き換える）

   ```bash
   install -m 600 -o 10001 -g 10001 /home/<管理用ユーザー>/connpass-snapshot.json /home/<管理用ユーザー>/connpass-snapshot.state.json data/
   docker compose up -d
   docker compose ps
   docker compose logs --tail 50
   ```

6. DNS を変える前に、新しいサーバーの応答を確認する

   ```bash
   curl --resolve api.example.com:443:<新しいサーバーの IP アドレス> https://api.example.com/groups
   ```

7. DNS を新しいサーバーに向ける。IPv6 の AAAA レコードがある場合は、それも変更または削除する
8. DNS の反映後、証明書を自動更新できる方式で取り直す。手順 2 の証明書は**自動更新されません**

   ```bash
   certbot --nginx -d api.example.com --force-renewal --redirect
   certbot renew --dry-run
   ```

9. 次の `sync` のログに `connpass sync cycle finished` が出て、`failed` が空であることを確認する

   ```bash
   docker compose logs sync --tail 20
   ```

### 切り戻し

1. 新しいサーバーで `docker compose stop sync` を実行する
2. `data/` の `connpass-snapshot.json` と `connpass-snapshot.state.json` を、旧サーバーに戻す
3. 旧サーバーで `sync` を起動する
4. DNS を元に戻す

### 移行後の片付け

1〜2 週間ほど問題がないことを確認してから行います。

- 旧サーバーの `web` を止め、`.env`、`data/`、Docker イメージを削除する
- 転送に使ったファイルと、証明書の取得に使った TXT レコードを削除する

## 更新

```bash
sudo -i
cd /opt/yamanashi-event-api
git pull
docker compose build --pull
docker compose up -d
```

コードに変更がなくても、ベースイメージの更新を取り込むため、月に 1 回ほど実行してください。同時に、`docker compose ps` ですべてのサービスが動いていることと、`docker compose logs sync feeds --since 24h` にエラーがないことも確認します。失敗しても通知は届きません。
