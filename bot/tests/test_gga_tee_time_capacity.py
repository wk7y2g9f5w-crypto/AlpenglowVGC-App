"""GGA Teams tee times: one scramble team, four mixed singles."""
import os, sys, tempfile, types, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from src import db, teesheet as ts
from src.cogs import scoring, teetimes as ttmod

class Resp:
    def __init__(self): self.sent=[]
    async def send_message(self, content=None, **kw): self.sent.append((content,kw))
    async def send(self, content=None, **kw): self.sent.append((content,kw))
class Chan:
    def __init__(self): self.sent=[]
    async def send(self, content=None, **kw): self.sent.append((content,kw))

class Capacity(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.db=os.path.join(self.tmp.name,"t.db")
        await db.init_db(self.db); self.chan=Chan()
        self.bot=types.SimpleNamespace(db_path=self.db,get_channel=lambda i:self.chan,
                                       get_guild=lambda i:None,add_view=lambda v:None)
        self.tid=await db.create_tournament(self.db,"12345","Teams","mixed",18,
            "Course",",".join(["4"]*18),None,"99",start_date="2099-01-01",
            end_date="2099-01-10",league="gga_teams",team_scoring="cumulative",
            rounds=[{"format":"scramble"},{"format":"strokeplay"}])
        self.teams={}
        for uid in "12345":
            await db.upsert_player(self.db,uid,f"P{uid}")
            await db.set_golfplus_handle(self.db,uid,f"Handle{uid}")
            team=await db.create_team(self.db,self.tid,f"Team {uid}",uid)
            await db.add_team_member(self.db,team,uid); self.teams[uid]=team
            await db._execute(self.db,
              "INSERT INTO scorecards (tournament_id,round_number,team_id,holes_json,total,status,submitted_at) VALUES (?,?,?,?,?,?,?)",
              (self.tid,1,team,"[4]",4,"verified",db.utcnow_iso()))
        await db.sync_automatic_registrations(self.db)
    async def asyncTearDown(self): self.tmp.cleanup()
    def interaction(self,uid):
        return types.SimpleNamespace(client=self.bot,guild_id=12345,channel_id=777,
          channel=self.chan,user=types.SimpleNamespace(id=int(uid),display_name=f"P{uid}"),
          response=Resp(),followup=Resp(),guild=None)
    async def create(self,uid,round=1,max_players=1):
        cog=ttmod.TeeTimes(self.bot); i=self.interaction(uid)
        await ttmod.TeeTimes.tee_time_create.callback(
            cog,i,date="2099-01-02",time="12:00",tournament=self.tid,
            label=f"R{round}-{uid}",max_players=max_players,round=round)
        return i
    async def test_discord_scramble_and_mixed_singles(self):
        i=await self.create("1",1,8); self.assertIn("only team",i.response.sent[0][0])
        sheet=(await db.list_tee_times(self.db,self.tid))[0]
        self.assertEqual(sheet["max_players"],1)
        self.assertEqual((await db.get_tee_time_players(self.db,sheet["id"]))[0]["team_id"],self.teams["1"])
        # Separate team request and DB team join both refused.
        i=self.interaction("2"); await ttmod.request_join_flow(i,sheet["id"])
        self.assertIn("one 3-player team",i.response.sent[0][0])
        self.assertEqual(await db.join_tee_time_as_team(self.db,sheet["id"],"2",self.teams["2"]),"full")
        self.assertFalse(any("Request:" in (b.label or "") for b in ttmod.TeeTimeView(
            self.tid,[{**sheet,"gga_round_format":"scramble"}]).children))
        # R2 client max ignored; requests from other teams can fill to 4.
        i=await self.create("1",2,1); self.assertIn("regardless of team",i.response.sent[0][0])
        singles=[x for x in await db.list_tee_times(self.db,self.tid) if x["round_number"]==2][0]
        self.assertEqual(singles["max_players"],4)
        for uid in "234":
            self.assertEqual(await db.join_tee_time(self.db,singles["id"],uid),"ok")
        self.assertEqual(await db.join_tee_time(self.db,singles["id"],"5"),"full")
        self.assertEqual(await db.join_tee_time(self.db,singles["id"],"8"),"not_team_member")
    async def test_repair_and_legacy_unchanged(self):
        scramble=await db.create_tee_time(self.db,self.tid,"S","2099-01-02T12:00:00+00:00",2,"1",None,1)
        singles=await db.create_tee_time(self.db,self.tid,"R2","2099-01-03T12:00:00+00:00",1,"1",None,2)
        await db._execute(self.db,"UPDATE tee_times SET max_players=2 WHERE id=?",(scramble,))
        await db._execute(self.db,"UPDATE tee_times SET max_players=1 WHERE id=?",(singles,))
        report=await db.repair_gga_teams_tee_time_capacities(self.db)
        self.assertEqual(report["scramble_fixed"],1); self.assertEqual(report["strokeplay_fixed"],1)
        self.assertEqual((await db.get_tee_time(self.db,scramble))["max_players"],1)
        self.assertEqual((await db.get_tee_time(self.db,singles))["max_players"],4)
        # Legacy alt-shot still two teams.
        tid=await db.create_tournament(self.db,"12345","Alt","alt_shot",18,"Course",None,None,"99")
        teams=[]
        for uid in "12":
            team=await db.create_team(self.db,tid,f"A{uid}",uid); await db.add_team_member(self.db,team,uid); teams.append(team)
        sheet=await db.create_tee_time(self.db,tid,"A","2099-01-02T12:00:00+00:00",2,"1",None,1)
        self.assertEqual(await db.join_tee_time_as_team(self.db,sheet,"1",teams[0]),"ok")
        self.assertEqual(await db.join_tee_time_as_team(self.db,sheet,"2",teams[1]),"ok")

    async def test_discord_scramble_teammates_cover_submit(self):
        tid=await db.create_tournament(self.db,"12345","Covered","mixed",18,
            "Course",",".join(["4"]*18),None,"99",league="gga_teams",
            team_scoring="cumulative",
            rounds=[{"format":"scramble"},{"format":"strokeplay"}])
        await db.set_tournament_status(self.db,tid,"in_progress")
        team=await db.create_team(self.db,tid,"Raiders","1")
        for uid in "123": await db.add_team_member(self.db,team,uid)
        await db.sync_automatic_registrations(self.db)
        sheet=await db.create_tee_time(self.db,tid,"R1","2020-01-02T12:00:00+00:00",1,"1",None,1)
        self.assertEqual(await db.join_tee_time_as_team(self.db,sheet,"1",team),"ok")
        tt=await db.get_tee_time(self.db,sheet)
        self.assertTrue(await db.tee_time_teammates_cover(self.db,tt))
        self.assertFalse(await db.tee_time_teammates_cover(self.db,tt,round_number=2))
        i=self.interaction("1")
        await scoring._save_scorecard(self.bot,i,tid,sheet,"1","1",team,[4]*18,1)
        self.assertIn("Auto-verified",i.followup.sent[0][0])
        card=await db.find_scorecard(self.db,tid,team_id=team,tee_time_id=sheet,round_number=1)
        self.assertEqual(card["status"],"verified"); self.assertEqual(card["awaiting_witness"],0)
