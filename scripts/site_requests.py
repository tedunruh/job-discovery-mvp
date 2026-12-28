"""How often each job site was asked, and how often it refused (SC-100). Read-only.

    python scripts/site_requests.py          # the last 24 hours
    python scripts/site_requests.py 6        # the last 6 hours
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

COLUMNS = (("site", "ats"), ("runs", "runs"), ("paused", "paused"), ("stopped", "partway"), ("requests", "requests"),
           ("429", "refused_429"), ("403", "refused_403"), ("retries", "retries"), ("boards", "boards_asked"),
           ("skipped", "boards_skipped"))


def table(runs, without, rows, hours):
    lines = [f"Last {hours}h: {runs} collector run(s), {without} with no counts saved."]
    if rows:
        cells = [[head for head, _ in COLUMNS]] + [[str(r[key]) for _, key in COLUMNS] for r in rows]
        widths = [max(len(row[i]) for row in cells) for i in range(len(COLUMNS))]
        for row in cells:
            lines.append("  ".join(v.ljust(w) if i == 0 else v.rjust(w) for i, (v, w) in enumerate(zip(row, widths))))
        lines.append("paused: runs that did not ask the site at all. stopped: runs cut off partway by refusals.")
    return "\n".join(lines)


def main(argv):
    from dotenv import load_dotenv

    from db.db import get_conn, get_requests_by_site

    load_dotenv(os.path.join(ROOT, ".env.local"))
    hours = int(argv[0]) if argv else 24
    conn = get_conn()
    try:
        conn.set_session(readonly=True)
        print(table(*get_requests_by_site(conn, hours), hours=hours))
    finally:
        conn.close()


if __name__ == "__main__":
    main(sys.argv[1:])
