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


def sample_surviving_units(winner, loser, rng=None):
    """Estimate 1-4 surviving winner units, weighted by relative team power.

    Stronger winning teams are more likely to retain more units. The minimum
    of one mirrors the passive reward table, which has no zero-survivor award.
    """
    rng = rng or random.SystemRandom()
    winner_power = team_strength(winner)
    loser_power = team_strength(loser)
    total = winner_power + loser_power
    edge = (winner_power - loser_power) / total if total else 0.0
    survival_probability = max(0.10, min(0.90, 0.50 + 0.40 * edge))
    survivors = sum(1 for _ in range(4) if rng.random() < survival_probability)
    return max(1, survivors)



# ----------------------------------------------------------------------
# Match history and battle simulation
# ----------------------------------------------------------------------
def _recent_opponents(bot):
    """Return a bot's opponent cooldown counters keyed by opponent ID."""
    history = bot.get("synthetic_recent_opponents")
    if not isinstance(history, dict):
        history = {}
        bot["synthetic_recent_opponents"] = history
    return history


def _record_match(attacker, defender, history_limit):
    """Age only the attacker's history, then record the encounter for both bots."""
    attacker_id = str(attacker.get("userid"))
    defender_id = str(defender.get("userid"))
    limit = max(0, _integer(history_limit))

    attacker_history = _recent_opponents(attacker)
    defender_history = _recent_opponents(defender)

    # Only an outgoing attack ages this bot's history. Incoming attacks never
    # decrement the defender's counters.
    for opponent_id in list(attacker_history):
        remaining = _integer(attacker_history.get(opponent_id), 0) - 1
        if remaining <= 0:
            attacker_history.pop(opponent_id, None)
        else:
            attacker_history[opponent_id] = remaining

    if limit > 0:
        attacker_history[defender_id] = limit
        defender_history[attacker_id] = limit
    else:
        attacker_history.pop(defender_id, None)
        defender_history.pop(attacker_id, None)


def _recently_faced(attacker, defender):
    """Only the prospective attacker's remaining attack-count blocks a rematch."""
    return _integer(
        _recent_opponents(attacker).get(str(defender.get("userid"))), 0
    ) > 0

def _choose_pair(candidates, rng):
    """Find a random eligible pair without building an O(n²) pair list.

    Sampling is bounded so selection work remains approximately linear in the
    combat population. Recent-opponent histories are short, making a valid
    pair overwhelmingly likely to be found in a small number of attempts.
    """
    if len(candidates) < 2:
        return None

    attempts = min(64, max(16, len(candidates) * 2))
    for _ in range(attempts):
        attacker = rng.choice(candidates)
        defender = rng.choice(candidates)
        if attacker is defender:
            continue
        if str(attacker.get("userid")) == str(defender.get("userid")):
            continue
        if not _recently_faced(attacker, defender):
            return attacker, defender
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
    """Simulate active attacks between bots below the player's Season Points.

    Only the active attacker is affected. The passive defender receives no
    Medal or Season Points change. Recent-opponent history is directional
    and attack-count-based: the prospective attacker's own history determines
    whether a previous opponent is currently eligible.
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
        attacker, defender = pair
        probability = win_probability(
            attacker,
            defender,
            minimum=minimum_win_probability,
            maximum=maximum_win_probability,
        )
        attacker_wins = rng.random() < probability
        defender_survivors = sample_surviving_units(defender, attacker, rng)
        season_points_awarded = (
            50 if attacker_wins else LOSER_SEASON_POINTS[defender_survivors]
        )
        attacker_before = _integer(attacker.get("season_points"))
        defender_season_points_at_battle = _integer(defender.get("season_points"))
        attacker["season_points"] = min(
            player_score, max(0, attacker_before) + season_points_awarded
        )
        attacker_after = _integer(attacker.get("season_points"))

        _record_match(attacker, defender, history_limit)
        results.append({
            "attacker": attacker,
            "defender": defender,
            "attacker_won": attacker_wins,
            "attacker_season_points_awarded": attacker_after - attacker_before,
            "attacker_season_points_before": attacker_before,
            "attacker_season_points_after": attacker_after,
            "defender_season_points_at_battle": defender_season_points_at_battle,
            "defender_survivors": defender_survivors,
            "attacker_win_probability": probability,
        })

    return results
