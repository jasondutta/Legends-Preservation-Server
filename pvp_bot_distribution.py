"""Deterministic synthetic PvP bot player-level distribution."""
import hashlib
import random

LEVEL_DISTRIBUTION_VERSION = 1
LEAGUE_LEVEL_RANGES = {
    0: (8, 11), 1: (8, 30), 2: (12, 40), 3: (18, 52),
    4: (28, 65), 5: (38, 78), 6: (50, 90), 7: (65, 99),
    8: (75, 99), 9: (85, 99), 10: (90, 99), 11: (94, 99),
    12: (96, 99), 13: (97, 99),
}

def assign_bot_player_level(bot, league_id, medal, league_range):
    """Assign a stable, Medal-position-weighted player level to one bot."""
    low, high = LEAGUE_LEVEL_RANGES.get(int(league_id), (97, 99))
    medal_low, medal_high = league_range
    progress = max(0.0, min(1.0, (int(medal)-int(medal_low))/max(1, int(medal_high)-int(medal_low))))
    digest = hashlib.sha256(f"stl-pvp-player-level-v1:{bot.get('userid','')}".encode()).digest()
    rng = random.Random(int.from_bytes(digest[:8], "big"))
    if int(league_id) == 0:
        roll = rng.random()
        level = 8 if roll < 0.70 else rng.randint(9, 10) if roll < 0.90 else 11
    else:
        centre = low + progress * (high-low)
        level = int(round(rng.gauss(centre, max(1.0, (high-low)*0.18))))
        level = max(low, min(high, level))
    bot["level"] = max(8, min(99, int(level)))
    return bot["level"]


def apply_combat_medal_distribution(
    combat_bots, player_medal, league_for_medal, *, version=1, medal_cap=120000
):
    """Apply the canonical deterministic Gaussian Medal distribution in place.

    combat_bots must already be the selected cohort, in stable order.
    The seed, centring, sigma and caps are shared by live PvP and the
    offline regeneration utility so both paths produce identical results.
    """
    import random

    player_medal = max(0, int(player_medal or 0))
    standard_deviation = max(50.0, player_medal * 0.15)
    combat_ids = {str(bot.get('userid', '')) for bot in combat_bots}
    seed = (
        f"stl-pvp-combat-medals-v{int(version)}:{player_medal}:"
        + "|".join(sorted(combat_ids))
    )
    rng = random.Random(seed)
    offsets = [rng.gauss(0.0, standard_deviation) for _ in combat_bots]
    if offsets:
        average_offset = sum(offsets) / len(offsets)
        offsets = [offset - average_offset for offset in offsets]

    for bot, offset in zip(combat_bots, offsets):
        medal = int(round(player_medal + offset))
        bot['medal'] = max(0, min(int(medal_cap), medal))
        bot['league'] = league_for_medal(bot['medal'])
        bot['rank'] = 0

    return standard_deviation
