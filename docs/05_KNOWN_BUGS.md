# 5. Known bugs and limitations

This document records behaviour observed while using Legends Preservation Server. It separates issues in the preservation implementation from behaviour that appears to originate in the original game client or its underlying engine. Where the cause has not been established, it is marked as unconfirmed rather than attributed to a particular component.

This is a working list, not a claim that every issue affects every installation. Some entries describe unusual edge cases or limitations rather than faults in the preservation server.

## 1. Legends Preservation Server issues

### Alliance activity appears in the Alliance chat feed

- **Area:** Alliance activity presentation
- **Observed behaviour:** Simulated Alliance bot activity is displayed in the game's Alliance chat/activity feed in a way that resembles activity from a live online Alliance.
- **Current assessment:** This is intentional presentation of locally simulated activity, not evidence that other live players are connected.
- **Limitation:** The player can post chat messages and emojis, but there are no other live human users in the local synthetic Alliance to reply.
- **Status:** Expected limitation of the local preservation model.

### Stale PvP opponent reference after manual roster replacement

- **Area:** PvP opponent state and bot roster persistence
- **Observed behaviour:** During earlier testing, the initial PvP opponent could occasionally appear with 0 team power and no characters after the bot roster was deleted and regenerated.
- **Investigation:** The saved PvP state can retain an opponent reference from the previous roster. If a replacement roster reuses the same bot ID for a leaderboard-only entry, the saved reference can resolve to a record without a generated team. The exact client/server resolution sequence was not independently established.
- **Current mitigation:** The current roster design separates 200 combat-ready bots from 2,800 leaderboard-only entries. The dedicated developer/regenerate_pvp_bots.py utility recalculates the combat cohort's Medal distribution, assigns league-based levels, generates teams for the 200 combat bots and validates the complete 3,000-entry roster before it writes. It also creates a timestamped backup.
- **Remaining caution:** The utility does not reset the player's saved current-opponent reference. If a developer deletes or replaces the roster manually, stale opponent state may still need to be refreshed in-game. Use the normal **Refresh Opponent** action if an empty opponent is displayed. Do not attempt to fight an opponent with no characters.
- **Status:** Historical issue with a safer, validated regeneration path. The current regeneration validation has passed, but the stale-reference edge case has not been proven impossible in every state combination.



## 2. Original game client and UI issues

The following issues are visible while using the preservation server, but appear to concern the original game's presentation or behaviour. Their precise causes have not all been verified, so they should not be treated as confirmed preservation-server defects.

### Additional event content is not available through the standard preservation setup

- **Area:** Events and Operations
- **Observed behaviour:** The standard preservation setup makes the new-player event available, allowing players to earn Geordi. Other event entries are not currently available.
- **Investigation:** During development, an optional method for enabling additional event entries was investigated. Enabling all event entries can make navigation through the Events page noticeably slower and can cause the game to write its save slot frequently.
- **Current assessment:** Preventing these repeated save writes would require runtime modifications to the proprietary game code. Repeated writes may add avoidable write activity to an SSD, although the actual effect depends on the volume of writes, the drive and its endurance; this is not evidence that the feature will damage a drive.
- **Decision:** The optional modification is not included in or distributed with Legends Preservation Server. The standard preservation setup does not require changes to the game's executable or client code.
- **Status:** Investigated; documented limitation. Only the new-player event is supported by the standard setup.

### PvP Season Reward button remains visible after viewing Season Logs

- **Area:** PvP Seasons UI and reward claiming
- **Observed behaviour:** After claiming the previous season's reward from the **Season** page (which displays the current season, for example Season 73), opening **Season Logs** and then returning to **Season** can leave the **Claim Reward** button visible, even though the reward has already been claimed.
- **What happens next:** Selecting the button again attempts to claim the same reward. The request returns a generic error and the game reboots.
- **Current assessment:** The reward has already been claimed, but the original client does not correctly refresh the relevant claim-state variable when navigating from **Season** to **Season Logs** and back. The button therefore remains visible with stale UI state. Navigating back to the PvP hub and then reopening **Season** refreshes the state correctly, and the button is no longer displayed.
- **Workaround:** After claiming a season reward, avoid selecting the still-visible button if it reappears after visiting **Season Logs**. Return to the PvP hub and reopen **Season** to refresh the claim state.
- **Status:** Reproduced during testing; appears to be an original game client UI state-refresh issue.

### Some reward images or icons appear white or missing

- **Area:** Reward presentation
- **Observed behaviour:**
  - When claiming Alliance raid rewards, an icon appears white rather than displaying the expected colour or artwork.
  - When claiming the final reward in the seven-day login sequence, the reward image appears white.
- **Current assessment:** Cause unconfirmed. The issue may relate to the original client, asset lookup or rendering rather than the local API response.
- **Workaround:** No confirmed workaround.
- **Status:** Observed; cause unconfirmed.

### Alliance Store character images can overlap when scrolling between offers

- **Area:** Alliance Store offer presentation
- **Observed behaviour:** After purchasing multiple tokens for one character, scrolling right to another character's offer can cause the previous character's image to overlap the next character's image.
- **Current assessment:** This appears to be a visual UI issue. The purchase itself still correctly buys tokens for the character shown in the selected offer.
- **Workaround:** Check the selected offer before purchasing; the observed overlap affects the image presentation rather than the character whose tokens are purchased.
- **Status:** Observed; cause unconfirmed.

### Camera can move outside the battlefield during some abilities

- **Area:** Battle camera and ability animations
- **Observed behaviour:** Certain character abilities can move the camera above, below or behind scenery, taking the battlefield out of view.
- **Current assessment:** This appears to be related to how some ability animations and 3D models interact with the camera and battlefield scenery. The exact cause has not been confirmed.
- **Workaround:** No confirmed workaround.
- **Status:** Observed; cause unconfirmed.

### GSSeasonsProps.Datetime() checks the wrong value for null

- **Area:** Original game client; season configuration initialisation
- **Location:** `GSSeasonsProps.Datetime(string, DateTime)`
- **Observed code:** The method retrieves a string using `this.String(id, null)`, but then checks whether `id` is null instead of checking whether the retrieved `text` value is null.
- **Call path:** The method is called by `GSSeasonsProps.PostRuntimeFill()` to populate `FirstSeasonStartTimeUtc`.
- **Potential consequence:** If the property name is valid but the lookup returns null, the method proceeds to `DateTime.Parse(text, ...)` rather than returning the supplied default value. This could result in an exception. The null check against `id` is effectively redundant for the current caller, which supplies the fixed, non-null property name `FirstSeasonStartTimeUtc`.
- **Current assessment:** This is a genuine null-check error in the original client code. However, no real-world gameplay effect has been observed, and there is currently no evidence that the property lookup returns null under normal game configuration.
- **Decision:** Document only. No client or preservation-server change is planned.
- **Status:** Code defect identified; practical impact not observed.

## 3. Progression and game-engine limitations

### Completed daily task rewards can become unclaimable after crossing a level bracket

- **Area:** Daily goals and level progression
- **Observed behaviour:** A player can complete their daily tasks but leave the rewards unclaimed. If they then level up into a new daily task bracket, the completed rewards from the previous bracket can no longer be claimed.
- **Example:** A player at level 49 completes the tasks in `DailyTaskSet03` (levels 20–49) but does not claim the rewards. They then reach level 50 and move into `DailyTaskSet04` (levels 50–99). The completed rewards from the previous bracket are now associated with the wrong tier and become inaccessible.
- **What happens next:** The player must wait until the next daily reset. They then receive tasks for their new level bracket and can earn and claim those rewards normally.
- **Current assessment:** This is an unusual daily-progression edge case. It is not currently treated as a confirmed preservation-server defect, and no change is planned.
- **Status:** Observed during testing; no change planned.

### Audio pitch increases at maximum gameplay speed

- **Area:** Gameplay speed and audio playback
- **Observed behaviour:** At maximum gameplay speed, weapon sounds and character voices play at a higher pitch as well as more quickly.
- **Current assessment:** This is consistent with the game's audio playback behaviour: increasing playback speed also raises pitch. Preserving the original pitch while speeding up playback was investigated, but the available playback method did not provide an independent speed adjustment. Separating the two could also affect the timing and overlap of movement and audio.
- **Status:** Engine/gameplay limitation; no change currently planned.

### Custom News articles cannot currently be published through the preserved game

- **Area:** News page and static game content
- **Intended feature:** The project developer wanted to publish a simple News article thanking players for continuing to play *Star Trek Legends* and honouring Sir Patrick Stewart.
- **Investigation:** Two possible delivery mechanisms were examined:
  - **The `news.get` API:** The endpoint was investigated, but no active call from the current client code path to retrieve News was found. It therefore cannot currently be relied upon to populate the News page; the relevant client-side path appears to be obsolete or unused.
  - **The static `GSNews` container:** The News list is populated from `GSNewsContainer.GetActiveNews()`, which reads records loaded from the `bindata` AssetBundle and filters them by online status and active dates. A standalone test article was added to the bundle, together with localisation entries, but this did not result in a visible article. The static News data also relies on the appropriate supporting game data and localisation keys for the content it references; creating an independent announcement is not a straightforward way to publish arbitrary News.
- **Additional finding:** The prominent featured announcement visible on the News page is not supplied by the `GSNews` list. It is preconfigured in the `scene_village` AssetBundle as TextMeshPro text in the scene hierarchy under `StateNews > SubScreens > News_Main > Item_Featured_new`. Its title is stored directly as `THESE COLD, WHITE STARS`, with `NEW MISSION` as its introduction. A corresponding copy also exists under `StateDaily`. This explains why the announcement remained visible when the `bindata` and localisation bundles were modified.
- **Text discrepancy:** The embedded announcement says **"THESE COLD, WHITE STARS"**, whereas the single-player mission title is **"THOSE COLD, WHITE STARS"**. The incorrect wording was not found in the game's data tables, any of the localisation language files, or the `Assembly-CSharp` strings searched during the investigation. It is part of the preconfigured scene data, rather than a dynamically localised News article.
- **Current assessment:** Neither investigated News-delivery route provides a working way to publish a new, independent article through the existing client. The `news.get` route has no active client call path, while the static `GSNews` route did not produce a visible standalone article in testing. The featured announcement is a separate, hardcoded scene element and is not a dynamically populated News slot.
- **Decision:** The project developer concluded that featuring the proposed thank-you and Sir Patrick Stewart tribute article in the existing News interface is not feasible through the preservation server's current capabilities. No further implementation is planned.
- **Status:** Investigated; documented as a limitation of the original client/content architecture.

## Reporting further issues

When reporting a new issue, include the game screen or feature involved, the steps that led to it, what you expected to happen and what actually happened. Relevant log excerpts can help with server-side problems. Review logs before sharing them because they may contain account or session information.

Issues should be added here only when they have been observed and described clearly. A suspected cause should remain labelled as unconfirmed until testing provides evidence.
