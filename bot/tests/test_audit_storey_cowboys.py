"""Storey/Cowboys audit check endpoints.

Production 2026-12-15: GET /guilds/{id}/members/@me is a 400
("@me is not snowflake"). The bot user comes from /users/@me first.
"""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..",
                                "tools"))

import audit_storey_cowboys as audit  # noqa: E402

G = audit.GUILD_ID
BOT = "111111111111111111"


class AuditStoreyEndpointsTest(unittest.TestCase):
    def test_bot_member_uses_snowflake_from_users_me(self):
        paths = []

        def fake_get(path):
            paths.append(path)
            if path == f"/guilds/{G}":
                return {"name": "GGA"}
            if path == f"/guilds/{G}/roles":
                return [{"id": G, "name": "@everyone", "permissions": "0"}]
            if path == "/users/@me":
                return {"id": BOT, "username": "bot"}
            if path == f"/guilds/{G}/members/{BOT}":
                return {"roles": []}
            if path.startswith(f"/guilds/{G}/members?"):
                return []
            if path == f"/guilds/{G}/channels":
                return []
            if "/audit-logs?" in path:
                return {"audit_log_entries": [], "users": []}
            raise AssertionError(f"unexpected path {path}")

        old_get, old_db = audit.api_get, audit.db_storey_ids
        audit.api_get, audit.db_storey_ids = fake_get, lambda: set()
        try:
            with redirect_stdout(io.StringIO()):
                audit.main()
        finally:
            audit.api_get, audit.db_storey_ids = old_get, old_db

        self.assertIn("/users/@me", paths)
        self.assertIn(f"/guilds/{G}/members/{BOT}", paths)
        self.assertFalse(any("members/@me" in p for p in paths))
        # Documented pagination: members limit<=1000 + after cursor,
        # audit logs limit<=100 + action_type (before only on page 2+).
        self.assertIn(f"/guilds/{G}/members?limit=1000&after=0", paths)
        audit_paths = [p for p in paths if "/audit-logs?" in p]
        self.assertEqual(len(audit_paths), len(audit.ACTIONS))
        self.assertTrue(all("limit=100" in p for p in audit_paths))


if __name__ == "__main__":
    unittest.main()
