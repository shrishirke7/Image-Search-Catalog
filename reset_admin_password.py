import getpass
import os

import psycopg
from werkzeug.security import generate_password_hash


def main():
    username = getpass.getpass("Administrator username: ").strip()
    password = getpass.getpass("New password (hidden): ")
    confirmation = getpass.getpass("Confirm new password (hidden): ")
    if len(password) < 8 or len(password) > 1024:
        raise SystemExit("Password must be between 8 and 1024 characters.")
    if password != confirmation:
        raise SystemExit("Passwords do not match.")

    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=8) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE users
                SET password_hash = %s, auth_version = auth_version + 1, updated_at = now()
                WHERE lower(username) = lower(%s) AND role = 'Administrator' AND enabled = true
                RETURNING username
                """,
                (generate_password_hash(password), username),
            )
            row = cur.fetchone()
            if not row:
                raise SystemExit("Enabled Administrator account not found.")
        conn.commit()
    print(f"Password reset complete for administrator '{row[0]}'.")


if __name__ == "__main__":
    main()
