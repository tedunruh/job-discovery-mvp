"""Hand Workday over to its own job on Render (SC-106). Run once, after GitHub stops asking Workday and before the
Render job's first real run.

    python scripts/workday_switch.py           # what it would do
    python scripts/workday_switch.py --write   # do it

Boards unread for weeks would otherwise alert everyone to every role posted since. This marks each board so its next
read lists what is there without alerting, and lifts the pause GitHub's refusals left behind."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def main(argv=None):
    from dotenv import load_dotenv

    from db.db import get_conn, quiet_next_workday_read

    write = "--write" in (sys.argv[1:] if argv is None else argv)
    load_dotenv(os.path.join(ROOT, ".env.local"))
    conn = get_conn()
    try:
        discovered, core = quiet_next_workday_read(conn)
        print(f"{discovered} discovered and {core} core Workday board(s) will list their next read without alerts; "
              f"the Workday pause is lifted.")
        if write:
            conn.commit()
            print("done")
        else:
            conn.rollback()
            print("nothing changed (add --write)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
