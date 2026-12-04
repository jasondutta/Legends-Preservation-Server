# 4. Frequently asked questions

## When did the project begin, and how did it develop?

The Legends Preservation Server project began on **27 August 2026**, following the announcement that the original Star Trek Legends servers would be shutting down. The shutdown threatened to make the game entirely inaccessible, including its single-player content, because the game relied on the original online services for essential functionality.

The initial priority was to preserve access to the game itself. The single-player portion became playable relatively quickly after a small number of fixes, meaning players could continue experiencing much of the original game.

The majority of development since then has focused on recreating and simulating the game's online-dependent systems locally. This includes features such as PvP, Alliances, Store rotations, account services and other functionality that originally relied on the game's backend servers.

The preservation server was started and developed by a sole developer. ChatGPT has been used as a development assistant for tasks such as code generation, technical analysis, architecture discussions, debugging and documentation. The project direction, design decisions, implementation review and practical testing remain the responsibility of the developer.

The project's aim has therefore evolved from restoring basic game accessibility into preserving as much of the original gameplay experience as reasonably possible, without depending on the original online infrastructure.


## Why was this project created?

Star Trek Legends relied on online services for parts of its gameplay. This project explores whether selected backend behaviour can be preserved locally so an existing game installation can continue to use those features after the original online service is unavailable.

The goal is preservation and technical research, not to recreate or replace every part of the original service.

## Does this project include Star Trek Legends?

No. The repository does not provide the game, its installer, executable, music, artwork or proprietary game assets. Users must obtain and install their own legitimate copy through an authorised distribution channel.

The server reads selected data from the user's existing local game installation. It does not install the game or grant access to it.

## Do I need to install Python?

Yes. The player launcher is a Windows EXE, but it starts the preservation server's Python scripts in the background. Install Python 3.10 or newer once, then run **Set Up Legends Preservation Server.bat** from the extracted player package. That creates a local .venv environment and installs the required packages without changing your system-wide Python packages. You do not need to write Python code or use Git for normal play.

## Do I need to own the game?

Yes. This project is designed to work with a locally installed copy of Star Trek Legends. It is not a substitute for purchasing, downloading or licensing the game.

## Is this project affiliated with Paramount, Tilting Point, Emerald City Games or the original developers?

No. **Legends Preservation Server is an independent, unaffiliated fan preservation and software research project.** It is not sponsored, authorised, endorsed, maintained or supported by Paramount Global, Tilting Point, Emerald City Games, the original development team, their parent companies, successors, licensees, distributors or any other rights holder.

The project owner has no agency, partnership, joint venture, employment, licensing or other representative relationship with those entities. References to Star Trek Legends and associated marks are made solely to identify the game with which this independent compatibility work is intended to operate. Such references do not imply endorsement, sponsorship, authorisation or permission from any rights holder.

Star Trek, Star Trek Legends, associated names, logos, characters, artwork and other franchise elements remain the property of their respective rights holders. No ownership of third-party intellectual property is claimed or transferred by this project. All rights not expressly held by the project author remain reserved to their respective owners.

## Is the project commercial? Does the owner make money from it?

No. The project is intended to remain entirely non-commercial. The project owner does not intend to sell access to the preservation server, charge players for its use, accept payment for server access, offer paid versions or monetise the preservation server in any other way.

The same non-commercial principle applies to forks and modified versions: the software is intended to remain freely available for non-commercial use. The PolyForm Noncommercial License prohibits commercial use of the licensed software unless separate permission is granted by the relevant copyright holder. This describes the project's intent and the licence terms; it does not change the rights or policies of any third party.

## What licence applies to the source code?

The original software and project materials in this repository are made available under the **PolyForm Noncommercial License 1.0.0**. This is a source-available, non-commercial licence, not an OSI-approved open-source licence.

It permits non-commercial use, modification and redistribution when the licence terms are followed. **Commercial use is not permitted under this licence and requires separate permission from the relevant copyright holder.** A fork, modified version or redistributed copy remains subject to the licence; changing the code does not remove the non-commercial restriction.

Players are welcome to use the preservation server for personal gameplay, experimentation and research. You may modify the source code, create your own versions and share those versions with others, provided that your use and redistribution remain non-commercial and comply with the licence. Any redistributed copy must retain the applicable licence and copyright notices.

The licence covers only original project materials for which the project author has licensing rights. It does not grant permission to use or distribute Star Trek intellectual property, game assets, trademarks or other third-party material. Those rights remain with their respective owners.

See the repository's [LICENSE](../LICENSE) file for the complete terms.

## Does the repository distribute proprietary game code or assets?

The project is intended to distribute its own preservation-server implementation, launcher source and supporting original project materials. It does not intentionally distribute the proprietary game executable, original game client, proprietary source code or a copy of the complete game installation.

The server accesses selected data from a copy of the game that the user has already installed locally. Users are responsible for obtaining the game and its files lawfully. Do not contribute extracted proprietary assets, personal account data, registry exports, private keys or traffic captures unless their inclusion has been specifically reviewed and authorised.

The presence of a file in a repository does not, by itself, establish permission to reuse or redistribute third-party material. Raise any suspected issue with the project maintainer.

## Does the local server reproduce the original online service exactly?

No. It implements selected API responses and local state needed by the current preservation work. Some systems are approximations, simulations or proof-of-concept implementations. Behaviour may differ from the original online service.

## Does the game need an internet connection?

The preservation services run locally, but Steam may still be required to launch the installed game and authenticate the user's existing installation. This project does not promise that every part of the game will work offline or that every external platform requirement can be bypassed.

## Where is my account data stored?

The Windows launcher reads selected account summary values from:

~~~text
HKEY_CURRENT_USER\SOFTWARE\Tilting Point\Star Trek
~~~

The server also maintains local state files under **server/**, including **server/account.json**. These files remain on the user's computer unless the user chooses to share them. They can contain private account information and should be protected.

## Can I use the project on macOS?

Not currently as a supported setup. The game code contains an **OSX** platform branch, which suggests that a macOS client existed in some build. However, this project has only been tested against the Windows Steam installation. The macOS game files, save-data location, certificate trust process and launch lifecycle have not been investigated sufficiently to claim support.

A developer with access to the Mac client is welcome to fork the repository and investigate a platform-specific port.

## What about iOS and Android?

Mobile clients are outside the current project's tested scope. A mobile port would need to investigate local save-data storage, application sandboxing, certificate handling, game asset access and networking restrictions. A fork may explore those questions, but this repository does not currently provide mobile support.

## Can I contribute or create a fork?

Yes. Contributions that improve documentation, tests, compatibility or platform research are welcome, subject to the repository's licence and applicable third-party rights. Before submitting changes, remove personal data, account identifiers, registry exports, certificates, private keys, logs and MITM captures from the proposed commit.

A fork does not grant permission to distribute the game or third-party materials.

## Why does the launcher ask for a certificate?

Star Trek Legends expects its endpoint configuration to be delivered over HTTPS. The Windows hosts-file entry redirects the game's original endpoint hostname to the player's own computer, where the preservation server provides the expected configuration through a local HTTPS service.

The game still expects HTTPS even though the service is local. Each player therefore creates a certificate and matching private key for that hostname, then adds the certificate to the Windows user trust store. The project does not distribute a shared private key. Keep your own cdn0.key private and do not share it.

## What is MITM diagnostics, and should I use it?

MITM diagnostics runs **mitmdump** to record the game's HTTP flows while forwarding them to the local Flask API. It is intended for troubleshooting at the request of the project maintainer. Most players should use the normal **START PRESERVATION SERVER** button.

The diagnostic mode also requires mitmproxy to be installed in the Python environment used by the launcher. It is not installed by the normal player setup script. Captures can contain authentication material, account identifiers and private traffic. Treat them as confidential.

## Is my data sent to the project owner?

The launcher, Flask API and HTTPS endpoint are designed to run on the user's own computer. The API and endpoint bind to localhost, and the current configuration has no remote preservation backend or analytics endpoint. Account state, PvP results, Alliance activity and other preservation-server gameplay state are processed and stored locally; the preservation server is not designed to transmit those data to a remote preservation service.

This does not mean that the game or computer makes no internet connections. Steam may communicate with its own infrastructure, and the endpoint configuration contains an external FAQ link that may be opened by the user. Those are separate from the local preservation backend and outside its control.

The project does not require users to upload registry backups, local account files or diagnostic captures. If a user voluntarily sends logs or captures for support, those files may contain sensitive information and should be reviewed first.

## Are there known bugs or client limitations?

Yes. Observed issues and limitations include a PvP opponent-refresh display inconsistency, reward images that may appear white, Alliance Store character-image overlap, camera movement outside the battlefield during some abilities, and an edge case where completed daily task rewards can become unclaimable after crossing a level bracket. Audio pitch also increases at maximum gameplay speed. Some causes remain unconfirmed, and some entries are game or engine limitations rather than preservation-server defects. See [5. Known bugs and limitations](05_KNOWN_BUGS.md) for details.

## How many PvP bots are there?

The persistent PvP leaderboard contains **3,000 synthetic entries**. Of these, **200 are combat-ready** and have generated teams. The other **2,800 are leaderboard-only** and cannot be selected for battles. This split keeps the leaderboard populated without generating and storing full teams for every entry.

## Does the PvP simulation fight battles like the original game?

No. Background bot-versus-bot activity is a lightweight simulation used to keep the leaderboard moving. It estimates outcomes using team power and a limited Medal influence; it does not reproduce the game's full combat engine, abilities or damage calculations.

## Does the bot simulation change my Medals or Season Points?

No. Background bot-versus-bot activity changes only the attacking bot's normal Medals and Season Points; the defender's scores remain unchanged. When the player-protection condition is enabled, both attacker and defender must be below your current Season Points to be eligible, and the attacker's award cannot take it above your score. Passive-defence results also leave your own normal Medals and Season Points unchanged.

## Does player level affect PvP matchmaking?

No. Matchmaking uses normal Medal totals and the eligible combat-ready bot pool. Player level is not a matchmaking input. Synthetic bot levels are assigned according to each bot's own normal Medal league and position.

## Could the launcher expose more simulation settings in future?

Possibly. Additional controls for passive PvP activity, bot-versus-bot simulation or Alliance activity could be considered as future development if there is sufficient demand and the settings can be exposed safely. No such expansion is currently committed or promised.

## Is this legal advice or an official preservation release?

No. The project documentation describes the author's current understanding and intent; it is not legal advice, a licence, a warranty or a representation made on behalf of any game publisher or rights holder. Laws and contractual terms vary by jurisdiction. Users and contributors are responsible for ensuring their own use and distribution comply with applicable law and the terms governing their copy of the game.

The project author reserves all rights in original project materials to the extent permitted by applicable law and subject to any licence expressly published with the repository. Third-party rights remain unaffected.
