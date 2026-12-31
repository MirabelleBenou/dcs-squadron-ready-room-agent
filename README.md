![Squadron Ready Room Agent](.github/marque/banniere-ready-room-agent.png)

# Squadron Ready Room Agent

**The DCS World server agent of the Squadron Ready Room** — it records every mission on a dedicated server to a
`.rrlog` file and sends it to a Ready Room.

*[Version française](README.fr.md)*

![License](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue) ![Platform](https://img.shields.io/badge/platform-Windows-0078d6)

> ☕ **The agent is free and open source, and will stay that way.** If it helps your squadron, you can [support the project on Ko-fi](https://ko-fi.com/mirabellebenou). A big thank you for your support!

## What it does

- **Recording** — a single Lua hook, `readyroom_agent.lua`, writes one text file per mission, a `.rrlog`: positions,
  events (shots, hits, kills, take-offs, landings), connected players, fuel and loadout, weather, and the agent's own
  load on the server. The agent itself uses no network, does not modify `MissionScripting.lua` and writes only to its
  own folder, `Logs\ReadyRoom\`.
- **Upload to a Ready Room** — an optional, separate script, run by a Windows scheduled task, posts each finished
  `.rrlog` to your [Squadron Ready Room](https://github.com/MirabelleBenou/dcs-squadron-ready-room), compressed, over
  HTTPS, with a token specific to your server. The Ready Room builds the mission debriefings from it. Since 1.3.0 the
  same script can also keep the agent up to date, only if the administrator allows it (off by default: see
  `README_ADMIN.md`, §8); every update is checked (SHA-256) and can be undone.
- **The administrator's assistant** — a small Windows window (`ReadyRoom_Assistant.cmd`) that shows the state of each
  piece with a green, orange, red or grey light, and does the work for you: install or update, test the link with the
  Ready Room, run an upload pass now, save a diagnostic, uninstall. It speaks English and French: an FR / EN switch in
  its banner changes every text at once.

## What you need

- a dedicated DCS World server on **Windows 10 or 11**, with **Windows PowerShell 5.1** (included with Windows) and **.NET Framework 4.7.2 or later** (included with current Windows 10 and 11; the update refuses to open an archive without it);
- a **Ready Room** and the **agent token** its administrator gives you for your server;
- the Windows account that runs DCS, and administrator rights once, to register the scheduled task.

## Installation

The archive `ReadyRoom-Agent-RRA-V<x.y.z>.zip` is attached to each [release](https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases), with its SHA-256 in the
release notes.

1. **Unzip the archive into a folder of your own**, under your profile (for example `C:\Users\<account>\ReadyRoom\`),
   never under `Program Files` and never on a network path. Do not move the folder afterwards: the scheduled task
   points to it.
2. **Sign in to Windows with the account that runs DCS.**
3. **Double-click `ReadyRoom_Assistant.cmd`** and accept the administrator prompt (needed for the scheduled task). If
   Windows warns that the file comes from the Internet, choose “Run”.
4. **Enter your Ready Room's address and the token**, keep the agent and the upload ticked, then click **Install or
   update**. The assistant installs the hook, writes the upload configuration, registers the task and tests the link
   without sending anything.
5. **Restart DCS completely** (hooks are read only at startup), then click **Refresh**: the lights turn green.

The assistant's window once everything is in order (an example server, a fictitious address):

![The administrator's assistant: six green lights, the result of the link test](docs/captures/assistant-en.png)

The detailed guide — manual installation, settings, how to read the log, measuring the impact on your server — is
[`README_ADMIN.md`](README_ADMIN.md).

## Data collected

A `.rrlog` holds what happens on the server during a mission, **including the names and DCS identifiers of the
players who connect**. The exact content, line by line, is documented in [`FORMAT_RRLOG_v6.md`](FORMAT_RRLOG_v6.md).

Files are sent **only** to the Ready Room configured on your server, over HTTPS with your token; the agent sends
nothing itself, and a file in which no player connected is not sent. Nothing is sent anywhere else, no code is
downloaded except a mission uploaded from the Ready Room, if you ticked the box that allows it, and without the upload
script nothing leaves the server. Sent files are deleted from the server 30 days
after they were sent; a file that was not sent is never deleted.

**The server's state (on by default, from 1.9.0).** Once installed, the upload script also tells the same Ready Room, for each DCS instance the agent is installed in, whether a mission is running, its name, the server's name, the name of the instance's folder and the **number** of players, never their names. It also answers four commands of the Ready Room: send the recordings, check for an update, give the version and, from 1.10.0, send a diagnostic report of the agent (without the token, passwords, UCIDs or IP addresses). From 1.11.0, the box "Control the server from the Ready Room" (unticked by default) also lets it load, restart, pause, resume or stop a mission of the server's list. To turn them off: `"etat": false` and `"ordres": false` in `readyroom_envoi.json`. Details: [`README_ADMIN.md`](README_ADMIN.md), §10.

**The Battleground layer (optional, off by default, from 1.4.0).** If you tick the box in the assistant, the upload script also reads the DCS Battleground drawings of your server from the DCSServerBot database, **read-only**, through the server's own `psql.exe`, keeps only the coalition you choose, and sends them to the same Ready Room as one map layer. What leaves: the title, shape, position, colour and notes of each drawing, its author's name as typed in Battleground, its time of last change. What never leaves: the database address, account and password (read at each pass, never stored, never on a command line, in the log or in a file), hidden drawings, the other coalition, avatar addresses, non-HTTPS links, the other servers' rows, the users table. Details: [`README_ADMIN.md`](README_ADMIN.md), §9.

## Uninstalling

With the assistant: **Uninstall** (it asks what to remove: the task, the agent and, if you tick it, the upload
configuration with its token and the recordings), then restart DCS. By hand: delete `readyroom_agent.lua` from
`Scripts\Hooks\` and the `Scripts\ReadyRoom\` folder in the server's Saved Games folder and restart DCS; if you installed the upload, remove its task with
`installer_envoi.ps1 -Desinstaller` (see [`README_ADMIN.md`](README_ADMIN.md), section 7). You can then delete the
`Logs\ReadyRoom\` folder.

## License

[GNU AGPL-3.0-or-later](LICENSE) — free to use, modify and share, commercial use included, **provided the source code
of your version is published under the same licence**. Every interface must keep the credit line “Based on Squadron
Ready Room Agent by MirabelleBenou and the 4th VEAW virtual wing — https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent” (an additional term under section 7(b), see
[`LICENSE`](LICENSE)).

## Credits

Squadron Ready Room insignia: original artwork of the project; lettering from Oswald (SIL Open Font License 1.1), converted to outlines. The licence of the font is in [`.github/marque/OFL-Oswald.txt`](.github/marque/OFL-Oswald.txt).

Built for the DCS World virtual aviation community.

## The Squadron Ready Room family

- **[Squadron Ready Room](https://github.com/MirabelleBenou/dcs-squadron-ready-room)** — the web portal of the
  squadron, which receives what this agent records;
- **[DCS Mission Plan](https://github.com/MirabelleBenou/dcs-mission-plan)** — mission planning and briefing;
- **[DCS Mission Tools](https://github.com/MirabelleBenou/dcs-mission-tools)** — mission file editing;
- **[DCS Airfield Charts](https://github.com/MirabelleBenou/dcs-airfield-charts)** — airfield charts.

## Support

A question, a problem, an idea? The same three links are at the foot of the assistant's window.

- **GitHub** — [open an issue](https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/issues) on [dcs-squadron-ready-room-agent](https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent);
- **Email** — [mirabellebenou@ikmail.com](mailto:mirabellebenou@ikmail.com);
- **Discord** — [L'atelier DCS OS](https://discord.gg/X4h39UFWSp).

Changes, release by release: [`CHANGELOG.md`](CHANGELOG.md).

---

*This project is not affiliated with or endorsed by Eagle Dynamics, the developers of DCS World.*
