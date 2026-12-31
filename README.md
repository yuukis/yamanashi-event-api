[![Test](https://github.com/yuukis/yamanashi-event-api/actions/workflows/test.yml/badge.svg?branch=main&event=push)](https://github.com/yuukis/yamanashi-event-api/actions/workflows/test.yml)
[![DockerHub](https://github.com/yuukis/yamanashi-event-api/actions/workflows/dockerhub.yml/badge.svg?branch=main&event=push)](https://github.com/yuukis/yamanashi-event-api/actions/workflows/dockerhub.yml)
[![DeployToAWS](https://github.com/yuukis/yamanashi-event-api/actions/workflows/aws-deploy.yml/badge.svg?branch=main&event=push)](https://github.com/yuukis/yamanashi-event-api/actions/workflows/aws-deploy.yml)

# Yamanashi Tech Events API

<!-- ABOUT THE PROJECT -->
## About The Project

This is an API for tech events in Yamanashi prefecture, Japan. It collects
events of local communities from [connpass](https://connpass.com), iCalendar
feeds and an archive of past events, and serves them as JSON and over
[MCP](#mcp-server).

This API is available at the following URL.

https://api.event.yamanashi.dev

<!-- GETTING STARTED -->
## Getting Started

### Prerequisites

* Python 3.14 or later

### Installation

1. Clone the repo
   ```sh
   git clone https://github.com/yuukis/yamanashi-event-api.git
    ```
2. Install Python packages
    ```sh
    pip install -r requirements.txt
    # to run the tests as well:
    pip install -r requirements.txt -r requirements-dev.txt
    ```
3. Copy `.env.example` to `.env` and set environment variables
    ```ini
    CONNPASS_API_KEY=YOUR_CONNPASS_API_KEY
    ```
4. Run the app
    ```sh
    uvicorn app.main:app --reload
    ```
5. Access to http://localhost:8000

With `CONNPASS_SNAPSHOT` empty, as in `.env.example`, every request that is not
cached queries connpass directly, without regard to its limits (1 request per
12 seconds and 100 per day). Prefer Docker Compose below, which keeps to them.

### Docker Compose Installation

If you have Docker and Docker Compose installed, you can use the following steps to get the project running:

1. Clone the repo
    ```sh
    git clone https://github.com/yuukis/yamanashi-event-api.git
    ```

2. Create `.env` and the data directory, which the containers (UID 10001) must be able to write
    ```sh
    cp .env.example .env    # and set CONNPASS_API_KEY
    sudo install -d -m 700 -o 10001 -g 10001 data
    ```
    If you ran an earlier version, stop its containers and also hand over the
    existing files: `sudo chown -R 10001:10001 data`

3. Build and run the Docker services
    ```sh
    docker compose up --build
    ```

4. Access to http://localhost:8000

For production, see [本番環境の構築と移行](docs/deployment.ja.md) (Docker on a
server) or [AWS での運用](docs/aws.ja.md) (Lambda).

<!-- USAGE EXAMPLES -->
## Usage

* Get recent events

    ```sh
    curl http://localhost:8000/events
    ```

* Get today's events

    ```sh
    curl http://localhost:8000/events/day/today
    ```

* Get events by year/month

    ```sh
    curl http://localhost:8000/events/month/2023/12
    ```

* Get events by date range

    ```sh
    curl http://localhost:8000/events/range/from/2023/12/to/2024/02
    ```

* Get a single event by its `uid`, whenever it takes place (requires both the
  [connpass](#connpass-snapshot) and the [feed snapshot](#feed-snapshot))

    ```sh
    curl http://localhost:8000/events/event_415940@connpass.com
    ```

* Get events by keyword

    ```sh
    curl http://localhost:8000/events?keyword=Python
    ```

See [API document](https://yuukis.github.io/yamanashi-event-api) for more details.

## connpass Snapshot

connpass's API allows only 1 request / 12 seconds and 100 requests / day,
far too few to query it per API request. Setting `CONNPASS_SNAPSHOT` (a
file path) switches the API to serve connpass data from a snapshot file
instead, written by a separate sync job that is the only connpass client:

```sh
CONNPASS_SNAPSHOT=data/connpass-snapshot.json python -m app.sync --loop
```

Every cycle (2 hours by default) the job re-fetches a recent window of
events for each configured query, refreshes groups once a day, and uses
whatever the day's request budget can spare to backfill the full event
history, so `/summary/*` and older months fill in over the first day or
so. The request budget is persisted next to the snapshot
(`*.state.json`), so restarts don't reset it. `docker-compose.yml` runs the
job as the `sync` service, and `app.feeds` (see below) as `feeds`. See [Configuration](docs/config.md#connpass_sync)
for its settings.

`CONNPASS_SNAPSHOT` may also be an http(s) URL of a snapshot published
elsewhere (e.g. for a serverless deployment); the API re-fetches it every
5 minutes. Leave it unset to query connpass live per request, as before.

### Feed Snapshot

Setting `FEEDS_SNAPSHOT` as well makes the API read iCalendar feeds and
archive indexes from a snapshot written by `python -m app.feeds --loop`. The
API then never waits for an upstream server, and computes each response from
the snapshots instead of keeping responses in memory.

### AWS Lambda

Both variables also accept an `s3://bucket/key` location. `template.yml`
deploys such a setup; see [AWS での運用](docs/aws.ja.md).

## MCP Server

This API also exposes an [MCP](https://modelcontextprotocol.io) server at
`/mcp` (Streamable HTTP transport) for MCP-compatible clients (e.g. Claude,
Claude Code).

```sh
claude mcp add --transport http yamanashi-event-api https://api.event.yamanashi.dev/mcp
```

For a local instance, use `http://localhost:8000/mcp` instead.

Only the full-detail tools (`list_events_full`, `list_events_full_by_day`,
`list_groups`) are exposed, so results always include the `description`
field. The compact `/events` endpoints remain REST-only.

You can also try it with
[MCP Inspector](https://github.com/modelcontextprotocol/inspector)
(`npx @modelcontextprotocol/inspector`, Transport Type `Streamable HTTP`,
URL `http://localhost:8000/mcp`).

## Keywords

Each event includes a `keywords` field with up to 5 normalized keywords
(e.g. `Python`, `AWS`, `もくもく会`, `初心者歓迎`), so clients can filter
events without worrying about notation variations.

```json
{
  "title": "JAWS-UG山梨 【第12回】勉強会",
  "keywords": ["AWS", "LT会", "初心者歓迎", "オンライン"]
}
```

Keywords are extracted from the title, catch, hash tag, description and
group info using the regex-based dictionary in `app/keywords.yaml` (no
external API). Add new keywords by editing that file.

`GET /keywords/aliases` lists keywords with alternative spellings. Clients
can fetch it once when opening the search page. For example, the entry
`{"keyword": "CoderDojo", "aliases": ["コーダー道場"]}` lets a search for
either spelling match the other. The extractor also matches each alias
literally. Keep broader terms such as `小学生` under `patterns` so they
help classify events without appearing as synonyms.

Archive events inherit their own `keywords` field if present; otherwise
they're extracted the same way. The `keyword` query parameter matches
extracted keywords too.

Each community in `/groups` and `/groups/{group_key}` has a `keywords` field
as well, extracted with the same dictionary from its own title, subtitle,
description and key. The events it has held are not taken into account. It is
an empty array if nothing matches, and archive communities can bring their own
`keywords` too.

## Configuration

`app/config.yaml` controls the API's metadata and which events/groups it
serves (connpass groups, iCal feeds, external archive indexes, prefecture
matching, etc). See [Configuration](docs/config.md) for the full reference.

## Dependencies

`requirements.txt`, `requirements-dev.txt` and `requirements-deploy.txt` are
lock files generated by [pip-tools](https://github.com/jazzband/pip-tools),
with every package pinned and hashed. Don't edit them by hand: edit
`requirements.in` (runtime), `requirements-dev.in` (tests) or
`requirements-deploy.in` (AWS deploy workflow) and regenerate them on Python
3.14.

```sh
pip install pip-tools
pip-compile --generate-hashes --strip-extras requirements.in
pip-compile --generate-hashes --strip-extras requirements-dev.in
pip-compile --generate-hashes --strip-extras --allow-unsafe requirements-deploy.in
```

To upgrade everything to the latest versions, add `--upgrade` to each
command; to upgrade one package, add `--upgrade-package <name>`.

Dependabot (`.github/dependabot.yml`) also opens these upgrades as pull
requests: a weekly PR grouping all minor and patch updates, a separate PR
for each major update, and a monthly PR for GitHub Actions.

## Releasing

Run the `Release` workflow on `main` with the version to release, from the
Actions tab or with the GitHub CLI:

```sh
gh workflow run release.yml -f version=1.10.0
```

It runs the tests, sets `metadata.version` in `app/config.yaml`, commits and
tags it, creates a GitHub release with generated notes, and publishes the
Docker image and the API document. Don't edit the version or push a tag by
hand. Merging to `main` alone never changes the version.

## Using It for Other Regions

The API is built for Yamanashi, but the region and communities it covers are
defined in `app/config.yaml`. You are welcome to fork this repository and run
it for your own region, without changing any code. See
[ほかの地域で使う](docs/customize.ja.md) for what to change.

<!-- LICENSE -->
## License

Distributed under the Apache License, Version 2.0. See `LICENSE` for more information.

<!-- CONTACT -->
## Contact

Yuuki Shimizu - [@yuuki_maxio](https://x.com/yuuki_maxio) 

<!-- ACKNOWLEDGEMENTS -->
## Acknowledgements

* [shingen.py](https://shingenpy.connpass.com)
  - python user community in Yamanashi, Japan
* [Connpass](https://connpass.com)
