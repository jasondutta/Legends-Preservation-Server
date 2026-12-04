# 3. Features

This page explains what the Legends Preservation Server adds to Star Trek Legends.

The server runs on your own PC and provides local versions of selected online game services. Some features are simulations, so they may not behave exactly like the original service.

## Single-player experience

The original single-player experience remains available when using Legends Preservation Server. Existing single-player modes and progression systems work using the installed game files and do not require modifications to the game client. Unless otherwise stated below or in the Known Bugs and Limitations document, these features are available and function as expected.

- **Tutorial mode** – Available when starting a new game or when no existing game registry data is detected.
- **Missions / Story mode** – All story missions are playable, including cutscenes, dialogue, text and progression. All three difficulty levels are available, with subsequent difficulties unlocked by clearing the preceding one.
- **Shuttlecraft missions** – All three difficulty levels are available once unlocked. Missions continue to generate idle resource earnings.
- **Operations** – Daily rotating operations are available for earning resources and Latinum. Only the new-player event is currently playable.
- **Survival** – Ongoing dungeon-style gameplay, with skill progression and Survival Credits.
- **Summon** – Randomised character summoning, providing a chance to add special characters to your crew.
- **Collections** – Rewards for summoning specific groups of characters.
- **Crew** – View and manage your crew. Character levelling, rank-ups, skill upgrades and unlocks, equipment and particles all function as expected.
- **Daily rewards** – Daily login rewards, including summoning orbs.
- **Bridge** – Customise the bridge to provide additional effects during battles.
- **Goals and achievements** – Daily tasks reward resources and Latinum. Achievements can also award characters and Latinum.
- **Store** – The Quark Store continues its daily rotation, including randomised tokens and the Daily Special. The other standard store windows are also available. See the Alliance Store section below for details of its separate local rotation.
- **Events** – The new-player event is playable and allows you to summon Geordi. Other events are not currently available.

## PvP

### Opponents and leaderboard

The server maintains a persistent global leaderboard population of **3,000 synthetic entries**. Of these, **200 are combat-ready bots** with generated teams and can be selected for player matchmaking, background bot-versus-bot battles and passive-defence attacks. The remaining **2,800 are leaderboard-only entries**: they retain their identity and progression data but do not have generated teams and cannot be selected as combat opponents.

Bot identities, names, normal Medals, Season Points and relevant history are saved, so the population persists across sessions. The combat cohort is selected around the player's normal Medal total and receives a Gaussian Medal distribution with a standard deviation of 15% of that total (minimum 50 Medals). The distribution is centred on the player's Medal total and capped at 120,000. Combat teams are generated from the native character, skill, gear and TeamComp data in your installed game files. The PvP difficulty setting changes the native progression profile used to generate combat teams; it does not change Medal-based matchmaking.

The leaderboard can continue to move while you are away. Background synthetic activity is an approximation of leaderboard movement; it does not run the full game combat engine:

- Combat-ready bots can battle each other in the background.
- Only the attacking bot receives a normal Medal change and a Season Point award; the defending bot's normal Medals and Season Points remain unchanged.
- When the player-protection condition is enabled, both bots must be below your current Season Points to be eligible. The attacker's award is capped at your score, and the defender is still subject to the eligibility ceiling even though it receives no award.
- Background activity is limited and pauses after an extended period without game activity.
- Normal activity attempts five bot-versus-bot battles every 15 minutes. After more than two inactive days the batch is reduced to one; after more than three inactive days it pauses. An established-account startup has a separate batch of 20 battles.

The original game's matchmaking formula is not known. The preservation server uses its own global Medal-based approach to offer a mixture of easier, similar and harder opponents. It compares normal Medal totals across the 200 combat-ready bots, without restricting candidates to your current league or using player level or team power as matchmaking inputs. The similarity band is 20% of your normal Medal total, with a minimum of 50 Medals; candidate categories use weighted easier/similar/harder selection (30% / 40% / 30%), with unavailable categories omitted.

### Passive defence results

Once PvP is unlocked, passive defence generates **up to 20 results per UTC date**, within a bounded cycle of at most four days (80 results total). The first eligible date starts the cycle; it does not replay an unlimited backlog of historical dates.

- The attackers are selected from the 200 combat-ready bots.
- The current implementation records these as successful player defences.
- You can claim the Power Core rewards in the game.
- These simulated defences do not increase or reduce your normal PvP Medals or Season Points.
- Passive attacks use a separate player-loss setting, currently set to 0%, so the default simulation records successful player defences.

The server processes missed dates during startup, so a long period without running the server can result in more than five pending defence results being added at once. Restarting again on the same UTC date does not generate another batch for that date.

## Alliance

### Your local Alliance

The preservation server creates a local Alliance when the player explicitly selects **Create** in the game's Alliance menu. Alliance creation unlocks at **account level 10**. The new Alliance has **30 members**:

- You are the human player and Leader.
- The other **29 members are computer-controlled**.

The server does not add bots automatically before an Alliance is created. New players must reach level 10 and create an Alliance to receive the 29 simulated members.

This is a simulated Alliance. There are no other live players connected to it. If a returning player already belongs to an Alliance from an earlier game session, that Alliance is preserved and its existing members are not controlled by the preservation server. They will not fight or carry out simulated raid attacks for the player. To use the local bot roster, the player must leave the existing Alliance and explicitly create a new local one.


### Managing your Alliance

The Alliance roster supports the usual local management actions:

- The Leader can edit the Alliance name, public/private setting, minimum level and emblem.
- Members can be promoted or demoted according to the rank hierarchy. The Leader can promote bots to Officer, but this only changes their displayed rank; it does not change their simulated activity or give them additional abilities.
- Higher-ranked members can manage members below their own rank.
- Members can be muted and unmuted. The mute state is saved with the Alliance.
- Members can be kicked from the Alliance. Kicking a bot removes its profile from the active bot roster. It will not try to rejoin and will not be automatically replaced.
- If you kick all 29 bots, the Alliance remains active with you as its only member. No replacement bots will join.

You can leave your Alliance at any time. When you do, the server archives the complete Alliance state and its bot roster in `server/alliance_archive.json`, then clears the active Alliance files. You can create a new local Alliance afterwards, provided your account has reached level 10.

The archive is cumulative: each departure adds a new entry rather than overwriting previous entries. Archived Alliances are retained as local history; they cannot be searched for or rejoined through this server. Keep the archive file if you want to retain that history.

### Raid activity while you are away

The computer-controlled members can take part in raids while the game is closed.

When you start the server again, it fills in activity from the time you were away. Attacks are given different timestamps so the activity feed does not show everything happening at once.

The amount of activity is limited:
- Each 24-hour period away allows a random number of attacks between **30 and 60**.
- The simulation stops adding attacks when the raid reaches its current target of **150 points**.

### Focus a raid node

When you choose a focus node, each simulated attack has:
- A **70% chance** of targeting the node you selected.
- A **30% chance** of targeting another unfinished node, when one is available.

This means the other members usually follow your focus, but they do not all attack the same place every time.

### Weekly raid rotation

The game contains 20 raid definitions. The preservation server arranges them into a shuffled 20-week cycle, so each raid appears once before a new cycle is created.

If your PC is switched off across a weekly change, the server updates the rotation when it starts again. Any simulated offline activity is then applied to the raid you will see in the game.

The Alliance activity feed can show the simulated members' messages and actions. You can post messages and emojis, but the other members are not real people and cannot reply like live players.

## Alliance Store

The Alliance Store has a shuffled selection of offers that stays consistent when the server restarts.

- The Alliance Store rotation is separate from the main Quark Store.
- The launcher creates a local key to keep the Alliance Store selection consistent.
- Regenerating that key starts a new Alliance Store rotation.
- It does not change the main Quark Store.

Keep the key file private. Do not regenerate it unless you want to reset the Alliance Store rotation.

## Difficulty settings

The launcher has two separate difficulty settings:

- **PvP battles** changes the progression profile used for generated PvP opponents.
- **Alliance raids** changes the progression profile used for generated raid opponents.

Both settings range from **0.5× to 1.5×**, with **1.0×** as the default.

A higher setting can produce much stronger opponents. These settings are experimental, so try the default first and adjust them if needed.

## Your data stays on your PC

The game API and HTTPS service run locally on your computer. The current implementation has no configured remote preservation server or analytics service.

Supported game state, PvP results, Alliance activity and Store rotation data are saved locally so they can be used again next time.

Steam is separate and may still connect to its own services. Local account files, registry backups, certificates and logs can contain private information, so keep them safe and do not share them publicly.

## Steam achievements

During project testing, Steam achievements continued to work while using the local preservation server. The game executable and client code did not need to be modified for that observed result.

This is a test result, not a guarantee that every achievement or Steam setup will behave in exactly the same way.

## What this project does not do

- It does not provide the Star Trek Legends game.
- It does not connect you to other players using the preservation server.
- It does not recreate every part of the original online service.
- It does not guarantee that every feature will work exactly as it did before.

The aim is to keep selected parts of the game usable and provide a local alternative for features that depended on the original online service.

## Reporting an Error

If the game repeatedly displays the **Online Connection Failed** message after restarting, please report the problem by [creating a new issue on the project's GitHub page](https://github.com/jasondutta/Legends-Preservation-Server/issues).

Include a description of what you were doing when the error appeared, which feature you were using, and whether the problem happens consistently.

Please do not include personal information, passwords, account credentials, authentication tokens, or other sensitive information in your report.

## About development

Legends Preservation Server is led and directed by a Star Trek fan and developer. The project owner researched the game's behaviour, set the preservation goals, made the design decisions and tested the implementation.

ChatGPT provided substantial development assistance, including architecture discussions, analysis, code generation, debugging and documentation. The project owner directed and reviewed that work and carried out the practical testing.

For source code, technical details and contribution information, see the [Developer resources](../developer/README.md).
