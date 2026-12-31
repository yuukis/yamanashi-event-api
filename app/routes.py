from typing import List, Literal
from fastapi import BackgroundTasks, Path, Query, HTTPException, Depends, Header, Request
from fastapi.responses import RedirectResponse, Response, JSONResponse
from fastapi_mcp import FastApiMCP
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from . import service
from .models import Event, Group, KeywordAliases
from .models import GroupActivity, YearSummary, HeatmapBucket, EventsSummary
from .models import GroupYearlyActivity, GroupSummary, GroupsSummary
import hmac
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime, parsedate_to_datetime

from .main import app

LIST_CACHE_CONTROL = "public, no-cache"
JST = timezone(timedelta(hours=9))


@app.get("/", include_in_schema=False)
def docs_redirect():
    return RedirectResponse(url="/docs")


@app.get("/events", response_model=List[Event],
         operation_id="list_events",
         summary="List recent events")
async def read_events(
    response: Response,
    background_tasks: BackgroundTasks,
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    days = service.config["recent_days"] if "recent_days" in service.config else 90
    now = datetime.now(JST)
    dt_from = now - timedelta(days=days)
    dt_to = now + timedelta(days=days)
    return await read_events_range(response, background_tasks,
                                   dt_from.year, dt_from.month,
                                   dt_to.year, dt_to.month,
                                   keyword, uid, fields, if_modified_since)


@app.get("/events/day/today", response_model=List[Event],
         operation_id="list_events_today",
         summary="List today's events")
async def read_events_day_today(
    response: Response,
    background_tasks: BackgroundTasks,
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    today = datetime.now(JST).date()
    return await read_events_for_days(response, background_tasks,
                                      today, 1, keyword, uid, fields,
                                      if_modified_since)


@app.get("/events/week/this", response_model=List[Event],
         operation_id="list_events_this_week",
         summary="List this week's events")
async def read_events_this_week(
    response: Response,
    background_tasks: BackgroundTasks,
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    today = datetime.now(JST).date()
    monday = today - timedelta(days=today.weekday())
    return await read_events_for_days(response, background_tasks,
                                      monday, 7, keyword, uid, fields,
                                      if_modified_since)


@app.get("/events/week/next", response_model=List[Event],
         operation_id="list_events_next_week",
         summary="List next week's events")
async def read_events_next_week(
    response: Response,
    background_tasks: BackgroundTasks,
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    today = datetime.now(JST).date()
    next_monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
    return await read_events_for_days(response, background_tasks,
                                      next_monday, 7, keyword, uid, fields,
                                      if_modified_since)


@app.get("/events/year/{year}", response_model=List[Event],
         operation_id="list_events_by_year",
         summary="List events in a specific year")
async def read_events_year(
    response: Response,
    background_tasks: BackgroundTasks,
    year: int = Path(ge=service.MIN_EVENT_YEAR, le=service.MAX_EVENT_YEAR),
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    return await read_events_range(response, background_tasks,
                                   year, 1, year, 12,
                                   keyword, uid, fields, if_modified_since)


@app.get("/events/month/{year}/{month}", response_model=List[Event],
         operation_id="list_events_by_month",
         summary="List events in a specific year and month")
async def read_events_month(
    response: Response,
    background_tasks: BackgroundTasks,
    year: int = Path(ge=service.MIN_EVENT_YEAR, le=service.MAX_EVENT_YEAR),
    month: int = Path(ge=1, le=12),
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    return await read_events_range(response, background_tasks,
                                   year, month, year, month,
                                   keyword, uid, fields, if_modified_since)


@app.get("/events/day/{year}/{month}/{day}", response_model=List[Event],
         operation_id="list_events_by_day",
         summary="List events on a specific day")
async def read_events_day(
    response: Response,
    background_tasks: BackgroundTasks,
    year: int = Path(ge=service.MIN_EVENT_YEAR, le=service.MAX_EVENT_YEAR),
    month: int = Path(ge=1, le=12),
    day: int = Path(ge=1, le=31),
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    ymd = [f"{year:04}{month:02}{day:02}"]
    events, last_modified = service.get_events(
        {"ymd": ymd, "keyword": keyword, "uid": uid}, background_tasks)

    return build_list_response(response, events, Event, last_modified,
                               fields, if_modified_since)


@app.get("/events/range/from/{from_year}/{from_month}/to/{to_year}/{to_month}",
         response_model=List[Event],
         operation_id="list_events_by_range",
         summary="List events within a date range")
async def read_events_range(
    response: Response,
    background_tasks: BackgroundTasks,
    from_year: int = Path(ge=service.MIN_EVENT_YEAR, le=service.MAX_EVENT_YEAR),
    from_month: int = Path(ge=1, le=12),
    to_year: int = Path(ge=service.MIN_EVENT_YEAR, le=service.MAX_EVENT_YEAR),
    to_month: int = Path(ge=1, le=12),
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    if from_year > to_year or (from_year == to_year and from_month > to_month):
        raise HTTPException(status_code=400, detail="Invalid date range")

    ym = year_month_range(from_year, from_month, to_year, to_month)

    events, last_modified = service.get_events(
        {"ym": ym, "keyword": keyword, "uid": uid}, background_tasks)

    return build_list_response(response, events, Event, last_modified,
                               fields, if_modified_since)


@app.get("/events/upcoming", response_model=List[Event],
         operation_id="list_events_upcoming",
         summary="List upcoming events (not yet ended)")
async def read_events_upcoming(
    response: Response,
    background_tasks: BackgroundTasks,
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    days = service.config["recent_days"] if "recent_days" in service.config else 90
    now = datetime.now(JST)
    dt_from = now - timedelta(days=days)
    dt_to = now + timedelta(days=days)
    ym = year_month_range(dt_from.year, dt_from.month, dt_to.year, dt_to.month)

    events, last_modified = service.get_events(
        {"ym": ym, "keyword": keyword, "uid": uid}, background_tasks)

    now_jst = datetime.now(JST)
    ended_ats = [ev.ended_at_datetime(JST) for ev in events]
    past_ended_ats = [dt for dt in ended_ats if dt is not None and dt <= now_jst]
    if past_ended_ats:
        most_recently_ended = max(past_ended_ats).astimezone(timezone.utc)
        if last_modified is None or most_recently_ended > last_modified:
            last_modified = most_recently_ended

    events = [ev for ev in events if ev.is_upcoming(now_jst)]

    return build_list_response(response, events, Event, last_modified,
                               fields, if_modified_since)


# Must stay below the other /events/... routes with a single segment, which
# it would match as well.
@app.get("/events/{uid}", response_model=Event,
         operation_id="get_event",
         summary="Get a single event",
         responses={404: {"description": "Event not found"},
                    503: {"description": "Snapshots not available"}})
async def read_event(
    response: Response,
    uid: str,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    """Finds the event whenever it takes place, including cancelled ones."""
    # Without the snapshots this would page through connpass's full history,
    # which its request limits don't allow, and fail when any feed is down.
    if service.snapshot_version() is None:
        raise HTTPException(
            status_code=503,
            detail="CONNPASS_SNAPSHOT and FEEDS_SNAPSHOT are not configured")

    events = []
    # A blank uid would mean "no filter" to get_events().
    if uid.strip():
        events, last_modified = service.get_events({"uid": uid})
    if not events:
        raise HTTPException(status_code=404, detail=f"Event '{uid}' not found")

    return build_item_response(response, events[0], Event, last_modified,
                               fields, if_modified_since)


def year_month_range(from_year: int, from_month: int,
                     to_year: int, to_month: int) -> List[str]:
    ym = []
    y = from_year
    m = from_month
    while True:
        ym.append(f"{y:04}{m:02}")
        if y == to_year and m == to_month:
            break
        m += 1
        if m > 12:
            y += 1
            m = 1
    return ym


async def read_events_for_days(
    response: Response,
    background_tasks: BackgroundTasks,
    base_date,
    days: int,
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    if_modified_since: str = None
):
    ymd = [(base_date + timedelta(days=i)).strftime("%Y%m%d") for i in range(days)]
    events, last_modified = service.get_events(
        {"ymd": ymd, "keyword": keyword, "uid": uid}, background_tasks)

    return build_list_response(response, events, Event, last_modified,
                               fields, if_modified_since)


def format_last_modified(last_modified: datetime) -> str:
    """Format as an RFC 7231 IMF-fixdate. Uses email.utils rather than
    strftime("%a"/"%b") since those directives are locale-dependent and
    would break HTTP date parsing under a non-English locale."""
    return format_datetime(last_modified, usegmt=True)


def is_not_modified(if_modified_since: str, last_modified) -> bool:
    """Compare the client's If-Modified-Since header against the resource's
    actual last-modified time. HTTP dates only carry second precision, so
    last_modified is truncated the same way before comparing."""
    if last_modified is None or if_modified_since is None:
        return False
    try:
        since = parsedate_to_datetime(if_modified_since)
    except (TypeError, ValueError):
        return False
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    return last_modified.replace(microsecond=0) <= since


def filter_model_fields(items, model, fields: str = None):
    """Return items pruned to the requested comma-separated field names,
    or None if no filtering should be applied (fields is absent/empty).
    model must provide a to_json() static method, e.g. Event or Group."""
    if fields is None:
        return None

    field_names = {f.strip() for f in fields.split(",") if f.strip()}
    if not field_names:
        return None

    return [{k: v for k, v in d.items() if k in field_names}
            for d in model.to_json(items)]


def build_list_response(response: Response, items, model, last_modified,
                        fields: str = None, if_modified_since: str = None,
                        total: int = None, page: int = None,
                        per_page: int = None):
    """items must already be the exact page to return; this only adds
    the X-Total-* headers, it doesn't slice anything itself."""
    headers = {"Cache-Control": LIST_CACHE_CONTROL}
    if last_modified is not None:
        headers["Last-Modified"] = format_last_modified(last_modified)

    if is_not_modified(if_modified_since, last_modified):
        return Response(status_code=304, headers=headers)

    if total is not None and page is not None and per_page is not None:
        total_pages = (total + per_page - 1) // per_page if total > 0 else 0
        headers["X-Total-Count"] = str(total)
        headers["X-Page"] = str(page)
        headers["X-Per-Page"] = str(per_page)
        headers["X-Total-Pages"] = str(total_pages)

    filtered = filter_model_fields(items, model, fields)
    if filtered is None:
        for key, value in headers.items():
            response.headers[key] = value
        return items

    # Returning a JSONResponse here deliberately bypasses response_model
    # validation/serialization, since the shape is a client-chosen subset
    # of the model's fields rather than the full declared schema.
    return JSONResponse(content=filtered, headers=headers)


def build_item_response(response: Response, item, model, last_modified,
                        fields: str = None, if_modified_since: str = None):
    """Like build_list_response(), for a single item."""
    headers = {"Cache-Control": LIST_CACHE_CONTROL}
    if last_modified is not None:
        headers["Last-Modified"] = format_last_modified(last_modified)

    if is_not_modified(if_modified_since, last_modified):
        return Response(status_code=304, headers=headers)

    filtered = filter_model_fields([item], model, fields)
    if filtered is None:
        for key, value in headers.items():
            response.headers[key] = value
        return item

    return JSONResponse(content=filtered[0], headers=headers)


@app.get("/keywords/aliases", response_model=List[KeywordAliases],
         operation_id="list_keyword_aliases",
         summary="List alternative spellings for keyword search")
async def read_keyword_aliases():
    return [KeywordAliases(keyword, aliases)
            for keyword, aliases in service.keyword_extractor.aliases.items()]


@app.get("/groups", response_model=List[Group],
         operation_id="list_groups",
         summary="List community groups")
async def read_groups(
    response: Response,
    background_tasks: BackgroundTasks,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    groups, last_modified = service.get_groups({}, background_tasks)

    return build_list_response(response, groups, Group, last_modified,
                               fields, if_modified_since)


@app.get("/groups/{group_key}", response_model=Group,
         operation_id="get_group",
         summary="Get a single community group")
async def read_group(
    response: Response,
    background_tasks: BackgroundTasks,
    group_key: str,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    groups, last_modified = service.get_groups({}, background_tasks)
    group = next((g for g in groups if g.key == group_key), None)
    if group is None:
        raise HTTPException(status_code=404,
                            detail=f"Group '{group_key}' not found")

    return build_item_response(response, group, Group, last_modified,
                               fields, if_modified_since)


@app.get("/groups/{group_key}/events", response_model=List[Event],
         operation_id="list_group_events",
         summary="List events for a specific group")
async def read_group_events(
    response: Response,
    background_tasks: BackgroundTasks,
    group_key: str,
    keyword: str = None,
    uid: str = None,
    fields: str = None,
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=200),
    order: Literal["asc", "desc"] = "desc",
    if_modified_since: str = Header(None)
):
    source = service.find_group_source(group_key)
    if source is None:
        raise HTTPException(status_code=404,
                            detail=f"Group '{group_key}' not found")

    # No date scope here (unlike /events/*), so this targets the group's
    # full history, paginated (default 50/page, order defaults to "desc").
    events, total, last_modified = service.get_group_events_page(
        group_key, keyword, uid, page, per_page, order, background_tasks,
        source=source)

    return build_list_response(response, events, Event, last_modified,
                               fields, if_modified_since,
                               total=total, page=page, per_page=per_page)


@app.get("/summary/events", response_model=EventsSummary,
         operation_id="summary_events",
         summary="Get yearly event summary with group highlights and activity heatmap")
async def read_events_summary(
    response: Response,
    background_tasks: BackgroundTasks,
    if_modified_since: str = Header(None)
):
    events, groups, from_year, to_year, last_modified = \
        service.get_full_history(background_tasks)
    group_by_key = {g.key: g for g in groups}

    headers = {"Cache-Control": LIST_CACHE_CONTROL}
    if last_modified is not None:
        headers["Last-Modified"] = format_last_modified(last_modified)

    if is_not_modified(if_modified_since, last_modified):
        return Response(status_code=304, headers=headers)

    year_stats = {
        y: {"event_count": 0, "group_counts": {}}
        for y in range(from_year, to_year + 1)
    }
    heatmap_counts = {
        f"{y:04}-{m:02}": 0
        for y in range(from_year, to_year + 1) for m in range(1, 13)
    }

    for ev in events:
        year = int(ev.started_at[:4])
        period = ev.started_at[:7]
        if period in heatmap_counts:
            heatmap_counts[period] += 1
        if year not in year_stats:
            continue
        stats = year_stats[year]
        stats["event_count"] += 1
        if ev.group_key and ev.group_key in group_by_key:
            stats["group_counts"][ev.group_key] = \
                stats["group_counts"].get(ev.group_key, 0) + 1

    years = []
    for year in range(from_year, to_year + 1):
        stats = year_stats[year]
        sorted_keys = sorted(stats["group_counts"].items(),
                             key=lambda kv: kv[1], reverse=True)
        group_activities = [
            GroupActivity(
                key=key,
                name=group_by_key[key].title,
                image_url=group_by_key[key].image_url,
                url=group_by_key[key].url,
                event_count=count
            )
            for key, count in sorted_keys
        ]
        years.append(YearSummary(year=year, event_count=stats["event_count"],
                                 groups=group_activities))

    heatmap = [HeatmapBucket(period=p, count=c)
              for p, c in sorted(heatmap_counts.items())]

    summary = EventsSummary(from_year=from_year, to_year=to_year,
                            granularity="month", years=years, heatmap=heatmap)

    for key, value in headers.items():
        response.headers[key] = value
    return summary


def build_year_counts_by_group(events: List) -> dict:
    """Bucket events by group/year in one pass (see read_groups_summary())."""
    counts_by_group = {}
    for ev in events:
        if not ev.group_key:
            continue
        year = int(ev.started_at[:4])
        counts = counts_by_group.setdefault(ev.group_key, {})
        counts[year] = counts.get(year, 0) + 1
    return counts_by_group


def build_group_summary_from_counts(group: Group, counts: dict, to_year: int) -> GroupSummary:
    """years is trimmed to start_year..to_year (earlier years are always zero)."""
    start_year = min(counts) if counts else None
    years = [GroupYearlyActivity(year=y, event_count=counts.get(y, 0))
            for y in range(start_year, to_year + 1)] if start_year is not None else []

    return GroupSummary(key=group.key, name=group.title, image_url=group.image_url,
                        url=group.url, start_year=start_year, years=years)


def build_group_summary(group: Group, events: List, to_year: int) -> GroupSummary:
    """Aggregate one group's yearly event counts out of a full-history events list."""
    counts = {}
    for ev in events:
        if ev.group_key != group.key:
            continue
        year = int(ev.started_at[:4])
        counts[year] = counts.get(year, 0) + 1
    return build_group_summary_from_counts(group, counts, to_year)


@app.get("/summary/groups", response_model=GroupsSummary,
         operation_id="summary_groups",
         summary="Get per-group activity summary (start year and yearly event counts)")
async def read_groups_summary(
    response: Response,
    background_tasks: BackgroundTasks,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    events, groups, from_year, to_year, last_modified = \
        service.get_full_history(background_tasks)

    headers = {"Cache-Control": LIST_CACHE_CONTROL}
    if last_modified is not None:
        headers["Last-Modified"] = format_last_modified(last_modified)

    if is_not_modified(if_modified_since, last_modified):
        return Response(status_code=304, headers=headers)

    counts_by_group = build_year_counts_by_group(events)
    group_summaries = [
        build_group_summary_from_counts(group, counts_by_group.get(group.key, {}), to_year)
        for group in groups
    ]
    group_summaries.sort(
        key=lambda g: (g.start_year is None, g.start_year or 0, g.name))

    filtered = filter_model_fields(group_summaries, GroupSummary, fields)
    if filtered is None:
        for key, value in headers.items():
            response.headers[key] = value
        return GroupsSummary(from_year=from_year, to_year=to_year, groups=group_summaries)

    return JSONResponse(
        content={"from_year": from_year, "to_year": to_year, "groups": filtered},
        headers=headers)


@app.get("/summary/groups/{group_key}", response_model=GroupSummary,
         operation_id="summary_group",
         summary="Get a single group's activity summary (start year and yearly event counts)")
async def read_group_summary(
    response: Response,
    background_tasks: BackgroundTasks,
    group_key: str,
    fields: str = None,
    if_modified_since: str = Header(None)
):
    events, groups, from_year, to_year, last_modified = \
        service.get_full_history(background_tasks)

    group = next((g for g in groups if g.key == group_key), None)
    if group is None:
        raise HTTPException(status_code=404,
                            detail=f"Group '{group_key}' not found")

    headers = {"Cache-Control": LIST_CACHE_CONTROL}
    if last_modified is not None:
        headers["Last-Modified"] = format_last_modified(last_modified)

    if is_not_modified(if_modified_since, last_modified):
        return Response(status_code=304, headers=headers)

    group_summary = build_group_summary(group, events, to_year)

    filtered = filter_model_fields([group_summary], GroupSummary, fields)
    if filtered is None:
        for key, value in headers.items():
            response.headers[key] = value
        return group_summary

    return JSONResponse(content=filtered[0], headers=headers)


def verify_refresh_token(x_refresh_token: str = Header(None)):
    """Auth guard for the admin refresh endpoints (POST /admin/events/refresh,
    POST /admin/archive/refresh). Fails closed (503) if no secret is
    configured, so the endpoint can never be reached by matching an empty
    token, and uses a constant-time comparison to avoid timing attacks."""
    if not service.events_refresh_token:
        raise HTTPException(status_code=503,
                            detail="Refresh endpoint is not configured")
    if not x_refresh_token or not hmac.compare_digest(
        x_refresh_token, service.events_refresh_token
    ):
        raise HTTPException(status_code=401,
                            detail="Invalid or missing refresh token")


def try_acquire_refresh_lock() -> bool:
    """Process-local minimum-interval lock, acquired before the upstream
    fetch so concurrent calls within the window are also rejected."""
    lock_key = "events-refresh-lock"
    if service.cache.get(lock_key) is not None:
        return False
    service.cache.set(lock_key, "1", ex=service.events_refresh_min_interval)
    return True


@app.post("/admin/events/refresh", response_model=List[Event],
         operation_id="refresh_events",
         summary="Force-refresh recent events, bypassing cache",
         include_in_schema=False)
async def refresh_events(
    response: Response,
    _: None = Depends(verify_refresh_token)
):
    if not try_acquire_refresh_lock():
        raise HTTPException(status_code=429,
                            detail="Refresh already performed recently")

    days = service.config["recent_days"] if "recent_days" in service.config else 90
    now = datetime.now(JST)
    dt_from = now - timedelta(days=days)
    dt_to = now + timedelta(days=days)
    ym = year_month_range(dt_from.year, dt_from.month, dt_to.year, dt_to.month)

    params = service.normalize_event_params(
        {"ym": ym, "keyword": None, "uid": None})
    events, last_modified = service.request_events(params, force_refresh=True)

    service.cache.set(params, Event.to_json(events), last_modified=last_modified,
                      ex=3600*72)  # 72 hours, matches GET /events' outer cache TTL

    response.headers["Cache-Control"] = "no-store"
    if last_modified is not None:
        response.headers["Last-Modified"] = format_last_modified(last_modified)
    return events


def try_acquire_archive_refresh_lock() -> bool:
    """Process-local minimum-interval lock, mirroring
    try_acquire_refresh_lock() but keyed separately so archive refreshes
    and event refreshes don't share a rate limit."""
    lock_key = "archive-refresh-lock"
    if service.cache.get(lock_key) is not None:
        return False
    service.cache.set(lock_key, "1", ex=service.events_refresh_min_interval)
    return True


@app.post("/admin/archive/refresh",
         operation_id="refresh_archive_indexes",
         summary="Force-refresh archive index data, bypassing the in-memory cache",
         include_in_schema=False)
async def refresh_archive(
    response: Response,
    _: None = Depends(verify_refresh_token)
):
    if not try_acquire_archive_refresh_lock():
        raise HTTPException(status_code=429,
                            detail="Refresh already performed recently")

    results = service.refresh_archive_indexes()

    response.headers["Cache-Control"] = "no-store"
    return {"results": results}


mcp = FastApiMCP(app, include_operations=[
    "list_events",
    "list_events_today",
    "list_events_this_week",
    "list_events_next_week",
    "list_events_upcoming",
    "list_events_by_year",
    "list_events_by_month",
    "list_events_by_day",
    "list_events_by_range",
    "get_event",
    "list_groups",
    "get_group",
    "list_group_events",
])


@app.api_route("/mcp", methods=["GET", "POST", "DELETE"],
               include_in_schema=False)
async def mcp_endpoint(request: Request):
    """Stateless variant of mcp.mount_http(), which keeps sessions in memory:
    on Lambda the next request of a session may reach another process. No
    tool needs a session, so each request gets its own server instead."""
    if request.method != "POST":
        # GET opens a stream for server-initiated messages and DELETE ends a
        # session. We have neither, and the MCP spec defines 405 for that.
        return JSONResponse(status_code=405, headers={"Allow": "POST"},
                            content={"detail": "Method Not Allowed"})

    status_code = 500
    headers = {}
    body = b""

    async def send(message):
        nonlocal status_code, headers, body
        if message["type"] == "http.response.start":
            status_code = message["status"]
            headers = {name.decode("latin-1"): value.decode("latin-1")
                       for name, value in message.get("headers", [])}
        elif message["type"] == "http.response.body":
            body += message.get("body", b"")

    manager = StreamableHTTPSessionManager(app=mcp.server, json_response=True,
                                           stateless=True)
    async with manager.run():
        await manager.handle_request(request.scope, request.receive, send)
    return Response(content=body, status_code=status_code, headers=headers)
