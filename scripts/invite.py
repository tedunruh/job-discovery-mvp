"""Who can sign in to Scout (SC-84). An account is the invite: an address with an account that has not been removed
gets a sign-in link; anyone else gets the same page and no link. Until the admin view (SC-87) this is how Ted invites
and removes people; the admin view will call the same functions in db/db.py.

    python scripts/invite.py list              # every account: when added, last sign-in, removed or not
    python scripts/invite.py add <email>       # give an address access (prints its new alert topic, once)
    python scripts/invite.py remove <email>    # take access away: no links, sessions ended, no alerts; data kept
    python scripts/invite.py restore <email>   # give a removed address its access back, data intact

Uses DATABASE_URL from .env.local. Each command is one short transaction.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env.local")

from db.db import get_conn, invite_user, list_invites, remove_user, restore_user  # noqa: E402


def _when(ts):
    return ts.strftime("%Y-%m-%d") if ts else "-"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["list", "add", "remove", "restore"])
    parser.add_argument("email", nargs="?")
    args = parser.parse_args(argv)
    if args.command != "list" and not args.email:
        parser.error(f"{args.command} needs an email")

    conn = get_conn()
    try:
        if args.command == "list":
            rows = list_invites(conn)
            print(f"{'id':>4}  {'email':<40} {'added':<11} {'last sign-in':<13} access")
            for r in rows:
                access = f"removed {_when(r['revoked_at'])}" if r["revoked_at"] else "yes"
                print(f"{r['id']:>4}  {r['email']:<40} {_when(r['created_at']):<11} {_when(r['last_sign_in']):<13} {access}")
            return 0
        if args.command == "add":
            outcome, user_id = invite_user(conn, args.email)
            conn.commit()
            if outcome == "added":
                with conn.cursor() as cur:
                    cur.execute("SELECT ntfy_topic FROM users WHERE id = %s", (user_id,))
                    topic = cur.fetchone()[0]
                print(f"Invited (user {user_id}). They can ask for a sign-in link now.")
                print(f"Their alert topic, to send them privately: {topic}")
            elif outcome == "exists":
                print(f"Already invited (user {user_id}). Nothing changed.")
            else:
                print(f"This address was removed (user {user_id}). Nothing changed; use restore to bring it back.")
                return 1
            return 0
        if args.command == "remove":
            user_id = remove_user(conn, args.email)
            conn.commit()
            if user_id is None:
                print("No account with that address. Nothing changed.")
                return 1
            print(f"Removed (user {user_id}): no new links, signed out everywhere, no alerts. Their data is kept.")
            return 0
        user_id = restore_user(conn, args.email)
        conn.commit()
        if user_id is None:
            print("No account with that address. Nothing changed.")
            return 1
        print(f"Restored (user {user_id}). They can ask for a sign-in link again; their data is as they left it.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
