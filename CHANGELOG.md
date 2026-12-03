# Changelog — Squadron Ready Room Agent

What changes in the Squadron Ready Room Agent, release by release, for the people who install it.

### Version numbers

Each release is a GitHub release tagged `RRA-V<major>.<minor>.<patch>`, with the archive `ReadyRoom-Agent-RRA-V<major>.<minor>.<patch>.zip` attached:

- **Major** (**x**.0.0): a redesign, or a change that breaks an installation or the `.rrlog` format.
- **Minor** (1.**x**.0): a new capability for the administrator or for the Ready Room.
- **Patch** (1.0.**x**): fixes.

The components of the package carry the version of the release: the hook `readyroom_agent.lua` (written in the first line of every recording), the upload script and its installer in `envoi\`, and the assistant (shown in its diagnostic). In `RRA-V1.0.0` all of them are at 1.0.0. The `.rrlog` format has its own number, currently 4 (`FORMAT_RRLOG_v4.md`), which is the second field of the first line of every recording.

## Unreleased

English versions of the administrator's guide (`README_ADMIN.md`) and of the recording format (`FORMAT_RRLOG_v4.md`); the French originals are now `README_ADMIN.fr.md` and `FORMAT_RRLOG_v4.fr.md`.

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
