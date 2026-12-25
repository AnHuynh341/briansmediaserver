#!/usr/bin/env python3

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from settings import TZ as LOCAL_TZ, load_env, required, site_host

GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"


def iso_utc(stamp):
    return stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def graphql(query, variables):
    token = required(
        "CLOUDFLARE_ANALYTICS_TOKEN"
    )

    payload = json.dumps(
        {
            "query": query,
            "variables": variables,
        }
    ).encode("utf-8")

    request = Request(
        GRAPHQL_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization":
                f"Bearer {token}",

            "Content-Type":
                "application/json",

            "Accept":
                "application/json",
        },
    )

    try:
        with urlopen(
            request,
            timeout=15,
        ) as response:

            result = json.load(
                response
            )

    except HTTPError as exc:
        body = exc.read().decode(
            "utf-8",
            errors="replace",
        )

        raise RuntimeError(
            "Cloudflare GraphQL "
            f"HTTP {exc.code}: {body}"
        ) from exc

    except URLError as exc:
        raise RuntimeError(
            "Cloudflare GraphQL "
            f"connection failed: {exc}"
        ) from exc

    if result.get("errors"):
        raise RuntimeError(
            "Cloudflare GraphQL error: "
            + json.dumps(
                result["errors"]
            )
        )

    return result


# ============================================================
# GRAPHQL QUERIES
#
# Visits are queried both with and without bot filtering so the
# dashboard can switch between them without another API call.
#
# Page-load performance intentionally has NO bot filter so the
# headless Chromium probes can still contribute performance
# samples.
# ============================================================

SUMMARY_QUERY = """
query W41ITSummary(
  $accountTag: String!
  $start: Time!
  $end: Time!
  $host: String!
) {
  viewer {
    accounts(
      filter: {
        accountTag: $accountTag
      }
    ) {

      pageloadAll:
        rumPageloadEventsAdaptiveGroups(
          limit: 100
          filter: {
            datetime_geq: $start
            datetime_lt: $end
            requestHost: $host
          }
        ) {
          sum {
            visits
          }
        }

      pageloadWithoutBots:
        rumPageloadEventsAdaptiveGroups(
          limit: 100
          filter: {
            datetime_geq: $start
            datetime_lt: $end
            requestHost: $host
            bot: 0
          }
        ) {
          sum {
            visits
          }
        }

      performance:
        rumPerformanceEventsAdaptiveGroups(
          limit: 100
          filter: {
            datetime_geq: $start
            datetime_lt: $end
            requestHost: $host
          }
        ) {
          avg {
            pageLoadTime
          }
        }

    }
  }
}
"""


HOURLY_QUERY = """
query W41ITHourly(
  $accountTag: String!
  $start: Time!
  $end: Time!
  $host: String!
) {
  viewer {
    accounts(
      filter: {
        accountTag: $accountTag
      }
    ) {

      pageloadAll:
        rumPageloadEventsAdaptiveGroups(
          limit: 1000
          orderBy: [datetimeHour_ASC]
          filter: {
            datetime_geq: $start
            datetime_lt: $end
            requestHost: $host
          }
        ) {
          dimensions {
            datetimeHour
          }

          sum {
            visits
          }
        }

      pageloadWithoutBots:
        rumPageloadEventsAdaptiveGroups(
          limit: 1000
          orderBy: [datetimeHour_ASC]
          filter: {
            datetime_geq: $start
            datetime_lt: $end
            requestHost: $host
            bot: 0
          }
        ) {
          dimensions {
            datetimeHour
          }

          sum {
            visits
          }
        }

      performance:
        rumPerformanceEventsAdaptiveGroups(
          limit: 1000
          orderBy: [datetimeHour_ASC]
          filter: {
            datetime_geq: $start
            datetime_lt: $end
            requestHost: $host
          }
        ) {
          dimensions {
            datetimeHour
          }

          avg {
            pageLoadTime
          }
        }

    }
  }
}
"""


# ============================================================
# Cloudflare RUM reports pageLoadTime in microseconds.
def ms(group):
    raw = (group.get("avg") or {}).get("pageLoadTime")
    return round(float(raw) / 1000) if raw is not None else None


def visits(group):
    return int((group.get("sum") or {}).get("visits") or 0)


def query_window(query, start, end):
    result = graphql(query, {
        "accountTag": required("CLOUDFLARE_ACCOUNT_ID"),
        "host": site_host(),
        "start": iso_utc(start),
        "end": iso_utc(end),
    })
    accounts = result["data"]["viewer"]["accounts"]
    if not accounts:
        raise RuntimeError("Cloudflare returned no account data")
    account = accounts[0]
    if any(not isinstance(account.get(k), list)
           for k in ("pageloadAll", "pageloadWithoutBots", "performance")):
        raise RuntimeError("Cloudflare returned incomplete RUM data")
    return account


def today(now):
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if iso_utc(now) == iso_utc(start):
        return {"visits": 0, "visitsWithoutBots": 0, "pageLoad": None}
    data = query_window(SUMMARY_QUERY, start, now)
    loads = [ms(row) for row in data["performance"] if ms(row) is not None]
    return {
        "visits": sum(map(visits, data["pageloadAll"])),
        "visitsWithoutBots": sum(map(visits, data["pageloadWithoutBots"])),
        "pageLoad": round(sum(loads) / len(loads)) if loads else None,
    }


def hourly(now):
    hour = now.replace(minute=0, second=0, microsecond=0)
    hours = [hour - timedelta(hours=offset) for offset in range(23, -1, -1)]
    labels = [h.strftime("%H:%M") for h in hours]
    data = query_window(HOURLY_QUERY, hours[0], now)

    def series(group, extract, default):
        by_hour = {}
        for row in data[group]:
            stamp = row["dimensions"]["datetimeHour"].replace("Z", "+00:00")
            by_hour[datetime.fromisoformat(stamp).astimezone(LOCAL_TZ)] = extract(row)
        return [by_hour.get(h, default) for h in hours]

    return {
        "visits": {
            "labels": labels,
            "values": series("pageloadAll", visits, 0),
            "withoutBots": series("pageloadWithoutBots", visits, 0),
        },
        "pageLoad": {"labels": labels, "values": series("performance", ms, None)},
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dashboard-json", action="store_true")
    args = parser.parse_args()
    load_env()
    now = datetime.now(LOCAL_TZ)
    summary = today(now)
    if args.dashboard_json:
        print(json.dumps({"generated": now.isoformat(), "host": site_host(),
                          "summary": summary, **hourly(now)}))
    else:
        print(f"host={site_host()}")
        print(f"visits={summary['visits']}")
        timing = summary["pageLoad"]
        print(f"page_load_ms={timing if timing is not None else 'Unknown'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Web analytics error: {exc}", file=sys.stderr)
        sys.exit(1)
