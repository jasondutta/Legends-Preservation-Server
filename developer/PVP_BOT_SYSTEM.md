# PvP Bot Population and Synthetic Activity

**Last reviewed:** 4 December 2026

This document records the current PvP bot architecture, the changes made to expand the leaderboard population, the matchmaking changes, and the behaviour found during the synthetic-activity audit. It is intended as a durable developer reference; it does not claim that every remaining design risk has been resolved.

## 1. Population architecture

The PvP system maintains a canonical population of **3,000 persistent synthetic identities** in `server/pvp_bots.json`.

The population is divided by role:

| Role | Count | Purpose |
| --- | ---: | --- |
| Combat-ready | 200 | Active matchmaking, synthetic bot-versus-bot battles and passive-defence attackers |
| Leaderboard-only | 2,800 | Global leaderboard population; no generated combat team |
| **Total** | **3,000** | Persistent synthetic population |

The 200 combat-ready bots are part of the 3,000, not an additional population.

The separation avoids generating and storing full character teams for thousands of bots that are only needed as leaderboard entries. The population-only records retain their identity and progression data but do not receive `units`, gear, accessories, bridge or combat-stat fields.

The roster is persistent. Bot IDs and names are retained across restarts, along with normal Medals, Season Points, league/rank data and bounded opponent history. Roster persistence uses an atomic temporary-file replacement.

## 2. Population generation and migration

The population target is configured through `PVP_LEADERBOARD_BOT_COUNT = 3000`; the combat subset is configured through `PVP_ROLLING_COMBAT_BOT_COUNT = 200`.

Population maintenance:
- Fills the roster to the configured target.
- Selects the 200 identities whose existing normal Medal totals are closest to the human player's normal Medal total, using user ID as a stable tie-break.
- Marks those identities as combat-ready and the other 2,800 as leaderboard-only. The cohort can change as the player progresses; when the Medal anchor changes by the configured threshold or the player changes league, the server can promote nearer identities and return the previous cohort to population-only duty.
- Applies the deterministic Gaussian Medal distribution to the selected combat cohort. The remaining population retains its broad leaderboard Medal distribution unless promoted into the combat cohort.
- Assigns every bot a deterministic player level from its own normal Medal league and position; the human player's level is not used as a bot-level input.
- Generates teams only for the combat-ready subset. PvP feature access remains subject to the game's unlock rules.
- Removes combat-team fields from leaderboard-only entries while retaining their league-assigned player levels.
- Preserves existing identities and progression when the roster is loaded.
- Uses a versioned combat Medal distribution configuration so a version change triggers a controlled rebalance.

The combat Medal distribution is version 1. The 200 combat bots are selected around the player's normal Medal total and assigned a deterministic Gaussian distribution. Omega 1 and Omega 2 are rank overlays, not additional normal Medal bands.

## 3. Matchmaking changes

The previous same-league restriction was removed after confirming that the game's PvP leaderboard is global rather than separated into independent league leaderboards.

Active matchmaking now considers eligible combat-ready bots across normal leagues. It does not use league boundaries to determine similarity.

The suitability band is:

```python
similar_band = max(50, int(player_medal * 0.20))
```

Candidate categories remain:
- Easier: bot Medal is below `player_medal - similar_band`.
- Similar: absolute Medal difference is within the band.
- Harder: bot Medal is above `player_medal + similar_band`.

The weighted selection remains 30% easier, 40% similar and 30% harder. Empty categories are omitted and the remaining weights are normalised.

Population-only bots and combat bots without a usable team are excluded. Existing repeat-opponent protection remains in place, with a five-opponent history limit and an oldest-entry eviction/retry path when the candidate pool is exhausted.

A bot's league is still derived from its normal Medal total for rank and league-related data. Its league does not restrict its eligibility for active matchmaking.

## 4. Normal Medals and seasonal Season Points

The system keeps two progression values separate:

- **Normal Medals** are permanent PvP progression.
- **Season Points** are temporary progression for the current 14-day season.

Season rollover resets and reinitialises Season Points; it does not reset or replace permanent Medals, bot identities or the persistent roster.

Season starting baselines are assigned according to the effective seasonal league. Omega 1 and Omega 2 are assigned using the player's position in the combined player-plus-bot normal Medal ranking:
- Omega 1: positions 1–30.
- Omega 2: positions 31–500.
- Other positions: ordinary Medal leagues.

The displayed rank anchor is not used to determine the Omega position.

## 5. Active synthetic bot-versus-bot activity

Active synthetic simulation is implemented in `pvp_simulator.py` and orchestrated by `server.py`.

Current configuration in `pvp.py`:

| Setting | Current value | Behaviour |
| --- | ---: | --- |
| `PVP_SYNTHETIC_STARTUP_BATTLES` | 20 | Forced startup batch for an established account |
| `PVP_SYNTHETIC_BATTLES_PER_UPDATE` | 5 | Normal batch size |
| `PVP_SYNTHETIC_INTERVAL_SECONDS` | 900 seconds | Minimum interval between normal batches (15 minutes) |
| `PVP_SYNTHETIC_ACTIVITY_REDUCED_DAYS` | 2 | After more than two inactive days, normal batch size is reduced |
| `PVP_SYNTHETIC_ACTIVITY_PAUSE_DAYS` | 3 | After more than three inactive days, normal simulation pauses |
| `PVP_MATCHED_HISTORY_LIMIT` | 5 | Active matchmaking recent-opponent history |
| `PVP_SYNTHETIC_REPEAT_OPPONENT_ATTACKS` | 5 | Synthetic PvP recent-opponent history; a bot's history ages only when it makes outgoing attacks |

Normal activity is based on the later of the last recorded PvP activity and general game-client activity. General client activity is persisted at most once every five minutes.

For a normal scheduled update:
- Five bot-versus-bot battles are simulated while the player has been active recently.
- After more than two days without activity, the batch is reduced to one.
- After more than three days without activity, simulation pauses and advances its timestamp rather than replaying a backlog.
- A batch is not run more frequently than the 15-minute interval.
- The player must have unlocked PvP, and simulation is skipped while the player is in a battle.

The established-account startup path is separate: it explicitly requests a forced batch of 20 battles. This forced startup batch bypasses the normal inactivity and interval checks, but still observes the PvP unlock and in-battle guards.

### Synthetic battle scoring and player protection

Only bots whose Season Points are strictly below the player's current Season Points are eligible for active synthetic battles. Bots at or above the player's score are not selected.

For each simulated result:
- Only the attacker receives a Season Point award. The defender receives no Season Points, and its score remains unchanged.
- The attacker's award depends on the outcome: an attacker win awards 50 Season Points; an attacker loss awards 35, 25, 15 or 5 according to the simulated defender survivors.
- When the player-protection condition is enabled, both the attacker and defender must have Season Points strictly below the player's current Season Points to be eligible for the battle. The attacker's award is also capped at the player's current score. The defender remains subject to the eligibility ceiling even though its score is not changed.
- Only the attacker receives the normal Medal change. The defender's normal Medals are unchanged.
- The player's normal Medals and Season Points are not modified by the bot-versus-bot result.

Each generated synthetic battle is also appended to the local pvp_synthetic_battles.log. Every new entry begins with a local, timezone-aware ISO-8601 timestamp, followed by its battle number, outcome, attacker/defender details and separator. Existing entries are not retroactively timestamped.

The simulator does not create player-facing battle logs for these background bot-versus-bot results. It retains a compact, attack-count-based recent-opponent history. When A attacks B, both bots record the encounter. B's record of A ages only when B makes subsequent outgoing attacks; incoming attacks against B do not age that history. Once A has aged out of B's recent history, B may select A again, but the rematch is not forced.

Opponent selection samples candidate attackers and defenders with a bounded number of attempts rather than constructing every possible directed pair. This avoids the previous quadratic pair-list construction as the combat population grows. If no eligible pair is found within the bounded attempts, that simulation slot is skipped rather than triggering an exhaustive scan.

## 6. Passive-defence simulation

Passive defence is separate from active bot-versus-bot simulation. It runs during established-account startup and uses a bounded UTC-date cycle.

Current configuration in **pvp.py**:

| Setting | Current value | Behaviour |
| --- | ---: | --- |
| PVP_DAILY_DEFENSE_ATTACK_COUNT | 20 | Maximum results generated for one UTC date |
| PVP_DAILY_DEFENSE_INITIAL_BACKLOG | False | Do not infer or generate historical activity before the first eligible cycle |
| PVP_PASSIVE_DEFENSE_MAX_PER_DAY | 20 | Per-date result cap |
| PVP_PASSIVE_DEFENSE_MAX_DAYS | 4 | Maximum dates in one cycle |
| PVP_PASSIVE_DEFENSE_MAX_TOTAL | 80 | Absolute result cap for one cycle |
| PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE | 0.0 | Human-player loss probability; currently 0% |

The cycle begins on the first eligible UTC date after the player has unlocked PvP (level 8). It processes no more than four UTC dates and no more than 20 results per date, for a maximum of 80 results in one cycle. The server persists the cycle start, last processed date, per-day counts and total generated count. Restarting on the same UTC date does not generate a duplicate daily batch.

This is deliberately bounded. A long period without running the server cannot cause an unlimited historical catch-up. The initial backlog setting is disabled, so the server does not inspect old logs or invent passive activity for dates before the first eligible cycle.

The current implementation:
- Selects attackers only from the 200 combat-ready bots.
- Selects distinct attackers within each generated day's batch.
- Uses the player's saved defence snapshot to construct the defending team and its power.
- Resolves the passive result using the team-power model, with the player-loss probability controlled independently from the active bot-versus-bot simulator.
- Applies the resulting normal Medal change to the synthetic attacker only.
- Awards Season Points to the synthetic attacker according to the simulated result, subject to the player's current Season Points cap.
- Leaves the human player's normal Medals and Season Points unchanged.
- Records player-facing passive-defence logs for the game client.

### Pending passive-result retention

Unread defence losses and claimable defence wins are protected from ordinary resolved-log pruning so that pending client interactions are not silently discarded. There is no separate fixed cap on the number of pending unread/unclaimed defence records. The four-day/80-result limit bounds each cycle, but it does not by itself establish a permanent lifetime cap if a player repeatedly leaves results pending across multiple cycles.



## 7. Persistence and request-path considerations

- The bot roster is stored separately from the shared player PvP state.
- Saving PvP state also persists the canonical bot roster.
- Active synthetic simulation is called from the PvP request path and from established-account startup.
- Passive-defence simulation is performed during startup so the resulting logs are available when the player opens PvP.
- The seasonal leaderboard is built from the same persistent roster and includes the human player.
- The leaderboard-only population is not eligible for combat selection.

A leaderboard request can initialise or refresh season/population data through the existing service path. Synthetic battle simulation itself is not performed as an unbounded leaderboard-page operation.

## 8. Offline roster regeneration and validation

The maintenance utility **developer/regenerate_pvp_bots.py** performs a deliberate full roster rebuild using the same distribution helper as the live service.

It:
1. Reads the existing canonical roster and rejects invalid or duplicate bot identities.
2. Reads the player's normal Medal anchor from **server/pvp_state.json** (the nested **updated.pvp.medal** value, with a defence-snapshot fallback).
3. Selects 200 bots closest to that Medal anchor, using a stable user-ID tie-break.
4. Applies the deterministic Gaussian combat Medal distribution (15% standard deviation, minimum 50, recentered mean and 120,000 cap).
5. Assigns every bot a deterministic player level from its own resulting normal Medal league and position.
6. Generates complete combat teams only for the selected 200 bots using the installed game's bindata and the configured PvP power modifier.
7. Removes combat-team fields from the other 2,800 population-only bots.
8. Validates the complete proposed roster before writing.
9. On a real run, creates a timestamped byte-for-byte backup and atomically replaces the roster.

The utility has a **--dry-run** mode that performs generation and validation without writing files. A real run requires the exact interactive confirmation **REGENERATE**, unless **--yes** is supplied. The server must be stopped before a real run.

Example:

~~~powershell
$env:LEGENDS_BINDATA_PATH = "I:\SteamLibrary\steamapps\common\Star Trek Legends\StarTrek Steam\Star Trek_Data\StreamingAssets\AssetBundles\Windows\WindowsRed"
python developer/regenerate_pvp_bots.py --dry-run
python developer/regenerate_pvp_bots.py
~~~

The dry-run report includes the combat Medal range and mean, team-power range and average, population Medal range, league counts and validation result. A successful real run reports the backup path.

Validation includes:
- Exactly 3,000 roster entries, 200 combat and 2,800 population-only.
- Numeric Medals and league values consistent with the Medal boundaries.
- Every bot's level within its league-specific range.
- No generated combat-team fields on population-only bots.
- Four units on every combat team.
- Four matching attack and defence assignments.
- Positive character power and a team-power total equal to the sum of character power.
- Valid gear, accessory and bridge structures.

The utility does not use the human player's player level as a matchmaking or bot-level input. It recalculates the normal Medal distribution, league-based levels and combat teams, so it is a full roster regeneration rather than a team-only refresh. The original roster is retained as a timestamped backup.

## 9. Test coverage and verification status

The project maintains its own Python `unittest` suite under **developer/tests/**. These tests are project-authored diagnostic and regression checks; they are not supplied, generated or maintained by GitHub.

Run the suite from the repository root with:

~~~powershell
python -m unittest discover -s developer/tests -v
~~~

The tests cover selected server components and behaviours, including PvP population handling, matchmaking, simulation and other targeted regression scenarios. Coverage is not exhaustive: a passing test run confirms only the scenarios exercised by the tests. It does not establish that every game feature works correctly, and in-game testing is still needed for client/server compatibility and presentation.

GitHub Actions may provide a Windows runner to execute the same project-maintained tests. GitHub is only providing the automation environment; the test code and its expected behaviour belong to this project.

## 10. Relevant source files

| File | Responsibility |
| --- | --- |
| `pvp.py` | Persistent roster, population maintenance, matchmaking, passive attacker selection, ranks and season calculations |
| `pvp_simulator.py` | Pure bot-versus-bot battle simulation and Season Point changes |
| `server.py` | Startup orchestration, activity timestamps, active simulation scheduling and passive-defence processing |
| `developer/tests/test_pvp_population_scaling.py` | Population and combat-subset tests |
| `developer/tests/test_pvp_matchmaking.py` | Global Medal-based matchmaking tests |
| `developer/tests/test_pvp_simulator.py` | Synthetic battle scoring and player-protection tests |

## 11. Large combat populations: unvalidated configuration

The canonical leaderboard population is currently 3,000, while the normal active combat subset is 200. The code clamps the active combat count to the total population: if the configured active count is greater than the population, the effective value is reduced to the population size and the adjustment is reported in the server log.

**Do not assume that setting all 3,000 bots to active is tested or production-ready.** The current project has not validated a 3,000-combat-bot configuration. Activating that many bots would require generating and retaining full teams for every active bot, increasing memory use, roster JSON size and persistence work. Larger populations may also increase opponent-selection retries and synthetic simulation processing. If the battle budget or logging volume is increased alongside the population, log writing and disk usage can grow substantially. Performance, storage and long-running stability must be measured before treating 3,000 active bots as supported.

The launcher GUI does not expose a 3,000-bot setting, and this documentation does not recommend changing the value for normal use.


## League-based player levels and progression limitation

Every synthetic bot receives a deterministic but varied player level based on its own normal PvP Medal league and position within that league. Bronze 1 strongly favours level 8 (70%), then levels 9–10 (20%) and level 11 (10%). Higher leagues progressively receive higher levels; level 99 is available from Gold 2.

The human player's current player level is not used to generate bot levels or combat teams and is not a matchmaking input. Matchmaking continues to use normal Medals and the Gaussian combat cohort only.

The 200 combat bots are selected by proximity to the human player's normal Medal total. Their Medal totals are distributed around that anchor using a Gaussian distribution with a 15% standard deviation (minimum 50 Medals). The remaining 2,800 bots retain the broad leaderboard population and do not receive generated teams.

**Player-level progression limitation:** bots can gain or lose normal Medals and can gain Season Points through synthetic PvP activity. Their league and assigned player level can therefore change when the roster is regenerated. However, bots cannot independently increase their player level during normal operation. XP also comes from missions, events, raids and other activities that are not simulated per bot. The project deliberately does not run 3,000 independent player simulations; bot player levels are therefore static between roster regenerations. This is an intentional scale limitation.
