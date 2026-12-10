"""Tests for the Golf+ verification client (src/golfplus.py).

Fixtures are minimal excerpts of the real responses saved under
~/workspace/golfplus-endpoints/ (alum.json, ranks.json), verified live
2026-12-02.
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import aiohttp

from src import golfplus


# Real shape, trimmed: search-by-gp-username?startsWith=Alum
SEARCH_ALUM = {
    "users": [
        {"userId": 1694338, "username": "Alumach", "discriminator": "4923"},
        {"userId": 1341525, "username": "Alumec", "discriminator": "8204"},
        {"userId": 987654, "username": "Alumah00", "discriminator": "1111"},
    ]
}

# Real shape, trimmed: round-stats-with-ranks?difficulty=pro&userId=1341525
RANKS_ALUMEC = {"userId": 1341525, "difficulty": "pro", "handicap": -5.9,
                "tournamentHandicap": -4.85}


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return self._payload


class FakeSession:
    """Routes by URL substring; a route value of Exception is raised."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        for needle, result in self.routes:
            if needle in url:
                if isinstance(result, Exception):
                    raise result
                return FakeResponse(result)
        return FakeResponse({}, status=404)


def session_for(search_payload, handicap_payload=-5.9):
    routes = [("search-by-gp-username", search_payload)]
    if isinstance(handicap_payload, Exception):
        routes.append(("round-stats-with-ranks", handicap_payload))
    else:
        routes.append(("round-stats-with-ranks",
                       {"handicap": handicap_payload}))
    return FakeSession(routes)


class TestExactMatches(unittest.TestCase):
    def test_keeps_only_exact(self):
        found = golfplus.exact_matches(SEARCH_ALUM["users"], "Alumec")
        self.assertEqual([u["userId"] for u in found], [1341525])

    def test_case_insensitive(self):
        found = golfplus.exact_matches(SEARCH_ALUM["users"], "alumec")
        self.assertEqual(len(found), 1)

    def test_prefix_is_not_a_match(self):
        self.assertEqual(golfplus.exact_matches(SEARCH_ALUM["users"], "Alum"), [])

    def test_empty_name(self):
        self.assertEqual(golfplus.exact_matches(SEARCH_ALUM["users"], "  "), [])

    def test_none_users(self):
        self.assertEqual(golfplus.exact_matches(None, "Alumec"), [])


class TestDisplayHandicap(unittest.TestCase):
    def test_plus_handicap(self):
        self.assertEqual(golfplus.display_handicap(-5.9), "+5.9")

    def test_scratch(self):
        self.assertEqual(golfplus.display_handicap(0), "0")

    def test_regular(self):
        self.assertEqual(golfplus.display_handicap(3.2), "3.2")

    def test_missing(self):
        self.assertEqual(golfplus.display_handicap(None), "—")


class FakeImageContent:
    def __init__(self, data):
        self._data = data

    async def iter_chunked(self, n):
        yield self._data


class FakeImageResponse:
    def __init__(self, data, status=200):
        self.status = status
        self.content = FakeImageContent(data)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeImageSession:
    def __init__(self, response):
        self._response = response

    def get(self, url, headers=None, timeout=None):
        return self._response


class TestDownloadProfileImage(unittest.IsolatedAsyncioTestCase):
    # 1x1 PNG bytes.
    PNG = bytes.fromhex(
        "89504e470d0a1a0a0000000d494844520000000100000001080200"
        "0000907753de0000000c4944415478da6360000000020001e221"
        "bc330000000049454e44ae426082")

    async def test_png_downloaded(self):
        session = FakeImageSession(FakeImageResponse(self.PNG))
        result = await golfplus.download_profile_image(
            session, "https://example.invalid/avatar.png")
        self.assertEqual(result, (self.PNG, "image/png"))

    async def test_jpeg_sniffed_from_bytes(self):
        data = b"\xff\xd8\xff\xe0" + b"\x00" * 100
        session = FakeImageSession(FakeImageResponse(data))
        result = await golfplus.download_profile_image(
            session, "https://example.invalid/avatar.jpg")
        self.assertEqual(result, (data, "image/jpeg"))

    async def test_non_image_is_none(self):
        session = FakeImageSession(
            FakeImageResponse(b"this is not an image"))
        self.assertIsNone(await golfplus.download_profile_image(
            session, "https://example.invalid/avatar.png"))

    async def test_non_200_is_none(self):
        session = FakeImageSession(
            FakeImageResponse(self.PNG, status=404))
        self.assertIsNone(await golfplus.download_profile_image(
            session, "https://example.invalid/avatar.png"))

    async def test_over_cap_is_none(self):
        data = b"\x89PNG\r\n\x1a\n" + b"\x00" * (5 * 1024 * 1024)
        session = FakeImageSession(FakeImageResponse(data))
        self.assertIsNone(await golfplus.download_profile_image(
            session, "https://example.invalid/avatar.png"))


class TestVerifyUsername(unittest.IsolatedAsyncioTestCase):
    async def test_happy_path(self):
        session = session_for(SEARCH_ALUM)
        result = await golfplus.verify_username(session, "Alumec")
        self.assertEqual(result.status, golfplus.OK)
        self.assertEqual(result.user["userId"], 1341525)
        self.assertEqual(result.handicap, -5.9)
        self.assertTrue(any("search-by-gp-username" in c for c in session.calls))
        self.assertTrue(any("round-stats-with-ranks" in c for c in session.calls))

    async def test_not_found(self):
        session = session_for({"users": []})
        result = await golfplus.verify_username(session, "NobodyHere")
        self.assertEqual(result.status, golfplus.NOT_FOUND)
        self.assertIsNone(result.user)
        # No handicap call when nobody matched.
        self.assertFalse(any("round-stats" in c for c in session.calls))

    async def test_ambiguous_same_name_twice(self):
        dupes = {"users": [
            {"userId": 1, "username": "Alumec", "discriminator": "1111"},
            {"userId": 2, "username": "Alumec", "discriminator": "2222"},
        ]}
        result = await golfplus.verify_username(session_for(dupes), "Alumec")
        self.assertEqual(result.status, golfplus.AMBIGUOUS)

    async def test_search_failure_is_unavailable(self):
        session = session_for(aiohttp.ClientError("boom"))
        result = await golfplus.verify_username(session, "Alumec")
        self.assertEqual(result.status, golfplus.UNAVAILABLE)

    async def test_handicap_failure_is_unavailable(self):
        session = session_for(SEARCH_ALUM, aiohttp.ClientError("boom"))
        result = await golfplus.verify_username(session, "Alumec")
        self.assertEqual(result.status, golfplus.UNAVAILABLE)

    async def test_missing_handicap_field_is_still_ok(self):
        session = session_for(SEARCH_ALUM, None)
        result = await golfplus.verify_username(session, "Alumec")
        self.assertEqual(result.status, golfplus.OK)
        self.assertIsNone(result.handicap)

    async def test_empty_name(self):
        session = session_for(SEARCH_ALUM)
        result = await golfplus.verify_username(session, "   ")
        self.assertEqual(result.status, golfplus.NOT_FOUND)
        self.assertEqual(session.calls, [])

    async def test_fixtures_match_saved_evidence(self):
        """The trimmed fixtures above really are the saved live responses."""
        evidence = os.path.join(os.path.dirname(__file__), "..", "..", "..",
                                "golfplus-endpoints")
        if not os.path.exists(evidence):
            self.skipTest("evidence folder not present in this checkout")
        with open(os.path.join(evidence, "alum.json")) as f:
            alum = json.load(f)
        names = [u["username"] for u in alum["users"]]
        self.assertIn("Alumec", names)
        with open(os.path.join(evidence, "ranks.json")) as f:
            ranks = json.load(f)
        self.assertEqual(ranks["handicap"], -5.9)


class TestFetchProfileImageUrl(unittest.IsolatedAsyncioTestCase):
    """profileImageUrl (Cayden, 2026-12-09): the player's Golf+ avatar
    photo, used as the likeness reference for their portrait. Exact
    match only; the URL is signed/expiring — the caller downloads +
    stores a copy, never hotlinks it."""

    AVATAR_URL = ("https://scontent-ord5-2.oculuscdn.com/v/t64.5771-25/"
                  "908839740_1843806830287403_2481990230962627606_n.png")

    def _search(self, users):
        return session_for({"users": users})

    async def test_exact_match_with_avatar(self):
        session = self._search([
            {"userId": 1694338, "username": "Alumach",
             "discriminator": "4923"},
            {"userId": 1341525, "username": "Alumec",
             "discriminator": "8204",
             "profileImageUrl": self.AVATAR_URL},
        ])
        url = await golfplus.fetch_profile_image_url(session, "Alumec")
        self.assertEqual(url, self.AVATAR_URL)

    async def test_exact_match_without_avatar_is_none(self):
        session = self._search([
            {"userId": 1341525, "username": "Alumec",
             "discriminator": "8204"},
        ])
        url = await golfplus.fetch_profile_image_url(session, "Alumec")
        self.assertIsNone(url)

    async def test_no_exact_match_is_none(self):
        # A prefix match on someone else's avatar is not this player.
        session = self._search([
            {"userId": 1694338, "username": "Alumach",
             "discriminator": "4923",
             "profileImageUrl": self.AVATAR_URL},
        ])
        url = await golfplus.fetch_profile_image_url(session, "Alumec")
        self.assertIsNone(url)

    async def test_ambiguous_is_none(self):
        session = self._search([
            {"userId": 1, "username": "Alumec",
             "profileImageUrl": self.AVATAR_URL},
            {"userId": 2, "username": "Alumec",
             "profileImageUrl": self.AVATAR_URL},
        ])
        url = await golfplus.fetch_profile_image_url(session, "Alumec")
        self.assertIsNone(url)

    async def test_search_failure_is_none(self):
        session = session_for(aiohttp.ClientError("boom"))
        url = await golfplus.fetch_profile_image_url(session, "Alumec")
        self.assertIsNone(url)

    async def test_empty_name_is_none(self):
        session = self._search([])
        url = await golfplus.fetch_profile_image_url(session, "   ")
        self.assertIsNone(url)
        self.assertEqual(session.calls, [])


if __name__ == "__main__":
    unittest.main()
