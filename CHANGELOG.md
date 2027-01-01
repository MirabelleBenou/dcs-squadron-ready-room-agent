# Changelog — Squadron Ready Room Agent

What changes in the Squadron Ready Room Agent, release by release, for the people who install it.

### Version numbers

Each release is a GitHub release tagged `RRA-V<major>.<minor>.<patch>`, with the archive `ReadyRoom-Agent-RRA-V<major>.<minor>.<patch>.zip` attached:

- **Major** (**x**.0.0): a redesign, or a change that breaks an installation or the `.rrlog` format.
- **Minor** (1.**x**.0): a new capability for the administrator or for the Ready Room.
- **Patch** (1.0.**x**): fixes.

The components of the package carry the version of the release: the agent core `readyroom_agent_noyau.lua` (written in the first line of every recording), the upload script, its update module and its installer in `envoi\`, and the assistant (shown in its diagnostic). `maj.json`, at the root of the package, states the version, the revision of the scheduled task (1) and the revision of the loader (1); a test checks that it matches the code before any release. In `RRA-V1.3.0` all of them are at 1.3.0; the loader `readyroom_agent.lua`, which almost never changes, keeps its own number (loader 1). The `.rrlog` format has its own number, currently 6 (`FORMAT_RRLOG_v6.md`), which is the second field of the first line of every recording.

## RRA-V1.14.0 — 2027-01-01

**Shut down the server's machine from the Ready Room.** Off by default, behind its own box, "Shut down the machine from the Ready Room", which needs "Control the server from the Ready Room". Players see a notice, and the order can be cancelled until it ends. The agent then closes DCS, sends the recordings and asks Windows to shut down. Other open programs close without saving. A machine that is off cannot be started again from the Ready Room.

**It checks first.** Without the right to shut Windows down, nothing is touched. An order never survives a restart of Windows.

**Corrected in the notice**: if the account that runs DCS is an administrator, the scheduled task has all of that account's rights, even though it is registered with limited rights. The notice said otherwise. Prefer a standard account for DCS.

**Unchanged**: loader rev 1, task rev 1, `.rrlog` format v6. An update never ticks the new box. As with every version, an instance runs the new agent from its next mission.

## RRA-V1.13.0 — 2026-12-31

**Upload a mission from the Ready Room.** A `.miz` file, 100 MB at most, goes to the instance's `Missions` folder and joins the server's list. It is not loaded. The agent checks its size, its checksum and that it is a mission before putting it in place. A file already there is only replaced if you ask for it, never while that mission is running.

**Delete a mission from the server's list.** Its file goes to `Missions\ReadyRoom-corbeille`, on the server, for 30 days; a replaced file goes there too. The running mission cannot be deleted, nor the one the server starts on. A file outside the instance's `Missions` folder, or used by another instance, leaves the list and stays where it is. If the server runs DCSServerBot, delete from the bot instead, and replace there any mission it has already loaded: it keeps its own list and copies.

**`serverSettings.lua` is still never edited.** DCS forgets changes to its list when it stops; the agent applies them again each time DCS starts. Untick the box and it stops doing so: the files stay where they are.

**Before you update**: a mission carries scripts, so uploading one means running code inside DCS. If the box "Control the server from the Ready Room" is already ticked, both commands become available with this version. The Ready Room keeps them for its administrators, flight leaders and their deputies. Untick the box to refuse them.

**Unchanged**: loader rev 1, task rev 1, `.rrlog` format v6. As with every version, an instance runs the new agent from its next mission.

## RRA-V1.12.0 — 2026-12-27

**Automatic pause, set from the Ready Room.** For each instance: DCS's own setting (default, nothing changes), never, without players, or on load. The agent applies it inside DCS at once, then when a mission loads, when the first player joins and when the last one leaves. It never edits `serverSettings.lua`. A pause or resume asked from the Ready Room always wins until the next of these moments. Needs the box "Control the server from the Ready Room".

**Fixed**: a mission command received in the last seconds of an agent run was refused ("canal ferme"). It is now carried out.

**Unchanged**: loader rev 1, task rev 1, `.rrlog` format v6. As with every version, an instance runs the new agent from its next mission.

## RRA-V1.11.0 — 2026-12-25

**The box "Control the server from the Ready Room" now acts.** If you ticked it with 1.9.0 or 1.10.0, these commands work as soon as this version runs in DCS: load a mission of the server's list, restart, pause, resume or stop the current one. Untick it to turn them off. It stays off by default.

**Players are told first.** With players connected, the Ready Room can show a notice in the game, 1 or 5 minutes ahead; the command can be cancelled until then.

**Safeguards**: only a mission of the server's own list can be loaded; a command is refused if the mission is no longer the one seen in the Ready Room; a command DCS does not take within 15 seconds is dropped, never played later.

**One more thing leaves the server, box ticked only**: the names of the missions in the server's list, never their paths.

**A command that arrives late is no longer refused.** Near the end of a pass, sending recordings, checking for an update or a diagnostic now waits for the next pass, one to three minutes later. Until now it came back as refused and had to be asked again.

**The Ready Room can tell which agent version each DCS instance runs**, and what a new one is waiting for: the next mission, or the next start of DCS.

**Unchanged**: loader rev 1, task rev 1, `.rrlog` format v6. As with every version, an instance runs the new agent from its next mission.

## RRA-V1.10.0 — 2026-12-24

**Remote diagnostics.** A new read-only command lets the Ready Room ask the agent for a report: versions, settings without the token, the upload log, the scheduled task and, for each DCS instance, its state, the agent's own lines of `dcs.log` and the list of its files. Never the whole `dcs.log`, a recording's content, a token, a password, a UCID or an IP address. The assistant's "Save diagnostics" now includes the same report and offers to send it. `"ordres": false` turns the command off.

**An unknown state now says why**: waiting for the next mission, an error of the agent inside DCS, DCS not responding, a folder or a log that cannot be read.

**The state recovers by itself.** After an error, the agent inside DCS tries again every minute instead of staying silent until the next mission.

**Unchanged**: loader rev 1, task rev 1, `.rrlog` format v6. As with every version, an instance runs the new agent from its next mission.

## RRA-V1.9.0 — 2026-12-23

**Reading is on by default, acting takes one box.** The server's state (each DCS instance: running, paused, no mission, stopped; the mission's name; the number of players) and the Ready Room's three harmless commands (send the recordings now, check for an update, give the version) no longer need a box. To turn them off: `"etat": false` and `"ordres": false` in `readyroom_envoi.json`. A choice already written there is kept.

**One new box, off by default: "Control the server from the Ready Room".** It does nothing yet. It will allow the coming functions: load, pause, resume, stop or upload a mission; start, stop or restart DCS. The two boxes of 1.7 and 1.8 are gone.

**The upload task now runs almost all the time**, waiting for the Ready Room. While it waits, the upload at Windows shutdown and the assistant's "run a pass" take over from it within seconds; the assistant shows a running task in green.

**Unchanged**: loader rev 1, task rev 1, `.rrlog` format v6, updates and their own settings.

## RRA-V1.8.0 — 2026-12-23

**The server's state in the Ready Room**: a new box in the assistant, off by default, "Send the server state to the Ready Room". Ticked, the agent sends, for each DCS instance it is installed in: running, paused, no mission, DCS stopped or unknown; since when; the mission's name; the number of players. Never a player's name, an address, a password or a path.

**When**: once per 5-minute pass, and at each change while the Ready Room's commands are being waited for.

**In DCS**: the hook still has no network access; it writes one small local file, only when the box is ticked. After the update, an instance reads "unknown" until its next mission.

**Unchanged**: loader rev 1, task rev 1, `.rrlog` format v6. Unticked, the agent does exactly what 1.7.1 did.

## RRA-V1.7.1 — 2026-12-19

**Two boxes of the assistant renamed**: "Accept commands from the Ready Room" (the summary says "Ready Room commands") and "Updates decided by the Ready Room". Same settings, same behaviour.

**Version numbers only**: loader rev 1, task rev 1, `.rrlog` format v6 unchanged.

## RRA-V1.7.0 — 2026-12-19

**The Ready Room can ask the agent: send the recordings, check for an update, give the version**
- A new box in the assistant, off by default: "Let the Ready Room ask". Ticked, each 5-minute pass of the upload, once its work is done, waits for requests from the Ready Room until 4 min 30 s after it started (an outgoing long-poll call; nothing listens on the server).
- Three requests: send the recordings now; check for an update now (installing still needs the Ready Room's designation, its SHA-256 and the update box); give the agent's version.
- Unticked, the agent does exactly what 1.6.0 did.

**Version numbers only**: loader rev 1, task rev 1, `.rrlog` format v6 unchanged.

## RRA-V1.6.0 — 2026-12-17

**Weapons: their height above the ground**
- Each `P` line of a tracked weapon (missile, rocket, bomb) now ends with `agl`, its height above the ground in metres, as for an aircraft. The Ready Room uses it to extend a weapon's last sample down to the ground.
- The recording format stays v6: a recording made by an older agent has an empty `agl` for its weapons.

**Version numbers only**: loader rev 1, task rev 1, `.rrlog` format v6 unchanged.

## RRA-V1.5.0 — 2026-12-17

**Battleground drawings: their pictures reach the Ready Room**
- The pictures attached to a Battleground drawing, of any type, are read from Battleground's own pictures folder (`assets_path_external` in its configuration): PNG, JPEG, WebP or GIF, recognised by their content, 8 MiB at most, 10 per drawing. Each drawing names its pictures by their SHA-256 in the layer.
- The Ready Room answers the layer with the pictures it does not hold yet; the agent then sends them, one per request, at most 32 MiB and 120 seconds per pass. The rest goes at the next pass. A Ready Room that does not ask receives none.
- `https` links are kept on every type of drawing, not only on recon points.
- The assistant says whether Battleground's pictures folder was found, and "Try reading" counts the pictures.

**Version numbers only**: loader rev 1, task rev 1, `.rrlog` format v6 unchanged.

## RRA-V1.4.2 — 2026-12-17

**Battleground drawings: the DCS server name is read when DCSServerBot manages the server**
- The agent reads the server name in `serverSettings.lua` in both forms: `["name"] = "…"` as DCS writes it, and `name = "…"` as DCSServerBot rewrites it. Only the name at the top level of `cfg` counts.
- When the name cannot be found, the assistant now says why and where it looked: file not found, unreadable, or no server name in it.

**Version numbers only**: loader rev 1, task rev 1, `.rrlog` format v6 unchanged.

## RRA-V1.4.1 — 2026-12-16

**Battleground drawings: the configuration file is found whatever its name**
- The agent no longer requires Battleground's configuration to be named `config.json`: in the chosen folder it looks at the `.json` files and uses the one that holds a `database` address and a `servers` list (for example `DCSBattleground.json`). The file is never renamed nor changed.
- If several files fit, the one that names this DCS server wins; files pointing to different databases with no way to choose are refused, and nothing is sent.

**Version numbers only**: loader rev 1, task rev 1, `.rrlog` format v6 unchanged.

## RRA-V1.4.0 — 2026-12-15

**Battleground drawings sent to the Ready Room (optional, off by default)**
- When enabled in the assistant, every 5-minute pass reads the DCS Battleground drawings of this server from the DCSServerBot database, read-only, through the server's own `psql.exe`, keeps only the chosen coalition, and sends them as one layer to the Ready Room (`/api/agent/battleground`).
- The database account is read from Battleground's `config.json` at each pass and never stored; the password never reaches the command line, the log or any file.
- Hidden drawings, author avatars and non-HTTPS links are never sent; unreadable drawings are skipped and counted.
- A failure on the layer never delays or blocks the `.rrlog` upload.

**Assistant**
- New "Battleground drawings" box: enable, folder, coalition (no default), and "Try reading" to check without sending.

**Version numbers only**: loader rev 1, task rev 1, `.rrlog` format v6 unchanged.

## RRA-V1.3.2 — 2026-12-14

**When the Ready Room drives the updates in manual mode, the server is not asked to do anything**
- When the box "Let the Ready Room drive the updates" is ticked and the Ready Room's mode is manual (`prevenir`), a newer designated version no longer turns the "Update" light orange: it shows green, "Managed by the Ready Room: <version> available". The update is started from the Ready Room ("Update now"); there is nothing to do on the server. The local "Update" button stays.
- The note next to the greyed mode list now uses the Ready Room's words: "decided by the Ready Room: manual" (or "automatic").

**Version numbers only**: the agent core carries 1.3.2 (written in the first line of every recording); the loader (revision 1), the scheduled task (revision 1), the upload script's behaviour and the recording format (version 6) do not change, so this version installs through the upload's update.

## RRA-V1.3.1 — 2026-12-14

**The assistant shows the settings it takes over**
- Under the "Token" field, the help line now says which token is in place, without hovering: "Token in place: ••••••••a7Kq — leave the field empty to keep it". The mask is eight dots, then the **last 4 characters only if the token has 12 or more**; it never shows the length or the start. The field itself stays empty on purpose: empty means "keep the current one", as before.
- A button "Show" at the right of the field shows the token in place in clear, and what you typed in the field; a second click hides both again. The assistant hides them by itself at every refresh that reads the configuration, at a change of language and when the window closes. The shown state is written nowhere, and the clear token never goes into a tooltip, a log, the result area, a file or the clipboard; while it is shown, the field offers no Ctrl+C and no context menu (this is a convenience, not a guarantee: anything on screen can still be copied from outside).
- A button "Current settings" opens a small read-only window: the path of the configuration file the assistant read and each known key present in it (`adresse`, `jeton`, `dossier`, `saved_games`, `purge_jours`, `stable_min`, `borne_extinction_s`, `maj_mode`, `maj_pilotage`); a missing key says its default. The token is masked there too, with the same "Show" button, hidden again when the small window closes. Without a readable configuration it says why.
- The tooltips of the "Upload" line now also give the Saved Games root, the mode and the "let the Ready Room drive" setting of the updates, and the masked token instead of "present". The saved diagnostics are unchanged: the token never appears in them, not even masked.
- When the box "Let the Ready Room drive the updates" is ticked, the list of the local mode is greyed (its value is kept and written as is), with a short note "decided by the Ready Room", followed by its mode (": automatic") when the Ready Room has designated one. Unticked, the list comes back with the kept value. What the upload does does not change.

**Version numbers only**: the agent core carries 1.3.1 (written in the first line of every recording); the loader (revision 1), the scheduled task (revision 1), the upload script and the recording format (version 6) do not change. This is the first update that an installed 1.3.0 can take by itself, through the upload.

## RRA-V1.3.0 — 2026-12-14

**The agent updates itself, when the administrator lets it**
- At the end of each upload pass, at most once an hour (and after any pass that posted a recording), the upload script asks the Ready Room which version it designates, with a GET on the address of the configuration (its last segment, `rrlog`, becomes `version`) and the same token. Five headers tell it where the agent stands: `X-RR-Agent-Version`, `-Mode`, `-Pilotage`, `-Etat` (`a-jour`, `disponible`, `installee`, `manuelle`, `echec`) and `-Detail` (the reason, 200 characters at most, no path). Any answer that is not a well-formed 200 does nothing.
- Two settings in `readyroom_envoi.json`, absent by default: `maj_mode` (`prevenir`, the default, or `automatique`) and `maj_pilotage` (`false` by default). Without the box, nothing the Ready Room says installs anything: the state only becomes `disponible`. With it, the Ready Room's mode and its "now" are followed.
- The archive is never given by the Ready Room: the agent builds the address of the release itself (`https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases/download/<version>/ReadyRoom-Agent-<version>.zip`), checks the SHA-256 it was told before opening the file (20 MiB at most), refuses any entry outside the archive's own folder, and never goes back to an older version this way. The download never carries the token.
- The installation replaces the agent core in every instance where the agent is in place and the files of the package, each written beside then renamed, after keeping the old ones in `maj\precedente\`. The settings of each instance and `readyroom_envoi.json` are never touched; the loader is rewritten only when its revision changes. If anything fails halfway, everything is put back from `precedente\` and the state is `echec` with the reason. A lock (`maj\verrou`, taken over after 30 minutes), held from the opening of the archive to the end of the placing, keeps two installations apart; a marker `maj\encours` written before the first replacement and still there on the next pass puts the previous version back (`echec`, "pose interrompue"). The return to the previous version checks its whole manifest first and refuses it entirely if one entry is malformed. A version not newer than the installed one is refused. A failure that cannot change by itself (wrong SHA-256, refused archive, changed task) is not retried while the designated version and SHA-256 stay the same; a passing one is retried at the next call. .NET Framework 4.7.2 or later is required (the update fails closed without it). `X-RR-Agent-Etat` and the stored state are limited to the five known values; the assistant writes the settings beside, validated, without reformatting the rest.
- When the scheduled task itself changes (its revision in `maj.json`), the upload script does not install: the state is `manuelle`, and the assistant does it.

**The assistant shows and drives the update**
- A seventh state line, "Update", tells the state from `maj\` without any network call. Two settings (the mode and the "let the Ready Room drive" box), a button "Update" and a button "Back to the previous version" (byte for byte, never the settings). Both go through the same code as the upload script. "Install or update" now keeps the previous version in `maj\precedente\` too.

The recording format is unchanged (version 6), and the hook still does not touch the network.

## RRA-V1.2.0 — 2026-12-11

**The recording names the scenery it hits, and the height above the ground**
- A building, a tree or any other map object that an event names gets an `O` line of category `decor` (its type and its name; it is not tracked), before its first `E` of the part. At most `DECOR_MAX` per part (2000 by default).
- Each `P` line of an aircraft or a helicopter ends with `agl`, its height above the ground in metres.

**An object reborn under a reused id is recorded**
- DCS sometimes gives the id of a destroyed object to a new one. The agent now records the new object as a new one: a new `O` line, its positions, its `A` lines and its `D`. Until now, everything it did was filed under the destroyed object.

**The Discord invitation is the permanent one**: https://discord.gg/X4h39UFWSp.

The recording format is now version 6 (`FORMAT_RRLOG_v6.md`).

## RRA-V1.1.0 — 2026-12-08

**Long recordings are cut into parts**
- A recording is cut after `DECOUPE_H` mission hours (4 by default), or when players have been connected and none is left for `VIDE_MIN` real minutes (15 by default): an idle server no longer keeps one file open for days. `0` switches either cut off.
- Each part reads alone (it restates the context, the players and the living objects) and ends with an `F` line of reason `partie`. The recording format is now version 5 (`FORMAT_RRLOG_v5.md`): `H` gains `recording` and `part`, `F` gains a cause.
- The upload sends a closed part at its next pass, without waiting for the end of the mission.
- A part starts by restating who is there (`J` of action `reprise`, never `connexion`): the parts complete the recording, they do not replace it. The upload counts a `connexion` or a `reprise` to decide that a file had players.

**The upload reads every instance**
- It now reads the `Logs\ReadyRoom\` folder of every DCS instance of the account (32 at most), names the instance in its log, and the assistant's diagnostic gives the totals per instance and the agent versions. A checkbox, "in all the instances", installs the agent in all of them.
- Installing or updating while DCS runs is allowed: the new agent is loaded at the next DCS start; the running mission keeps its agent.

**A loader, so that the next update no longer needs a DCS restart**
- `Scripts\Hooks\readyroom_agent.lua` is now a small **loader** that almost never changes. The agent itself (the core, `readyroom_agent_noyau.lua`) and its settings (`readyroom_agent_reglages.lua`) live in `Scripts\ReadyRoom\` and are re-read **at the start of every mission**, never during one.
- A missing, unreadable or broken core never reaches DCS: the loader writes a `[READYROOM]` line in `dcs.log` and keeps the previous core (or does nothing for that mission if there is none). An error raised by one of the core's callbacks does not stop the others. The line at the start of a mission gives the loader and the core versions.
- The settings are no longer in the file that changes with each version: a setting changed is applied at the next mission. The assistant takes the settings of a 1.0.0 agent over (MODE and the others) and never touches settings already in place.
- The assistant writes the core and the settings (through a temporary file, then a replacement), then the loader only if it is missing or its version changes; it says when each thing takes effect (the loader at the next start of DCS, the core at the next start of a mission). Uninstalling removes the three files and keeps the settings in the package's `corbeille` folder.
- **This first installation still needs one DCS restart** (DCS reads `Scripts\Hooks` only at startup); it is the last one.

English versions of the administrator's guide (`README_ADMIN.md`) and of the recording format (`FORMAT_RRLOG_v5.md`); the French originals are now `README_ADMIN.fr.md` and `FORMAT_RRLOG_v5.fr.md`.

## RRA-V1.0.0 — 2026-12-02

The first public release: the DCS World server agent records each mission, an optional script sends it to your Ready Room, and an assistant installs and checks it all.

**The agent records every mission**
- One text file per mission, a `.rrlog`, in `Logs\ReadyRoom\` of the server instance: positions, events (shots, hits, kills, ejections, take-offs, landings), connected players, fuel and loadout of every aircraft, the mission's weather, and the agent's own load on the server (one line a minute).
- The remaining life of a target at each hit is recorded, with its initial life, also for ground vehicles.
- Three modes in `readyroom_agent.lua`: full, events only (no position is read, the lightest) and off.
- The agent uses no network, does not modify `MissionScripting.lua` and writes only to its own folder. After five failures in a row on one side it goes to sleep for the rest of the mission, says why in `dcs.log` and keeps measuring its load; an error of the agent never reaches DCS.
- The recording format is version 4, documented line by line in `FORMAT_RRLOG_v4.md`.

**The upload to a Ready Room is separate and optional**
- `envoi\readyroom_envoi.ps1` posts each finished `.rrlog` to your Ready Room, compressed, over HTTPS, with a token specific to your server. A recording in which no player connected is not sent.
- A scheduled task, "ReadyRoom - envoi", runs it at Windows startup and every 5 minutes, without a window. An upload at Windows shutdown can be added by hand.
- Each processed file gets a small marker beside it (sent, set aside, refused). A sent file is deleted 30 days later; a file that was not sent is never deleted.
- No other network call, no downloaded code, no elevation of rights, no module to install.

**The administrator's assistant**
- `ReadyRoom_Assistant.cmd` opens a window with a green, orange, red or grey badge (a word and a colour) for the agent, the upload, the scheduled task, the link with the Ready Room, the latest uploads and the upload at shutdown.
- The window wears the project's colours (night blue and gold banner with the insignia, Oswald lettering) and speaks English and French: an FR / EN switch in the banner changes every text at once, and the choice is kept in `ReadyRoom_Assistant.json` beside the package for the next launch. The brand files (insignia, font and its licence) are in `assistant\marque\`; if one is missing the window still opens, without the image or in a standard font.
- A footer carries three links: the project on GitHub, an email address and the Discord server “L'atelier DCS OS”.
- Install or update, test the link (name, connection, certificate, then token, without sending anything), run an upload pass now, uninstall.
- It finds the DCS server instance for the Windows account even when the “Saved Games” folder was moved to another disk.
- It saves a diagnostic as a text file beside the package, to attach to a message; the token never appears in it. The assistant does not use the clipboard.
- The window and the diagnostic show the credit line “Based on Squadron Ready Room Agent by MirabelleBenou and the 4th VEAW virtual wing”.
- An agent from a pre-release installed on the server is seen as older: the assistant offers “Install or update”.

**Documentation and licence**
- `README_ADMIN.md` (in French) is the detailed guide: installation with the assistant or by hand, settings, reading the log, measuring the impact on the server, the upload and its uninstallation.
- Released under the GNU AGPL-3.0-or-later, with an additional credit term under section 7(b) (see `LICENSE`).
