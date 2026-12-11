"""API tests for server-side portrait automation (Cayden, 2026-12-09).

When a player uploads a card photo or sets their Golf+ avatar, the API
generates their dimpled golf-ball-head portrait in the background
(OpenAI image edit, likeness as input) and stores it in
db.generated_portraits; the card JSON gains avatar_url + portrait_status.

- Uses a FRESH temporary SQLite DB (db.init_db) — never the live bot file.
- Monkeypatches Discord helpers (via ApiTestCase) and the OpenAI call:
  no network, no Discord calls, no real key. OPENAI_API_KEY is removed
  from the environment in setUp unless a test sets a fake one.
- unittest only; run with: python -m pytest tests/ -q
"""
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from test_api import ApiTestCase, run, GUILD  # noqa: E402

import main  # noqa: E402
from src import cards, db  # noqa: E402

# Trimmed round-stats payload (real shape, Alumec, live 2026-12-09).
RANKS_PAYLOAD = {
    "userId": 1341525, "difficulty": "pro", "handicap": -4.687,
    "numBirdies": 3496, "numEagles": 280, "numAlbatrosses": 3,
    "numCondors": 0, "numHoleInOnes": 6, "numFairwaysHit": 4843,
    "numHolesWithFairwaysPlayed": 12824, "numGreensInRegulation": 9994,
    "numHolesPlayed": 17066, "strokesGained": 8.263,
    "strokesGainedOffTheTee": 0.396,
    "strokesGainedApproachTheGreen": 2.69,
    "strokesGainedAroundTheGreen": 0.287,
    "strokesGainedPutting": 4.891, "bestRoundScore": 57,
    "bestRoundCourse": "wolf creek", "longestDriveCourse": "canyons",
    "longestDriveHole": 17, "longestDriveDistance": 465.75048828125,
    "longestHoleOutCourse": "wolf creek", "longestHoleOutHole": 1,
    "longestHoleOutDistance": 206.41037768554696,
    "strokesGainedRanking": "1257th",
}


class PortraitsApiTestCase(ApiTestCase):
    """Server-generated trading-card portraits."""

    # 1x1 PNG bytes (also the fake "generated portrait").
    PHOTO_PNG = bytes.fromhex(
        "89504e470d0a1a0a0000000d494844520000000100000001080200"
        "0000907753de0000000c4944415478da6360000000020001e221"
        "bc330000000049454e44ae426082")

    def setUp(self):
        super().setUp()
        # No real key anywhere near these tests (this VM has none).
        self._orig_key = os.environ.pop("OPENAI_API_KEY", None)
        self.addCleanup(self._restore_key)
        # Base-portrait tests must not randomly mint Tier 3/4 pull
        # art, whose pending special correctly drives polling status.
        foil_patcher = mock.patch.object(
            cards, "roll_foil_tier", lambda *args, **kwargs: 0)
        foil_patcher.start()
        self.addCleanup(foil_patcher.stop)
        # By default the background scheduler is captured, not run:
        # tests assert scheduling happened, then drive the worker
        # directly so nothing depends on event-loop timing.
        self.scheduled = []
        self._orig_schedule = main._schedule_portrait_generation

        def fake_schedule(discord_id, *, force=False, **kw):
            if not kw.get("bonus"):  # pull art has its own tests
                self.scheduled.append((str(discord_id), force))
            return True

        main._schedule_portrait_generation = fake_schedule
        self.addCleanup(setattr, main, "_schedule_portrait_generation",
                        self._orig_schedule)
        self.generate_calls = []
        # Golf+ avatar fetch/download: None by default, so mint
        # never calls the real Golf+ API (see _ensure_golfplus_
        # likeness). Tests that need a Golf+ avatar override with
        # _fake_golfplus_avatar().
        self._orig_gp_url = main.fetch_golfplus_profile_image_url
        self._orig_gp_dl = main.download_golfplus_avatar

        async def _no_gp_url(username):
            return None

        async def _no_gp_dl(url):
            return None

        main.fetch_golfplus_profile_image_url = _no_gp_url
        main.download_golfplus_avatar = _no_gp_dl
        self.addCleanup(setattr, main,
                        "fetch_golfplus_profile_image_url",
                        self._orig_gp_url)
        self.addCleanup(setattr, main,
                        "download_golfplus_avatar", self._orig_gp_dl)
        # Portrait archive: a fresh temp dir per test, via the env
        # override (production derives it from the DB path).
        self._archive_dir = tempfile.mkdtemp(prefix="portrait-archive-")
        os.environ["PORTRAIT_ARCHIVE_DIR"] = self._archive_dir
        self.addCleanup(os.environ.pop, "PORTRAIT_ARCHIVE_DIR", None)
        self.addCleanup(shutil.rmtree, self._archive_dir, True)

    def _restore_key(self):
        if self._orig_key is None:
            os.environ.pop("OPENAI_API_KEY", None)
        else:
            os.environ["OPENAI_API_KEY"] = self._orig_key

    def _restore_real_scheduler(self):
        main._schedule_portrait_generation = self._orig_schedule

    def _set_fake_key(self, value="sk-test-fake"):
        os.environ["OPENAI_API_KEY"] = value
        self.addCleanup(os.environ.pop, "OPENAI_API_KEY", None)

    def _fake_generate(self, image=None, error=None):
        orig = main.generate_portrait_image

        async def fake(likeness, content_type, prompt, *,
                       api_key=None, model=None):
            self.generate_calls.append({
                "likeness": likeness, "content_type": content_type,
                "prompt": prompt, "api_key": api_key, "model": model})
            if error is not None:
                raise error
            return (image if image is not None else self.PHOTO_PNG,
                    "image/png")

        main.generate_portrait_image = fake
        self.addCleanup(setattr, main, "generate_portrait_image", orig)

    def _fake_golfplus_avatar(self):
        """A Golf+ avatar is available (fake URL + bytes)."""
        async def fake_url(username):
            return "https://example.invalid/avatar.png"

        async def fake_dl(u):
            return (self.PHOTO_PNG, "image/png")

        main.fetch_golfplus_profile_image_url = fake_url
        main.download_golfplus_avatar = fake_dl

    def _fake_generate_from_prompt(self, image=None, error=None):
        """Mock the prompt-only (feature-only) generator."""
        orig = main.generate_portrait_image_from_prompt
        self.generate_from_prompt_calls = []

        async def fake(prompt, *, api_key=None, model=None):
            self.generate_from_prompt_calls.append({
                "prompt": prompt, "api_key": api_key, "model": model})
            if error is not None:
                raise error
            return (image if image is not None else self.PHOTO_PNG,
                    "image/png")

        main.generate_portrait_image_from_prompt = fake
        self.addCleanup(setattr, main,
                        "generate_portrait_image_from_prompt", orig)

    def _archive_files(self, uid="123"):
        player_dir = os.path.join(self._archive_dir, str(uid))
        if not os.path.isdir(player_dir):
            return []
        return sorted(os.path.join(player_dir, f)
                      for f in os.listdir(player_dir))

    def _generations(self, uid="123"):
        return run(db.list_portrait_generations(
            self.db_path, GUILD, uid))

    def _set_minted_days_ago(self, uid, days):
        iso = (datetime.now(timezone.utc)
               - timedelta(days=days)).isoformat()
        run(db._execute(
            self.db_path,
            "UPDATE player_cards SET minted_at = ?"
            " WHERE guild_id = ? AND discord_id = ?",
            (iso, GUILD, uid)))

    def _set_last_generation_days_ago(self, uid, days):
        iso = (datetime.now(timezone.utc)
               - timedelta(days=days)).isoformat()
        run(db._execute(
            self.db_path,
            "UPDATE portrait_generations SET generated_at = ?"
            " WHERE guild_id = ? AND discord_id = ?",
            (iso, GUILD, uid)))

    def _regenerate(self, uid):
        return self.client.post(
            f"/api/players/{uid}/card/portrait/regenerate",
            headers=self.h("456"))

    def _void(self, uid):
        return self.client.post(
            f"/api/players/{uid}/card/portrait/void",
            headers=self.h("456"))

    def _block(self, uid, blocked):
        return self.client.post(
            f"/api/players/{uid}/card/golfplus-block",
            headers=self.h("456"), json={"blocked": blocked})

    def _golfplus_avatar(self, uid="123"):
        return self.client.post(
            "/api/players/me/card/golfplus-avatar",
            headers=self.h(uid))

    def _queue_data(self):
        r = self.client.get("/api/cards/portrait-queue",
                            headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _seed_profile(self, uid="123", username="Alumec",
                      golf_user_id=1341525, handicap=-5.9):
        run(db.save_gate_profile(
            self.db_path, GUILD, uid, username, golf_user_id, handicap,
            ["protour"]))

    def _fake_stats(self, payload):
        orig = main.fetch_golfplus_pro_stats

        async def fake(user_id):
            return payload

        main.fetch_golfplus_pro_stats = fake
        self.addCleanup(setattr, main, "fetch_golfplus_pro_stats", orig)

    def _mint(self, uid="123"):
        return self.client.post("/api/players/me/card/mint",
                                headers=self.h(uid))

    # -- mint by username (in-app, no Discord verification) --------
    GOLF_USER = {"userId": 1341525, "username": "Alumec",
                 "discriminator": "8204"}

    def _fake_member(self, value=True):
        orig = main.fetch_guild_member

        async def fake(discord_id):
            return value

        main.fetch_guild_member = fake
        self.addCleanup(setattr, main, "fetch_guild_member", orig)

    def _fake_golfplus_user(self, user):
        orig = main.fetch_golfplus_user

        async def fake(username):
            return user

        main.fetch_golfplus_user = fake
        self.addCleanup(setattr, main, "fetch_golfplus_user", orig)

    def _mint_by_username(self, uid="123", username="Alumec"):
        return self.client.post(
            "/api/players/me/card/mint-by-username",
            headers=self.h(uid),
            json={"golfplus_username": username})

    def _minted(self, uid="123"):
        self._seed_profile(uid)
        self._fake_stats(RANKS_PAYLOAD)
        r = self._mint(uid)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["card"]

    def _photo(self, uid="123", data=None, filename="photo.png",
               ctype="image/png"):
        return self.client.post(
            "/api/players/me/card/photo", headers=self.h(uid),
            files={"photo": (filename, data if data is not None
                             else self.PHOTO_PNG, ctype)})

    def _card(self, uid="123", viewer=None):
        r = self.client.get("/api/players/me/card",
                            headers=self.h(viewer or uid))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["card"]

    def _portrait_status(self, uid="123"):
        return run(db.get_portrait_status(self.db_path, GUILD, uid))

    def _run_worker(self, uid="123", force=False):
        return run(main._generate_portrait_for_player(
            GUILD, uid, force=force))

    def _place(self, uid="777"):
        # Patch a test-only placed portrait id into
        # cards.AVATAR_PORTRAITS (empty since Josh was un-placed,
        # 2026-12-10) so the placed-portrait mechanism can still be
        # tested without a real placed player.
        patcher = mock.patch.object(
            cards, "AVATAR_PORTRAITS", frozenset({uid}))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _queue(self):
        r = self.client.get("/api/cards/portrait-queue",
                            headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["queue"]

    def _process(self):
        return self.client.post("/api/cards/portrait-queue/process",
                                headers=self.h("456"))

    def _wait_batch_done(self, timeout=10):
        deadline = time.time() + timeout
        while main._portrait_batch_running and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(main._portrait_batch_running,
                         "batch task did not finish")

    def _wait_statuses(self, expected, timeout=10):
        # expected: {discord_id: status}; polls until all match.
        deadline = time.time() + timeout
        while time.time() < deadline:
            got = {uid: self._portrait_status(uid) for uid in expected}
            if got == expected:
                return got
            time.sleep(0.05)
        self.assertEqual(
            {uid: self._portrait_status(uid) for uid in expected},
            expected)
        return expected

    # -- upload triggers background generation, without blocking ----
    def test_upload_schedules_generation_and_reports_pending(self):
        self._minted("123")
        r = self._photo()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["stored"])
        self.assertEqual(r.json()["portrait_status"], "pending")
        # Generation was scheduled exactly once, in the background —
        # the upload response did not wait for it (the fake scheduler
        # never runs the worker, so nothing is ready yet).
        self.assertEqual(self.scheduled, [("123", False)])
        self.assertEqual(self._portrait_status("123"), "pending")
        card = self._card("123")
        self.assertEqual(card["portrait_status"], "pending")
        self.assertIsNone(card["avatar_url"])

    def test_golfplus_avatar_schedules_generation_immediately(self):
        # Auto-run (Cayden, 2026-12-10): a Golf+ likeness generates
        # in the background exactly like an uploaded photo — no crew
        # step, no Generate-all tap, no review gate.
        self._minted("123")
        self._fake_golfplus_avatar()
        r = self._golfplus_avatar("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["avatar_source"], "golfplus")
        self.assertEqual(r.json()["portrait_status"], "pending")
        self.assertEqual(self.scheduled, [("123", False)])
        self.assertEqual(self._portrait_status("123"), "pending")
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        card = self._card("123")
        self.assertEqual(card["portrait_status"], "ready")
        self.assertEqual(card["avatar_url"],
                         "/api/players/123/card/portrait")

    def test_mint_with_golfplus_avatar_auto_generates(self):
        # Mint downloads the Golf+ avatar AND schedules its
        # generation — no crew step between mint and portrait.
        self._seed_profile("123")
        self._fake_stats(RANKS_PAYLOAD)
        self._fake_golfplus_avatar()
        r = self._mint("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.scheduled, [("123", False)])
        self.assertEqual(self._portrait_status("123"), "pending")
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")

    def test_mint_by_username_with_golfplus_avatar_auto_generates(self):
        # In-app mint (no Discord verification) does the same:
        # Golf+ avatar downloaded at mint, generation scheduled.
        self._fake_member(True)
        self._fake_golfplus_user(dict(self.GOLF_USER))
        self._fake_stats(RANKS_PAYLOAD)
        self._fake_golfplus_avatar()
        r = self._mint_by_username()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["created"])
        self.assertEqual(self.scheduled, [("123", False)])
        self.assertEqual(self._portrait_status("123"), "pending")
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")

    def test_card_read_triggers_pending_golfplus_generation(self):
        # The gate bot stores the likeness + marks pending (it runs
        # in another process and cannot schedule here): the first
        # card read starts the generation — no crew tap, no refresh.
        self._minted("123")
        run(db.save_card_photo(self.db_path, GUILD, "123",
                               self.PHOTO_PNG, "image/png",
                               source="golfplus"))
        run(db.mark_portrait_pending(self.db_path, GUILD, "123"))
        self.assertEqual(self._portrait_status("123"), "pending")
        self.scheduled.clear()
        card = self._card("123")
        self.assertEqual(card["portrait_status"], "pending")
        self.assertEqual(self.scheduled, [("123", False)])

    def test_golfplus_blocked_mint_never_schedules(self):
        # A crew-blocked Golf+ avatar is never even stored at mint,
        # so nothing schedules.
        self._seed_profile("123")
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("123").status_code, 200)
        self._crew(True)
        self.assertEqual(self._block("123", True).status_code, 200)
        self._fake_golfplus_avatar()
        self.assertEqual(self._mint("123").status_code, 200)
        self.assertEqual(self.scheduled, [])
        self.assertFalse(run(db.has_card_photo(
            self.db_path, GUILD, "123")))

    def test_locked_golfplus_set_returns_429_and_never_schedules(self):
        # Time-locked (4 successes used in the window): setting a
        # Golf+ avatar is refused exactly like a photo upload, and
        # nothing schedules.
        self._minted("123")
        self._set_fake_key()
        self._fake_generate()
        for _ in range(4):
            self.assertEqual(self._photo().status_code, 200)
            self.assertEqual(self._run_worker("123"), "ready")
        self._fake_golfplus_avatar()
        self.scheduled.clear()
        r = self._golfplus_avatar("123")
        self.assertEqual(r.status_code, 429, r.text)
        self.assertEqual(r.json()["code"], "portrait_locked")
        self.assertEqual(r.json()["reason"], "grace_regens_used")
        self.assertEqual(self.scheduled, [])

    def test_unblock_schedules_generation(self):
        # Unblocking resumes auto-run: the likeness on file
        # generates without a crew tap afterwards.
        self._minted("123")
        self._fake_golfplus_avatar()
        self.assertEqual(self._golfplus_avatar("123").status_code, 200)
        self.assertEqual(self.scheduled, [("123", False)])
        self._crew(True)
        self.assertEqual(self._block("123", True).status_code, 200)
        self.scheduled.clear()
        r = self._block("123", False)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.scheduled, [("123", False)])

    def test_upload_before_mint_then_mint_triggers_generation(self):
        # A likeness uploaded before the card exists (photo upload
        # only needs a gate profile): the upload schedules, the
        # worker waits for a card, and mint triggers it again once
        # the card — and its stored features — exist.
        self._seed_profile("123")
        self.assertEqual(self._photo().status_code, 200)
        self.assertEqual(self.scheduled, [("123", False)])
        self.assertEqual(self._run_worker("123"), "no_card")
        self.scheduled.clear()
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("123").status_code, 200)
        self.assertEqual(self.scheduled, [("123", False)])
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        card = self._card("123")
        self.assertEqual(card["portrait_status"], "ready")
        self.assertEqual(card["avatar_url"],
                         "/api/players/123/card/portrait")

    # -- key-missing path: upload still succeeds, status failed -----
    def test_key_missing_upload_succeeds_status_failed(self):
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        # No OPENAI_API_KEY in this environment (setUp removed it):
        # the worker records the failure instead of raising.
        self.assertEqual(self._run_worker("123"), "failed_no_key")
        self.assertEqual(self._portrait_status("123"), "failed")
        row = run(db.get_generated_portrait(
            self.db_path, GUILD, "123"))
        self.assertEqual(row["failure_reason"],
                         "openai_api_key_missing")
        # The failure reason never contains a key.
        self.assertNotIn("sk-", row["failure_reason"])
        # The card still shows the stash/placeholder — nothing broke.
        card = self._card("123")
        self.assertEqual(card["portrait_status"], "failed")
        self.assertIsNone(card["avatar_url"])
        self.assertEqual(card["avatar_asset"],
                         "assets/avatars/stash/stash-01.webp")
        # No portrait to serve yet.
        r = self.client.get("/api/players/123/card/portrait",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "portrait_not_ready")

    # -- generated portrait served + card JSON -----------------------
    def test_generated_portrait_served_and_card_json(self):
        card = self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        self.assertEqual(len(self.generate_calls), 1)
        call = self.generate_calls[0]
        # The likeness bytes went in as the image input, and the
        # prompt was built from the card's stored random features
        # for the non-likeness parts (cap, jersey, background, pose)
        # — hair / facial hair / expression come from the photo
        # itself when a likeness is attached (see portrait_prompt).
        self.assertEqual(call["likeness"], self.PHOTO_PNG)
        self.assertEqual(call["api_key"], "sk-test-fake")
        self.assertEqual(call["model"], None)  # worker leaves the
        # default (gpt-image-2.6-sunburst) to generate_portrait_image.
        self.assertIn("attached card photo", call["prompt"])
        feats = card["avatar_features"]
        if feats["cap_style"] == "none":
            # "No cap — bare head": the cap colour is (correctly)
            # never named when there is no cap.
            self.assertIn("No cap", call["prompt"])
        else:
            self.assertIn(str(feats["cap_colour"]), call["prompt"])
            self.assertIn(str(feats["cap_style"]), call["prompt"])
        for key in ("jersey_colour", "background", "pose"):
            self.assertIn(str(feats[key]), call["prompt"], key)
        # Any authenticated member may view it (front-art visibility).
        r = self.client.get("/api/players/123/card/portrait",
                            headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.content, self.PHOTO_PNG)
        self.assertEqual(r.headers["content-type"], "image/png")
        r = self.client.get("/api/players/me/card/portrait",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.content, self.PHOTO_PNG)
        # Card JSON: avatar_url set, status ready, and the generated
        # portrait outranks the stash avatar (no stash asset shown).
        card = self._card("123")
        self.assertEqual(card["portrait_status"], "ready")
        self.assertEqual(card["avatar_url"],
                         "/api/players/123/card/portrait")
        self.assertIsNone(card["avatar_asset"])
        # A second run does not regenerate (likeness unchanged).
        self.assertEqual(self._run_worker("123"), "already_ready")
        self.assertEqual(len(self.generate_calls), 1)

    def test_portrait_version_moves_on_regenerate(self):
        # Baron, 2026-12-10: a void/regenerate never moved
        # player_cards.updated_at, so the app served the old bytes
        # from its in-memory cache under the same key. The card JSON
        # now carries portrait_version from the generated portrait
        # row's updated_at, which moves on every save.
        card = self._minted("123")
        # No generated portrait yet: no version.
        self.assertIsNone(card.get("portrait_version"))
        self.assertEqual(card["portrait_status"], "none")
        run(db.save_generated_portrait(
            self.db_path, GUILD, "123", self.PHOTO_PNG, "image/png"))
        card = self._card("123")
        self.assertEqual(card["portrait_status"], "ready")
        v1 = card.get("portrait_version")
        self.assertIsNotNone(v1)
        # The version IS the portrait row's updated_at.
        row = run(db.get_generated_portrait(self.db_path, GUILD, "123"))
        self.assertEqual(v1, row["updated_at"])
        # A second save (regenerate) moves the version even though
        # the card's updated_at does not.
        card_updated_at = card["updated_at"]
        time.sleep(0.01)  # updated_at has microsecond precision;
        # the sleep only removes all doubt about equal timestamps.
        run(db.save_generated_portrait(
            self.db_path, GUILD, "123", self.PHOTO_PNG, "image/png"))
        card = self._card("123")
        v2 = card.get("portrait_version")
        self.assertIsNotNone(v2)
        self.assertNotEqual(v2, v1)
        self.assertEqual(card["updated_at"], card_updated_at)
        # Voiding clears it: no ready portrait, no version.
        self.assertTrue(run(db.void_generated_portrait(
            self.db_path, GUILD, "123")))
        card = self._card("123")
        self.assertEqual(card["portrait_status"], "failed")
        self.assertIsNone(card.get("portrait_version"))

    def test_reupload_after_ready_requeues(self):
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        # A new likeness flips the portrait back to pending and the
        # old portrait is no longer served.
        self.assertEqual(self._photo().status_code, 200)
        self.assertEqual(self._portrait_status("123"), "pending")
        r = self.client.get("/api/players/123/card/portrait",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(self._run_worker("123"), "ready")

    # -- failure: 3 attempts for ANY failure, then failed + -----
    # -- needs-new-photo (Cayden, 2026-12-09 -- portrait rules) --
    def test_failure_retries_three_times_then_needs_new_photo(self):
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate(error=main.PortraitGenerationError(
            "openai_http_500", transient=True))
        self.assertEqual(self._run_worker("123"), "failed")
        self.assertEqual(len(self.generate_calls), 3)
        self.assertEqual(self._portrait_status("123"), "failed")
        row = run(db.get_generated_portrait(
            self.db_path, GUILD, "123"))
        self.assertEqual(row["failure_reason"], "openai_http_500")
        self.assertEqual(row["attempts"], 3)
        self.assertEqual(row["needs_new_photo"], 1)
        # The 3 strikes never consumed the window budget: a NEW
        # photo retries as a fresh first generation (0 successes).
        self.assertEqual(self._photo().status_code, 200)
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        self.assertEqual(len(self._generations("123")), 1)

    def test_non_transient_failure_retries_three_times(self):
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate(error=main.PortraitGenerationError(
            "openai_http_400", transient=False))
        self.assertEqual(self._run_worker("123"), "failed")
        self.assertEqual(len(self.generate_calls), 3)
        self.assertEqual(self._portrait_status("123"), "failed")
        row = run(db.get_generated_portrait(
            self.db_path, GUILD, "123"))
        self.assertEqual(row["attempts"], 3)
        self.assertEqual(row["needs_new_photo"], 1)

    # -- placed portraits always win, never generate -----------------
    def test_placed_portrait_wins_no_generation(self):
        # A placed portrait (patched-in test id; AVATAR_PORTRAITS
        # is empty since Josh was un-placed, 2026-12-10) is never
        # regenerated.
        uid = "777"
        self._place(uid)
        self._seed_profile(uid, "Placed")
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint(uid).status_code, 200)
        self.assertEqual(self._photo(uid).status_code, 200)
        self.assertEqual(self._photo(uid).json()["portrait_status"],
                         "none")
        self.assertNotIn((uid, False), self.scheduled)
        self.assertEqual(self._run_worker(uid), "skipped_placed")
        self.assertEqual(self._portrait_status(uid), "none")
        card = self._card(uid)
        self.assertEqual(card["portrait_status"], "none")
        self.assertIsNone(card["avatar_url"])
        self.assertEqual(
            card["avatar_asset"], f"assets/avatars/{uid}.webp")
        self.assertEqual(len(self.generate_calls), 0)

    # -- queue endpoint: crew-only, lists pending players -----------
    def test_portrait_queue_lists_pending_and_is_crew_only(self):
        self._minted("123")
        self._seed_profile("456", "Bob", golf_user_id=999, handicap=2.0)
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("456").status_code, 200)
        self._seed_profile("789", "Carol", golf_user_id=1000,
                           handicap=0.0)
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("789").status_code, 200)
        self.assertEqual(self._photo("123").status_code, 200)
        self.assertEqual(self._photo("456").status_code, 200)
        # 789 has no likeness: not in the queue.
        r = self.client.get("/api/cards/portrait-queue",
                            headers=self.h("456"))
        self.assertEqual(r.status_code, 403, r.text)
        self._crew(True)
        r = self.client.get("/api/cards/portrait-queue",
                            headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        queue = r.json()["queue"]
        self.assertEqual([q["discord_id"] for q in queue],
                         ["123", "456"])
        self.assertEqual(queue[0]["golfplus_username"], "Alumec")
        self.assertEqual(queue[0]["source"], "upload")
        self.assertEqual(queue[0]["portrait_status"], "pending")
        self.assertIsNotNone(queue[0]["likeness_uploaded_at"])
        # A ready portrait drops out of the queue.
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        r = self.client.get("/api/cards/portrait-queue",
                            headers=self.h("456"))
        self.assertEqual([q["discord_id"] for q in r.json()["queue"]],
                         ["456"])
        # A placed-portrait player with a likeness never queues.
        self._place("777")
        self._seed_profile("777", "Placed")
        self.assertEqual(self._photo("777").status_code, 200)
        r = self.client.get("/api/cards/portrait-queue",
                            headers=self.h("456"))
        self.assertNotIn("777",
                         [q["discord_id"] for q in r.json()["queue"]])

    # -- regenerate endpoint -----------------------------------------
    def test_regenerate_404_without_likeness_and_retries_failed(self):
        # No card at all: no likeness AND no stored features, so
        # there is nothing to generate from.
        r = self.client.post(
            "/api/players/999/card/portrait/regenerate",
            headers=self.h("456"))
        self.assertEqual(r.status_code, 403, r.text)  # crew-only first
        self._crew(True)
        r = self.client.post(
            "/api/players/999/card/portrait/regenerate",
            headers=self.h("456"))
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "no_likeness_on_file")
        self._minted("123")
        # Upload, fail (no key), then regenerate retries it.
        self.assertEqual(self._photo("123").status_code, 200)
        self.assertEqual(self._run_worker("123"), "failed_no_key")
        self.assertEqual(self._portrait_status("123"), "failed")
        r = self.client.post(
            "/api/players/123/card/portrait/regenerate",
            headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["scheduled"])
        self.assertEqual(r.json()["portrait_status"], "pending")
        self.assertEqual(self.scheduled, [("123", False), ("123", True)])
        self.assertEqual(self._portrait_status("123"), "pending")
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123", force=True), "ready")

    def test_regenerate_409_for_placed_portrait(self):
        self._place("777")
        self._seed_profile("777", "Placed")
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("777").status_code, 200)
        self.assertEqual(self._photo("777").status_code, 200)
        self._crew(True)
        r = self.client.post(
            "/api/players/777/card/portrait/regenerate",
            headers=self.h("456"))
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "placed_portrait_exists")

    def test_alumec_unplaced_can_regenerate(self):
        # Josh un-placed (Cayden, 2026-12-10): Alumec's card is free
        # to regenerate its image — no placed portrait, no 409.
        uid = "636300639814549513"
        self._seed_profile(uid, "Alumec")
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint(uid).status_code, 200)
        r = self._photo(uid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["placed"])
        self.assertEqual(r.json()["portrait_status"], "pending")
        card = self._card(uid)
        self.assertFalse(card["placed"])
        self.assertTrue(
            card["avatar_asset"].startswith("assets/avatars/stash/"))
        self._crew(True)
        r = self._regenerate(uid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["scheduled"])
        self.assertEqual(r.json()["portrait_status"], "pending")

    # -- batch endpoint: process the whole queue at once ------------
    def test_process_queue_403_for_non_crew(self):
        r = self._process()
        self.assertEqual(r.status_code, 403, r.text)

    def test_process_queue_empty(self):
        self._crew(True)
        r = self._process()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"scheduled": 0, "players": [],
                                    "skipped": [], "backfilled": 0})
        self.assertFalse(main._portrait_batch_running)

    def test_process_queue_schedules_all_in_order_and_runs(self):
        # Three players, likenesses uploaded in order 123, 456, 789.
        self._minted("123")
        self._seed_profile("456", "Bob", golf_user_id=999, handicap=2.0)
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("456").status_code, 200)
        self._seed_profile("789", "Carol", golf_user_id=1000,
                           handicap=0.0)
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("789").status_code, 200)
        for uid in ("123", "456", "789"):
            self.assertEqual(self._photo(uid).status_code, 200)
        self._crew(True)
        self._set_fake_key()
        self._fake_generate()
        r = self._process()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["scheduled"], 3)
        self.assertEqual([p["discord_id"] for p in r.json()["players"]],
                         ["123", "456", "789"])
        self.assertEqual(r.json()["players"][0]["golfplus_username"],
                         "Alumec")
        # Returns immediately; the batch runs in the background.
        self.assertTrue(main._portrait_batch_running)
        self._wait_batch_done()
        self._wait_statuses({"123": "ready", "456": "ready",
                             "789": "ready"})
        # Sequential, in queue order — one OpenAI call per player,
        # in the order they were queued.
        self.assertEqual(len(self.generate_calls), 3)
        self.assertEqual(
            [c["likeness"] for c in self.generate_calls],
            [self.PHOTO_PNG] * 3)
        # Every card now has its generated portrait.
        for uid in ("123", "456", "789"):
            card = self._card(uid)
            self.assertEqual(card["portrait_status"], "ready")
            self.assertEqual(card["avatar_url"],
                             f"/api/players/{uid}/card/portrait")
        self.assertEqual(self._queue(), [])

    def test_process_queue_skips_placed_and_ready(self):
        # Placed portrait (patched-in test id) with a likeness:
        # never in the queue.
        self._place("777")
        self._seed_profile("777", "Placed")
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("777").status_code, 200)
        self.assertEqual(self._photo("777").status_code, 200)
        # 123 gets a ready portrait; 456 is still waiting.
        self._minted("123")
        self.assertEqual(self._photo("123").status_code, 200)
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        self._seed_profile("456", "Bob", golf_user_id=999, handicap=2.0)
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("456").status_code, 200)
        self.assertEqual(self._photo("456").status_code, 200)
        calls_before = len(self.generate_calls)
        self._crew(True)
        r = self._process()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["scheduled"], 1)
        self.assertEqual([p["discord_id"] for p in r.json()["players"]],
                         ["456"])
        self._wait_batch_done()
        self.assertEqual(self._portrait_status("456"), "ready")
        self.assertEqual(len(self.generate_calls), calls_before + 1)
        # Driving the batch runner directly over a ready player or a
        # placed player generates nothing (already_ready /
        # skipped_placed, via the worker's own checks).
        run(main._run_portrait_batch(["123", "777"]))
        self.assertEqual(len(self.generate_calls), calls_before + 1)
        self.assertEqual(self._portrait_status("123"), "ready")
        self.assertFalse(main._portrait_batch_running)

    def test_process_queue_one_failure_does_not_stop_rest(self):
        for uid in ("123", "456", "789"):
            if uid != "123":
                self._seed_profile(
                    uid, "Player" + uid,
                    golf_user_id=1000 + int(uid), handicap=1.0)
            else:
                self._seed_profile(uid, "Alumec")
            self._fake_stats(RANKS_PAYLOAD)
            self.assertEqual(self._mint(uid).status_code, 200)
            self.assertEqual(self._photo(uid).status_code, 200)
        # First player's generation fails (any failure retries 3
        # times now); the rest succeed. The batch must still
        # finish the queue.
        self._set_fake_key()
        calls = {"n": 0}
        orig = main.generate_portrait_image

        async def flaky(likeness, content_type, prompt, *,
                        api_key: str | None = None,
                        model: str | None = None):
            calls["n"] += 1
            self.generate_calls.append({
                "likeness": likeness, "content_type": content_type,
                "prompt": prompt, "api_key": api_key, "model": model})
            if calls["n"] <= 3:
                # All 3 attempts for the first player fail (the
                # retry budget is spent on this player alone).
                raise main.PortraitGenerationError(
                    "openai_http_400", transient=False)
            return (self.PHOTO_PNG, "image/png")

        main.generate_portrait_image = flaky
        self.addCleanup(setattr, main, "generate_portrait_image", orig)
        self._crew(True)
        r = self._process()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["scheduled"], 3)
        self._wait_batch_done()
        self._wait_statuses({"123": "failed", "456": "ready",
                             "789": "ready"})
        # First player: 3 attempts; the other two: 1 each.
        self.assertEqual(len(self.generate_calls), 5)
        self.assertEqual(self._portrait_status("123"), "failed")
        row = run(db.get_generated_portrait(
            self.db_path, GUILD, "123"))
        self.assertEqual(row["failure_reason"], "openai_http_400")
        self.assertEqual(row["attempts"], 3)
        self.assertEqual(row["needs_new_photo"], 1)

    def test_process_queue_already_running(self):
        self._minted("123")
        self.assertEqual(self._photo("123").status_code, 200)
        self._crew(True)
        main._portrait_batch_running = True
        self.addCleanup(setattr, main, "_portrait_batch_running", False)
        r = self._process()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"scheduled": 0, "players": [],
                                    "skipped": [], "backfilled": 0,
                                    "already_running": True})
        # Nothing was re-queued while the flag was up.
        self.assertEqual(self._portrait_status("123"), "pending")

    # -- likeness photo is NEVER served -------------------------------
    def test_likeness_photo_never_served_by_any_get(self):
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        # Before a portrait is ready, the portrait route 404s — it
        # never falls back to the likeness bytes.
        r = self.client.get("/api/players/123/card/portrait",
                            headers=self.h("123"))
        self.assertEqual(r.status_code, 404, r.text)
        self.assertNotEqual(r.content, self.PHOTO_PNG)
        # There is no GET route for the photo at all.
        r = self.client.get("/api/players/me/card/photo",
                            headers=self.h("123"))
        self.assertIn(r.status_code, (404, 405), r.text)
        # And the card JSON never carries photo bytes.
        card = self._card("123")
        self.assertNotIn("photo", card)
        self.assertTrue(card["has_card_photo"])

    # -- prompt reads the stored set, never Josh's face --------------
    def test_prompt_uses_stored_features_not_josh(self):
        features = {
            "hair": "curly", "hair_colour": "ginger",
            "eyes": "wide", "eye_colour": "green",
            "eyebrows": "bushy", "ears": "sticking out",
            "nose": "round", "cap_colour": "red",
            "cap_style": "forwards", "jersey_colour": "teal",
            "facial_hair": "clean shaven", "expression": "focused",
            "background": "golf course", "pose": "arms crossed"}
        prompt = cards.portrait_prompt(features, False)
        # The whole stored set is read into the prompt — and the
        # prompt's own "do NOT copy" disclaimer is the ONLY place
        # Josh's features (swept-up dark hair, goatee, mustache)
        # appear: never as the features themselves.
        self.assertIn(
            "ginger curly hair, wide green eyes, bushy eyebrows, "
            "sticking out ears, round nose, clean shaven, focused "
            "expression", prompt)
        self.assertIn("do NOT copy the reference mascot's swept-up "
                      "dark hair, goatee or mustache unless the "
                      "features say so", prompt)
        self.assertIn("DIMPLED GOLF-BALL HEAD", prompt)
        self.assertIn("NO number", prompt)
        # Head-shape ruling (Cayden, 2026-12-10 12:05 MST —
        # correction of the 12:00 "slim" ruling): the head is a
        # dimpled golf-ball head in its natural ball style — not too
        # slim, not the chunky round Josh-style ball — and its shape
        # follows the likeness photo's head shape relatively closely.
        self.assertIn("THE HEAD IS ALWAYS A DIMPLED GOLF-BALL HEAD",
                      prompt)
        self.assertIn("in its natural ball style", prompt)
        self.assertIn("not too slim", prompt)
        self.assertIn("NOT the chunky round Josh-style ball", prompt)
        self.assertNotIn("SLIM DIMPLED", prompt)
        self.assertNotIn("slimmer, oval", prompt)
        self.assertNotIn("slim dimpled ball", prompt)
        self.assertNotIn("chunky, dimpled white golf-ball head",
                         prompt)
        # The head/face SHAPE follows the photo's head shape
        # relatively closely (face shape, proportions, jawline).
        self.assertIn("head/face SHAPE follows the photo's head "
                      "shape relatively closely", prompt)
        # No-skin ruling (Cayden, 2026-12-09 -- Baron + Goodknight):
        # the whole head, face included, is golf-ball surface.
        self.assertIn("no skin", prompt.lower())
        self.assertIn("no flesh tone", prompt.lower())
        self.assertIn("same white dimpled material", prompt)
        self.assertIn("Do NOT overlay the photo's face onto the "
                      "ball", prompt)
        self.assertIn("Do NOT copy the photo's skin", prompt)
        self.assertIn("Morph the head into a golf ball", prompt)
        # Coloured-hair + cartoon ruling (Cayden, 2026-12-10 --
        # BDOG420.2022: hair/beard must be coloured cartoon hair,
        # never white ball material; style is chunky cartoon, not a
        # realistic statue).
        self.assertIn("bold cartoon hair in their feature colour",
                      prompt)
        self.assertIn("NEVER render hair, eyebrows, beard or "
                      "mustache as white dimpled ball material",
                      prompt)
        self.assertIn("NOT a marble statue", prompt)
        # A bald head still names the beard colour (stash-10: bald,
        # dark brown goatee) so the generator colours the beard.
        bald = dict(features)
        bald.update({"hair": "bald", "hair_colour": "dark brown",
                     "facial_hair": "goatee"})
        self.assertIn("dark brown goatee",
                      cards.portrait_prompt(bald, False))
        # Hands are fine (Cayden, 2026-12-09 23:17 MST): no ban on
        # hands, arms, or body parts below the head.
        self.assertNotIn("no hands", prompt.lower())
        self.assertNotIn("no arms", prompt.lower())
        # With a likeness, the prompt names the attached photo --
        # and the morph rule applies to it too.
        prompt2 = cards.portrait_prompt(features, True,
                                        likeness_kind="golfplus")
        self.assertIn("attached Golf+ avatar image", prompt2)
        self.assertIn("Morph the head into a golf ball", prompt2)
        # Head-shape ruling, photo side: the head/face SHAPE follows
        # the likeness's head shape relatively closely (face shape,
        # proportions, jawline), rendered as the dimpled ball.
        self.assertIn("head/face SHAPE follows the avatar's head "
                      "shape", prompt2)
        self.assertIn("rendered as that dimpled ball", prompt2)
        self.assertNotIn("SLIM DIMPLED", prompt2)
        self.assertNotIn("slim dimpled ball", prompt2)
        prompt3 = cards.portrait_prompt(features, True)
        self.assertIn("head/face SHAPE follows the photo's head "
                      "shape relatively closely", prompt3)
        self.assertNotIn("SLIM DIMPLED", prompt3)
        self.assertNotIn("slim dimpled ball", prompt3)

    def test_prompt_full_art_for_tier_3_plus(self):
        # Full art (Cayden, 2026-12-11): only Tier 3+ is a
        # full-body image on a course scene (one of mountain
        # ranges / forest trees / flat horizons, picked at random
        # per generation); Tier 4 adds full textures throughout.
        # Tier 0/1/2 stay the head-and-shoulders shot (T2 = T1
        # glossy + white dimpled border in the app, no full art).
        # The foil
        # championship bonus still overrides with its full-body
        # scene at any foil tier (covered in bot tests).
        features = {
            "hair": "curly", "hair_colour": "ginger",
            "eyes": "wide", "eye_colour": "green",
            "eyebrows": "bushy", "ears": "sticking out",
            "nose": "round", "cap_colour": "red",
            "cap_style": "forwards", "jersey_colour": "teal",
            "facial_hair": "clean shaven", "expression": "focused",
            "background": "golf course", "pose": "arms crossed"}
        headshot = cards.portrait_prompt(features, False)
        self.assertIn("head-and-shoulders shot", headshot)
        self.assertNotIn("FULL-BODY", headshot)
        self.assertNotIn("Course scene", headshot)
        for tier in (1, 2):
            prompt = cards.portrait_prompt(features, False,
                                           foil_tier=tier)
            self.assertIn("head-and-shoulders shot", prompt)
            self.assertNotIn("FULL-BODY", prompt)
        for tier in (3,):
            prompt = cards.portrait_prompt(features, False,
                                           foil_tier=tier)
            self.assertIn("FULL-BODY shot", prompt)
            self.assertIn("full body visible head to toe", prompt)
            self.assertIn("Course scene:", prompt)
            self.assertTrue(any(
                scene in prompt
                for scene in cards.FULL_ART_SCENES))
            self.assertNotIn("head-and-shoulders", prompt)
            self.assertNotIn("Background: golf course", prompt)
            self.assertNotIn("FULL TEXTURES", prompt)
        tier4 = cards.portrait_prompt(features, False, foil_tier=4)
        self.assertIn("FULL-BODY shot", tier4)
        self.assertIn("Course scene:", tier4)
        self.assertIn("FULL TEXTURES throughout", tier4)
        # The no-skin / coloured-hair rules still hold on the
        # full-art prompt.
        self.assertIn("DIMPLED GOLF-BALL HEAD", tier4)
        self.assertIn("bold cartoon hair in their feature colour",
                      tier4)

    # -- OpenAI call shape (stubbed httpx, no network) --------------
    def test_generate_portrait_image_openai_call_shape(self):
        import base64
        import httpx

        posts = []

        class FakeResp:
            status_code = 200

            def json(self):
                return {"data": [{"b64_json": base64.b64encode(
                    self.__class__.png).decode()}]}

        FakeResp.png = self.PHOTO_PNG

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, headers=None, files=None,
                           data=None):
                posts.append({"url": url, "headers": headers,
                              "files": files, "data": data})
                return FakeResp()

        orig_client = httpx.AsyncClient
        httpx.AsyncClient = FakeClient
        self.addCleanup(setattr, httpx, "AsyncClient", orig_client)
        self._set_fake_key()
        image, mime = run(main.generate_portrait_image(
            self.PHOTO_PNG, "image/png", "a test prompt"))
        self.assertEqual(image, self.PHOTO_PNG)
        self.assertEqual(mime, "image/png")
        self.assertEqual(len(posts), 1)
        post = posts[0]
        # Image edits (not generations): generations is text-only
        # and cannot take a likeness input.
        self.assertEqual(post["url"],
                         "https://api.openai.com/v1/images/edits")
        self.assertEqual(post["headers"]["Authorization"],
                         "Bearer sk-test-fake")
        self.assertEqual(post["data"]["model"], "gpt-image-2.6-sunburst")
        self.assertEqual(post["data"]["size"], "1024x1024")
        self.assertEqual(post["data"]["quality"], "medium")
        self.assertEqual(post["data"]["output_format"], "png")
        name, content, ctype = post["files"]["image"]
        self.assertEqual(name, "likeness.png")
        self.assertEqual(content, self.PHOTO_PNG)
        self.assertEqual(ctype, "image/png")

    def test_generate_portrait_image_500_is_transient(self):
        import httpx

        class FakeResp:
            status_code = 500

            def json(self):
                return {}

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, *args, **kwargs):
                return FakeResp()

        orig_client = httpx.AsyncClient
        httpx.AsyncClient = FakeClient
        self.addCleanup(setattr, httpx, "AsyncClient", orig_client)
        self._set_fake_key()
        with self.assertRaises(main.PortraitGenerationError) as cm:
            run(main.generate_portrait_image(
                self.PHOTO_PNG, "image/png", "a test prompt"))
        self.assertTrue(cm.exception.transient)
        self.assertEqual(str(cm.exception), "openai_http_500")

    def test_generate_portrait_image_no_key_never_calls_http(self):
        import httpx

        called = []

        class FakeClient:
            def __init__(self, *args, **kwargs):
                called.append(True)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        orig_client = httpx.AsyncClient
        httpx.AsyncClient = FakeClient
        self.addCleanup(setattr, httpx, "AsyncClient", orig_client)
        # setUp removed OPENAI_API_KEY: no HTTP call is even attempted.
        with self.assertRaises(main.PortraitGenerationError) as cm:
            run(main.generate_portrait_image(
                self.PHOTO_PNG, "image/png", "a test prompt"))
        self.assertEqual(str(cm.exception), "openai_api_key_missing")
        self.assertEqual(called, [])

    # -- real background path: upload returns, worker finishes -------
    def test_real_scheduler_upload_returns_then_portrait_ready(self):
        self._restore_real_scheduler()
        self._minted("123")
        self._set_fake_key()
        self._fake_generate()
        r = self._photo()
        self.assertEqual(r.status_code, 200, r.text)
        # The background task finishes on its own — poll for it.
        deadline = time.time() + 10
        status = self._portrait_status("123")
        while status != "ready" and time.time() < deadline:
            time.sleep(0.05)
            status = self._portrait_status("123")
        self.assertEqual(status, "ready")
        r = self.client.get("/api/players/123/card/portrait",
                            headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.content, self.PHOTO_PNG)


    # -- portrait rules: the eligibility matrix -------------------
    # -- (Cayden, 2026-12-09) -------------------------------------
    def test_first_generation_free_four_regens_then_blocked_in_window(
            self):
        # First generation free + up to 3 regens inside the 21-day
        # window = 4 successes; the 5th is blocked until 8 months
        # after the last one.
        self._minted("123")
        self._set_fake_key()
        self._fake_generate()
        for _ in range(4):
            self.assertEqual(self._photo().status_code, 200)
            self.assertEqual(self._run_worker("123"), "ready")
        self.assertEqual(len(self._generations("123")), 4)
        r = self._photo()
        self.assertEqual(r.status_code, 429, r.text)
        self.assertEqual(r.json()["code"], "portrait_locked")
        self.assertEqual(r.json()["reason"], "grace_regens_used")
        # next_eligible_at = last success + 243 days.
        last = self._generations("123")[-1]["generated_at"]
        expected = (datetime.fromisoformat(last)
                    + timedelta(days=243))
        got = datetime.fromisoformat(r.json()["next_eligible_at"])
        self.assertLess(abs((got - expected).total_seconds()), 120)
        card = self._card("123")
        self.assertEqual(card["portrait_lock_reason"],
                         "grace_regens_used")
        self.assertEqual(card["next_portrait_eligible_at"],
                         r.json()["next_eligible_at"])
        # Crew regenerate enforces the lock too (no bypass).
        self._crew(True)
        r = self._regenerate("123")
        self.assertEqual(r.status_code, 429, r.text)
        self.assertEqual(r.json()["code"], "portrait_locked")
        self.assertEqual(r.json()["reason"], "grace_regens_used")

    def test_after_window_cooldown_until_eight_months(self):
        self._minted("123")
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._photo().status_code, 200)
        self.assertEqual(self._run_worker("123"), "ready")
        # 30 days after mint (window over): a new portrait waits
        # until 8 months after the last success.
        self._set_minted_days_ago("123", 30)
        r = self._photo()
        self.assertEqual(r.status_code, 429, r.text)
        self.assertEqual(r.json()["reason"], "cooldown")
        # 250 days after the last success: allowed again.
        self._set_last_generation_days_ago("123", 250)
        self.assertEqual(self._photo().status_code, 200)

    def test_never_generated_late_upload_once(self):
        # No successful portrait at all (stash only): one first
        # generation is allowed even after the window; after it,
        # the 8-month rule applies.
        self._minted("123")
        self._set_minted_days_ago("123", 30)
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        r = self._photo()
        self.assertEqual(r.status_code, 429, r.text)
        self.assertEqual(r.json()["reason"], "cooldown")

    def test_golfplus_blocked_skipped_by_batch_and_regenerate(self):
        self._minted("123")
        self._fake_golfplus_avatar()
        self.assertEqual(self._golfplus_avatar("123").status_code, 200)
        self._crew(True)
        r = self._block("123", True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"discord_id": "123",
                                    "golfplus_blocked": True})
        r = self._regenerate("123")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "golfplus_blocked")
        r = self._process()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["scheduled"], 0)
        self.assertEqual(r.json()["skipped"],
                         [{"discord_id": "123",
                           "reason": "golfplus_blocked",
                           "next_eligible_at": None}])
        data = self._queue_data()
        self.assertEqual(data["queue"], [])
        self.assertEqual([b["discord_id"] for b in data["blocked"]],
                         ["123"])
        # Unblock is the correction path: back in the queue.
        r = self._block("123", False)
        self.assertEqual(r.json()["golfplus_blocked"], False)
        r = self._regenerate("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["scheduled"])

    def test_mint_never_fails_when_golfplus_unreachable(self):
        # Portrait logic never breaks a mint: a Golf+ outage is
        # swallowed and the card still mints.
        async def boom(username):
            raise RuntimeError("golfplus down")

        main.fetch_golfplus_profile_image_url = boom
        self._seed_profile("123")
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("123").status_code, 200)

    # -- void endpoint (Cayden, 2026-12-09 -- Baron + Goodknight) -
    def test_void_endpoint(self):
        r = self.client.post("/api/players/123/card/portrait/void",
                             headers=self.h("456"))
        self.assertEqual(r.status_code, 403, r.text)  # crew-only
        self._crew(True)
        self._minted("123")
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._photo().status_code, 200)
        self.assertEqual(self._run_worker("123"), "ready")
        self.assertEqual(len(self._generations("123")), 1)
        r = self._void("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"voided": True, "discord_id": "123",
                                    "portrait_status": "failed"})
        # History voided: as if the generation never happened.
        self.assertEqual(self._generations("123"), [])
        self.assertEqual(self._portrait_status("123"), "failed")
        # The player re-enters the queue for a remake.
        self.assertEqual([q["discord_id"] for q in self._queue()],
                         ["123"])
        r = self._regenerate("123")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._run_worker("123", force=True), "ready")
        self.assertEqual(len(self._generations("123")), 1)
        # Placed portraits cannot be voided (nothing generated).
        self._place("777")
        self._seed_profile("777", "Placed")
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint("777").status_code, 200)
        r = self._void("777")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "placed_portrait_exists")
        # A non-ready portrait has nothing to void.
        self._minted("456")
        self.assertEqual(self._photo("456").status_code, 200)
        r = self._void("456")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "portrait_not_ready")

    # -- feature-only regenerate (HASKE23, 2026-12-09) -------------
    def test_feature_only_regenerate_haske23(self):
        uid = "634406291439091743"
        self._seed_profile(uid, "HASKE23", golf_user_id=2000,
                           handicap=1.0)
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint(uid).status_code, 200)
        # No likeness: the worker (not forced) has nothing to do,
        # and the batch never picks up a feature-only player.
        self.assertEqual(self._run_worker(uid), "no_likeness")
        self._crew(True)
        r = self._process()
        self.assertEqual(r.json()["scheduled"], 0)
        self.assertEqual(r.json()["backfilled"], 0)
        # Crew regenerate runs from the stored random features.
        self._set_fake_key()
        self._fake_generate_from_prompt()
        r = self._regenerate(uid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["scheduled"])
        self.assertEqual(self._run_worker(uid, force=True), "ready")
        self.assertEqual(len(self.generate_from_prompt_calls), 1)
        self.assertEqual(len(self.generate_calls), 0)
        prompt = self.generate_from_prompt_calls[0]["prompt"]
        self.assertIn("Morph the head into a golf ball", prompt)
        self.assertNotIn("attached card photo", prompt)
        # A fresh first generation: free, starts the 8-month clock.
        self.assertEqual(len(self._generations(uid)), 1)
        # Feature-only generations archive too (any source).
        self.assertEqual(len(self._archive_files(uid)), 1)
        card = self._card(uid)
        self.assertEqual(card["portrait_status"], "ready")
        self.assertEqual(card["avatar_url"],
                         f"/api/players/{uid}/card/portrait")
        # No likeness AND no stored features is still a 404.
        r = self._regenerate("999")
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "no_likeness_on_file")

    # -- prompt-only generator: generations endpoint ---------------
    def test_generate_portrait_image_from_prompt_openai_call_shape(
            self):
        import base64
        import httpx

        posts = []

        class FakeResp:
            status_code = 200

            def json(self):
                return {"data": [{"b64_json": base64.b64encode(
                    self.__class__.png).decode()}]}

        FakeResp.png = self.PHOTO_PNG

        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def post(self, url, headers=None, files=None,
                           data=None, json=None):
                posts.append({"url": url, "headers": headers,
                              "files": files, "data": data,
                              "json": json})
                return FakeResp()

        orig_client = httpx.AsyncClient
        httpx.AsyncClient = FakeClient
        self.addCleanup(setattr, httpx, "AsyncClient", orig_client)
        self._set_fake_key()
        image, mime = run(main.generate_portrait_image_from_prompt(
            "a test prompt"))
        self.assertEqual(image, self.PHOTO_PNG)
        self.assertEqual(mime, "image/png")
        self.assertEqual(len(posts), 1)
        post = posts[0]
        # Generations (not edits): a prompt-only JSON body, no
        # likeness file — the edits endpoint cannot run without one.
        self.assertEqual(
            post["url"],
            "https://api.openai.com/v1/images/generations")
        self.assertEqual(post["headers"]["Authorization"],
                         "Bearer sk-test-fake")
        self.assertIsNone(post["files"])
        self.assertIsNone(post["data"])
        self.assertEqual(post["json"]["model"],
                         "gpt-image-2.6-sunburst")
        self.assertEqual(post["json"]["size"], "1024x1024")
        self.assertEqual(post["json"]["quality"], "medium")
        self.assertEqual(post["json"]["prompt"], "a test prompt")

    # -- queue Golf+ avatar serve + block endpoints -----------------
    def test_queue_golfplus_avatar_and_block_endpoints(self):
        self._minted("123")
        self._fake_golfplus_avatar()
        self.assertEqual(self._golfplus_avatar("123").status_code, 200)
        # Crew-only.
        r = self.client.get(
            "/api/cards/portrait-queue/123/golfplus-avatar",
            headers=self.h("456"))
        self.assertEqual(r.status_code, 403, r.text)
        self._crew(True)
        r = self.client.get(
            "/api/cards/portrait-queue/123/golfplus-avatar",
            headers=self.h("456"))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.content, self.PHOTO_PNG)
        self.assertEqual(r.headers["content-type"], "image/png")
        # An uploaded photo is NEVER served (404).
        self._minted("456")
        self.assertEqual(self._photo("456").status_code, 200)
        r = self.client.get(
            "/api/cards/portrait-queue/456/golfplus-avatar",
            headers=self.h("456"))
        self.assertEqual(r.status_code, 404, r.text)
        # No card at all: the block endpoint 404s.
        r = self._block("999", True)
        self.assertEqual(r.status_code, 404, r.text)

    # -- batch backfills Golf+ likenesses for minted players -------
    def test_batch_backfills_golfplus_likeness_for_minted_player(self):
        self._minted("123")
        self._fake_golfplus_avatar()
        self._crew(True)
        self._set_fake_key()
        self._fake_generate()
        r = self._process()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["scheduled"], 1)
        self.assertEqual(r.json()["backfilled"], 1)
        self.assertEqual(r.json()["players"][0]["discord_id"], "123")
        self.assertEqual(r.json()["players"][0]["source"], "golfplus")
        # Auto-run (Cayden, 2026-12-10): the backfill itself
        # scheduled the generation — it did not wait for the batch
        # loop or a crew tap.
        self.assertEqual(self.scheduled, [("123", False)])
        self._wait_batch_done()
        self.assertEqual(self._portrait_status("123"), "ready")

    # -- placed players get the `placed` flag, never a generation --
    def test_placed_upload_returns_placed_flag(self):
        uid = "777"
        self._place(uid)
        self._seed_profile(uid, "Placed")
        self._fake_stats(RANKS_PAYLOAD)
        self.assertEqual(self._mint(uid).status_code, 200)
        r = self._photo(uid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["placed"])
        self.assertEqual(r.json()["portrait_status"], "none")
        self.assertEqual(self.scheduled, [])
        self._fake_golfplus_avatar()
        r = self._golfplus_avatar(uid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["placed"])
        self.assertEqual(r.json()["portrait_status"], "none")
        # Card JSON carries the flag too; a normal player is False.
        card = self._card(uid)
        self.assertTrue(card["placed"])
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        r = self._photo()
        self.assertFalse(r.json()["placed"])
        self.assertFalse(self._card("123")["placed"])

    # -- portrait archive (Cayden, 2026-12-09) --------------------
    def test_successful_generation_writes_archive_file(self):
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        files = self._archive_files("123")
        self.assertEqual(len(files), 1)
        import re
        self.assertRegex(os.path.basename(files[0]),
                         r"^\d{8}T\d{6}Z-\d+\.png$")
        with open(files[0], "rb") as f:
            self.assertEqual(f.read(), self.PHOTO_PNG)
        gens = self._generations("123")
        self.assertEqual(len(gens), 1)
        self.assertEqual(gens[0]["archive_path"], files[0])
        # A second generation keeps its own file -- never
        # overwritten (history is the point).
        self.assertEqual(self._photo().status_code, 200)
        self.assertEqual(self._run_worker("123"), "ready")
        files2 = self._archive_files("123")
        self.assertEqual(len(files2), 2)
        self.assertNotEqual(files2[0], files2[1])
        for path in files2:
            with open(path, "rb") as f:
                self.assertEqual(f.read(), self.PHOTO_PNG)

    def test_archive_write_failure_does_not_fail_generation(self):
        # Point the archive at an unwritable location (a file, not
        # a dir): the generation still succeeds -- the blob is the
        # source of truth.
        blocker = os.path.join(self._archive_dir, "blocker")
        with open(blocker, "wb") as f:
            f.write(b"x")
        os.environ["PORTRAIT_ARCHIVE_DIR"] = os.path.join(
            blocker, "portraits")
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        self.assertEqual(self._portrait_status("123"), "ready")
        self.assertIsNone(self._generations("123")[0]["archive_path"])
        # The backfill picks it up once the dir is good again.
        os.environ["PORTRAIT_ARCHIVE_DIR"] = self._archive_dir
        self.assertEqual(run(main._backfill_portrait_archive()), 1)
        files = self._archive_files("123")
        self.assertEqual(len(files), 1)
        with open(files[0], "rb") as f:
            self.assertEqual(f.read(), self.PHOTO_PNG)
        # Idempotent: a second backfill writes nothing new.
        self.assertEqual(run(main._backfill_portrait_archive()), 0)
        self.assertEqual(len(self._archive_files("123")), 1)

    def test_archive_backfill_for_portrait_without_history(self):
        # A ready portrait predating the history table (Baron +
        # Goodknight live): no generation row at all. The backfill
        # records one (from the portrait's updated_at) and archives
        # the blob.
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        # Wipe the history row + file, as if the portrait predated
        # the history table.
        run(db._execute(self.db_path,
                        "DELETE FROM portrait_generations"
                        " WHERE guild_id = ? AND discord_id = ?",
                        (GUILD, "123")))
        for path in self._archive_files("123"):
            os.remove(path)
        self.assertEqual(self._generations("123"), [])
        self.assertEqual(run(main._backfill_portrait_archive()), 1)
        files = self._archive_files("123")
        self.assertEqual(len(files), 1)
        with open(files[0], "rb") as f:
            self.assertEqual(f.read(), self.PHOTO_PNG)
        gens = self._generations("123")
        self.assertEqual(len(gens), 1)
        self.assertEqual(gens[0]["archive_path"], files[0])

    def test_void_leaves_archive_file(self):
        self._minted("123")
        self.assertEqual(self._photo().status_code, 200)
        self._set_fake_key()
        self._fake_generate()
        self.assertEqual(self._run_worker("123"), "ready")
        files = self._archive_files("123")
        self.assertEqual(len(files), 1)
        self._crew(True)
        self.assertEqual(self._void("123").status_code, 200)
        self.assertEqual(self._generations("123"), [])
        # The archive preserves the voided generation even though
        # its history row is gone.
        self.assertTrue(os.path.exists(files[0]))
        with open(files[0], "rb") as f:
            self.assertEqual(f.read(), self.PHOTO_PNG)

# Unbind the imported base class so pytest does not collect ApiTestCase's whole
# suite a second time under this module. Each duplicate suite burns another
# ~50MB of temp DBs in /tmp's 512MB tmpfs and breaks full runs with
# "database or disk is full".
del ApiTestCase
