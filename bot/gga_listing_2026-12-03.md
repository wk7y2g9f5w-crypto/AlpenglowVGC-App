# GGA server listing — 2026-12-03 (read-only, Render shell, Alpenglow bot token)

> **CORRECTION (2026-12-04): this listing is INCOMPLETE.** It omits every channel the bot cannot view — the 🏢 Clubhouse category + #clubhouse, #moderator-only, and all 12 team channels. Discord's channels endpoint only returns channels the bot can see, and those are all locked (@everyone deny-view, no bot overwrite). Cayden's video (2026-12-04, workspace/user/media_library/video/b5/b53481990653085686ac159ff6628ff0edffd0a95be6082ba948d166e6ae68b7.mp4) shows all of them, and matches the remap spec exactly — **the Alpenglow remap was correct; the listing was blind, not GGA.** The member and role data below still stands (those endpoints are not view-filtered).

Guild: **Golf Geeks Association** (1494041887022121023). Nothing was changed — GET requests only.

## Members
- 77 total: **72 humans, 5 bots** (Apollo, sesh, Discohook Utils, AlpenglowVGC, Flight Bot)
- 68 humans hold **all three** gate roles (Pro + Accessible + Teams).
- Only 4 humans lack all three: **alumec** (Cayden, 636300639814549513), **bushido0714** (919616973271355422, server owner), **stpmike.** (1058436378746163240), **cartpathcarl** (1578231118442922014). No human is partially missing one.

## Roles (35, by position, high → low)
| pos | name | id | managed |
|---|---|---|---|
| 34 | admin | 1494110465855590450 | |
| 33 | caddy | 1534687475606491359 | |
| 32 | Masters Champion (ProTour) | 1535057477299732531 | |
| 31 | Masters Champion (Accessible) | 1536719091945971792 | |
| 30 | European Open Champion (ProTour) | 1535429239699013713 | |
| 29 | European Open Champion (Accessible) | 1536720215444946964 | |
| 28 | Americas Open Champion (ProTour) | 1535429734849323008 | |
| 27 | Americas Open Champion (Accessible) | 1536720879529103380 | |
| 26 | GGA Champion (ProTour) | 1535430589933690921 | |
| 25 | GGA Champion (Accessible) | 1536721208622452808 | |
| 24 | Players Champion (ProTour) | 1535448468053692527 | |
| 23 | Players Champion (Accessible) | 1536722645058592829 | |
| 22 | Apollo | 1494188632918200403 | bot |
| 21 | sesh | 1494320671789027442 | bot |
| 20 | Server Booster | 1525525837624115332 | bot |
| 19 | Discohook Utils | 1525658488162746371 | bot |
| 18 | Packers | 1574492546133139557 | |
| 17 | 49ers | 1574492819970592909 | |
| 16 | Browns | 1574493029820268584 | |
| 15 | Ravens | 1574493096295800882 | |
| 14 | Colts | 1574493159621132399 | |
| 13 | Vikings | 1574493304966615090 | |
| 12 | Bears | 1574493366022840452 | |
| 11 | Rams | 1574493514182434936 | |
| 10 | Cowboys | 1574493593433808997 | |
| 9 | Bills | 1574493779119964354 | |
| 8 | Dolphins | 1574493945889824908 | |
| 7 | Raiders | 1574494657436713180 | |
| 6 | **TourGuide** (Alpenglow bot) | 1578230144747700329 | bot |
| 5 | **Pro** | 1577382078465576990 | |
| 4 | **Accessible** | 1577382916412022965 | |
| 3 | **Teams** | 1577383398823960748 | |
| 2 | lfg | 1495444783177666741 | |
| 1 | lfs | 1536727777330339860 | |
| 0 | @everyone | 1494041887022121023 | |

**Bot position check:** TourGuide (pos 6) sits above Pro (5), Accessible (4), Teams (3) — the bot can hand out all three roles. No role drag needed. (Direct @me endpoints 400/403'd; roles read from the members list instead.)

## Channels (52 returned — INCOMPLETE, see correction above)
The API returned only the 52 channels the bot can view. Missing from this list but present in GGA (per the video): 🏢 Clubhouse category + #clubhouse, #moderator-only (under 📣 Announcements), and all 12 team channels under ⛳ GGA Teams (packers, cowboys, bears, vikings, 49ers, rams, colts, ravens, dolphins, bills, browns, raiders). True total: 9 categories, 57 channels — exactly the remap spec.
No channel overwrite references Pro, Accessible, or Teams — nothing is role-gated today.

- **server-hub** (type 20) — 1569501816553738336
- **⛳ Welcome** (1536670220796559430): start-here 1498117879684534272, server-rules 1498110821513826407, new-members 1494041888146325658, gga-profile-setup 1572327901674602577 (no overwrites — profile bot's channel)
- **🏌️ProTour** (1536667162142576741): protour-gameplay 1545630656707432538 (ann), protour-hall-of-fame 1494897086649336068, protour-trophy-case 1494896882395119748, protour-ryder-cup 1509714939521269802, protour-schedule 1494895787124195368, protour-settings 1494895082112028784, protour-witness 1499162693691768832, protour-announcements 1499142940948299938, protour-tournament-talk 1494896117773766776
- **📝 Text channels** (1494041888146325656): ace-holes 1543615044816998410, looking-for-game 1495147648204673125, looking-for-scramble 1536726997751832646, shirts-and-skins-pro-shop 1538310359318925402, squabbit-how-to 1546542055931515022, gga-announcements 1540989144908439552
- **🎙️Voice Channels** (1494041888146325657): voice-chat 1534620753134354672
- **📣 Announcements** (1495262139105935501): polls 1498333243853429
- **🏌️♂️ GGAccessible** (1522216584494579766): accessible-tournament-talk 1519441364608356492, accessible-announcements 1522723982598606869 (ann), accessible-witness-posting 1523629710041550868, accessible-schedule 1519441714958434446 (15 member allow-view overwrites), accessible-ryder-cup 1543934814699266109, accessible-settings 1519441973688139776 (ann, 14 member allow-view overwrites — f0zz is on schedule but NOT settings), accessible-fedex-points 1519442254715027687 (ann), accessible-trophy-case 1519442390920986868 (ann), accessible-gameplay 1519442741325467728 (ann), accessible-hall-of-fame 1519443057567600801
- **⛳ GGA Teams** (1544453764608688218): teams-announcements 1544832794147028992, teams-tournament-talk 1544758508724166667, teams-witness 1575834446425231450, teams-standings 1576284300385460265, teams-scoreboard 1544454451778158602, teams-schedule 1549232339186614313 (ann), teams-settings 1549552542554263623 (ann), teams-registration 1547789648083030056, teams-rules-and-gameplay 1547955215351812187. (Most carry a Flight Bot member overwrite, allow 1049600.)
- **GGA Qualifier Tour** (1560375952197025934): qualifier-trophy-case 1561226807313956925 (ann), qualifier-tournament-talk 1560375170898731188, qualifier-settings 1560376575185133600

## What this means for the gate map (for Cayden's confirmation)
- Grandfathering grant = 4 people only (alumec, bushido0714, stpmike., cartpathcarl) — everyone else already has all three roles.
- The 12 team channels, #clubhouse, and #moderator-only are already locked — the gate map must SKIP them (like Alpenglow's map does), not re-lock them.
- Member overwrites on accessible-schedule / accessible-settings and Flight Bot overwrites on Teams channels must be preserved by the merge (setup_gate.py already does this for Alpenglow).
- Open questions: gate button channel (#gga-profile-setup already has the profile bot's button), anything to leave open to everyone, #gate-status board in GGA.
