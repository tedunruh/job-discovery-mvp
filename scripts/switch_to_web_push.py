"""Move testers from ntfy to alerts inside Scout (SC-94). Each step shows what it would do; --send / --write does it.

    python scripts/switch_to_web_push.py note --until "Jan 11"           # who would get the note, and its words
    python scripts/switch_to_web_push.py note --until "Jan 11" --send    # send it once, by ntfy
    python scripts/switch_to_web_push.py off                             # whose ntfy would be switched off
    python scripts/switch_to_web_push.py off --write                     # switch it off, after the week
    python scripts/switch_to_web_push.py on --write                      # undo: ntfy back on

The owner is left out of all three: their own channel stays on ntfy. Channel names and addresses are never printed."""
import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

TITLE = "Alerts are moving into Scout"


def note_text(until):
    return (f"For the next week you'll get each alert twice. To keep them after {until}, open Scout, go to Settings "
            f"and turn on alerts. Then you can delete ntfy.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Move testers from ntfy to alerts inside Scout.")
    parser.add_argument("step", choices=("note", "off", "on"))
    parser.add_argument("--until", help="the day ntfy stops, as people would say it (note only)")
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    if args.step == "note" and not args.until:
        parser.error("note needs --until")

    from dotenv import load_dotenv

    import config
    from db.db import get_conn, get_testers_for_switch, set_ntfy_off
    from scheduler.notify import _post

    load_dotenv(os.path.join(ROOT, ".env.local"))
    conn = get_conn()
    try:
        testers = get_testers_for_switch(conn)
        on_ntfy = [t for t in testers if not t["ntfy_off"]]
        if args.step == "note":
            print(f"{len(on_ntfy)} tester(s) would get: {TITLE} - {note_text(args.until)}")
            if args.send:
                sent = sum(_post({"topic": t["ntfy_topic"], "title": TITLE, "message": note_text(args.until),
                                  "priority": 3, "click": f"{config.BASE_URL}/?settings=1"}, "Switch note") for t in on_ntfy)
                print(f"sent {sent} of {len(on_ntfy)}")
        else:
            off = args.step == "off"
            # Only someone with alerts on in Scout is switched off: anyone else would stop hearing from it at all.
            chosen = [t for t in testers if t["ntfy_off"] != off and (t["devices"] or not off)]
            kept = sum(1 for t in testers if not t["ntfy_off"] and not t["devices"]) if off else 0
            print(f"{len(chosen)} tester(s) would have ntfy switched {'off' if off else 'back on'}"
                  + (f"; {kept} stay on ntfy because they have not turned on alerts in Scout" if kept else ""))
            if args.write:
                set_ntfy_off(conn, [t["id"] for t in chosen], off)
                conn.commit()
                print("done")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
