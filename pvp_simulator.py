"""Pure, lightweight simulation of synthetic PvP leaderboard activity."""

import random



# ----------------------------------------------------------------------
# Simulation configuration
# ----------------------------------------------------------------------
LOSER_SEASON_POINTS = {1: 35, 2: 25, 3: 15, 4: 5}



# ----------------------------------------------------------------------
# Value normalisation and team strength
# ----------------------------------------------------------------------
def _integer(value, default=0):
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return default


def team_strength(bot):
    """Return the generated team's power, with a unit-power fallback."""
    power = _integer(bot.get("team_power"), 0)
    if power > 0:
        return power

    units = bot.get("units", {})
    values = units.values() if isinstance(units, dict) else units if isinstance(units, (list, tuple)) else ()
    return sum(max(0, _integer(unit.get("power"), 0)) for unit in values if isinstance(unit, dict))



# ----------------------------------------------------------------------
# Matchmaking and result probability
# ----------------------------------------------------------------------
def win_probability(first, second, minimum=0.10, maximum=0.90):
    """Estimate a result from team power, with a small Medal-based influence."""
    first_power = team_strength(first)
    second_power = team_strength(second)
    power_total = first_power + second_power
    power_edge = (first_power - second_power) / power_total if power_total else 0.0

    first_medal = max(0, _integer(first.get("medal")))
    second_medal = max(0, _integer(second.get("medal")))
    medal_edge = max(-0.10, min(0.10, (first_medal - second_medal) / 10000.0))

    probability = 0.50 + (0.40 * power_edge) + medal_edge
    return max(float(minimum), min(float(maximum), probability))



# ----------------------------------------------------------------------
# Match history and battle simulation
# ----------------------------------------------------------------------
def _record_match(bot, opponent_id, timestamp, history_limit):
    matched = bot.setdefault("matched", {})
    if not isinstance(matched, dict):
        matched = {}
        bot["matched"] = matched
    matched[str(opponent_id)] = {"ts": int(timestamp)}

    rows = sorted(
        (
            (str(key), _integer(value.get("ts")) if isinstance(value, dict) else 0)
            for key, value in matched.items()
        ),
        key=lambda item: item[1],
    )
    while len(rows) > max(1, int(history_limit)):
        old_id, _ = rows.pop(0)
        matched.pop(old_id, None)


def _choose_pair(candidates, rng):
    shuffled = list(candidates)
    rng.shuffle(shuffled)
    for first in shuffled:
        first_history = first.get("matched", {})
        if not isinstance(first_history, dict):
            first_history = {}
        for second in shuffled:
            if first is second or str(first.get("userid")) == str(second.get("userid")):
                continue
            second_history = second.get("matched", {})
            if not isinstance(second_history, dict):
                second_history = {}
            if str(second.get("userid")) in first_history:
                continue
            if str(first.get("userid")) in second_history:
                continue
            return first, second

    # Expire one old pairing record and retry on the next simulation pass.
    oldest = None
    oldest_ts = None
    for bot in candidates:
        history = bot.get("matched", {})
        if not isinstance(history, dict):
            continue
        for opponent_id, value in history.items():
            timestamp = _integer(value.get("ts")) if isinstance(value, dict) else 0
            if oldest_ts is None or timestamp < oldest_ts:
                oldest = (bot, opponent_id)
                oldest_ts = timestamp
    if oldest is not None:
        oldest[0]["matched"].pop(oldest[1], None)
        return _choose_pair(candidates, rng)
    return None


def simulate_battles(
    roster,
    player_score,
    battle_budget,
    now_ts,
    rng=None,
    history_limit=5,
    minimum_win_probability=0.10,
    maximum_win_probability=0.90,
):
    """Mutate only eligible bots' season points and compact match history.

    A bot is eligible only while its Season Points are strictly below the
    player's current score. A simulated winner may reach, but never exceed,
    that score. Bots at or above the player's score remain untouched.
    """
    rng = rng or random.SystemRandom()
    player_score = max(0, _integer(player_score))
    battle_budget = max(0, _integer(battle_budget))
    if player_score <= 0 or battle_budget <= 0:
        return []

    results = []
    for _ in range(battle_budget):
        eligible = [
            bot for bot in roster
            if isinstance(bot, dict)
            and bot.get("userid")
            and _integer(bot.get("season_points")) < player_score
        ]
        if len(eligible) < 2:
            break

        pair = _choose_pair(eligible, rng)
        if pair is None:
            break
        first, second = pair
        probability = win_probability(
            first,
            second,
            minimum=minimum_win_probability,
            maximum=maximum_win_probability,
        )
        first_wins = rng.random() < probability
        winner, loser = (first, second) if first_wins else (second, first)

        surviving_units = rng.randint(1, 4)
        loser_points = LOSER_SEASON_POINTS[surviving_units]
        winner_before = _integer(winner.get("season_points"))
        loser_before = _integer(loser.get("season_points"))
        winner["season_points"] = min(player_score, max(0, winner_before) + 50)
        loser["season_points"] = min(player_score, max(0, loser_before) + loser_points)

        _record_match(first, second.get("userid", ""), now_ts, history_limit)
        _record_match(second, first.get("userid", ""), now_ts, history_limit)
        results.append({
            "first": first,
            "second": second,
            "winner": winner,
            "loser": loser,
            "first_win_probability": probability,
            "loser_season_points_awarded": loser_points,
        })

    return results
