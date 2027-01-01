# Ready Room server agent — v1.10.0 — administrator's guide

*[Version française](README_ADMIN.fr.md)*

The agent is **three small files**: a loader (`readyroom_agent.lua`, which goes in `Scripts\Hooks\` and almost never changes), the agent itself (`readyroom_agent_noyau.lua`, the "core") and its settings (`readyroom_agent_reglages.lua`); the last two go in `Scripts\ReadyRoom\`. The loader re-reads the core and the settings **at the start of every mission**: updating the agent no longer needs a DCS restart, only the first installation of the loader does. During each mission it records positions, events (shots, kills…), connected players and its own load into a **local text file**. **The agent (the hook) still sends nothing** over the network. Sending the files to the Ready Room is a **separate, optional script** (§7), which only reads `Logs\ReadyRoom\` and posts the finished files to the Ready Room, over HTTPS: without it, nothing changes for you.

**What the agent does not do**
- it does **not** modify `MissionScripting.lua` and does not disable any DCS protection;
- it uses no socket, no `require` and no network access (the upload script of §7 is another file, which you install or not);
- it writes only to a folder of its own: `Logs\ReadyRoom\`.

On a version of DCS where the bridge between the agent and the mission no longer answers, the agent goes to sleep, says so in `dcs.log` (`[READYROOM] … pont muet`, "bridge silent") and keeps measuring the load. No dependency: no DCSServerBot, no Tacview.

If in doubt, the `eteint` mode (§4) or deleting the file switches it off entirely.

**The assistant finds the DCS instance even when the `Saved Games` folder has been moved to another disk**; it does not use the clipboard. Manual installation (§1 and §7) remains possible.

## Installing with the assistant (recommended)

The assistant is a small Windows window. It shows the state of each piece (the agent, the upload, the scheduled task, the link with the Ready Room, the recent uploads, the upload at shutdown) with a **green**, **orange**, **red** or **grey** light, and it does the work for you: install or update, test the connection, run a pass, uninstall. It finds the DCS instance, the account and the folders on its own. The **FR / EN** switch in the banner changes the language of the whole window at once; the choice is kept in the `ReadyRoom_Assistant.json` file, at the root of the package, and is used at the next launch (without it, the assistant takes the language of Windows).

1. **Unzip the package into a folder of your own**, under your profile (for example `C:\Users\<account>\ReadyRoom\`). **Never** under `Program Files`, nor in `Scripts\Hooks\`, nor on a network path. **Do not move this folder afterwards**: the scheduled task points to it.
2. **Sign in to Windows with the account that runs DCS.** That is the account the task will use (the assistant shows it, it does not ask for it).
3. **Double-click `ReadyRoom_Assistant.cmd`.** If Windows warns that the file comes from the Internet, choose “Run”. **Accept the administrator rights prompt**: the assistant needs it for the scheduled task. If you refuse it, nothing is done.
4. In the window, leave **the agent (hook)** and **the upload and its task** ticked, enter **the Ready Room address** (the root is enough) and **the token** given by the air wing, then click **Install or update**. The assistant puts the agent in place, writes the upload configuration, registers the task, then tests the connection (without sending anything) and tells you the result.
5. **Restart DCS completely** (hooks are only read at startup). Click **Refresh**: the lights turn green.

**What the assistant shows of the settings it takes over** (from 1.3.1). The "Token" field stays empty on purpose: empty means "keep the current one". Under it, a line says which token is in place, without hovering: *Token in place: ••••••••a7Kq — leave the field empty to keep it*. The token is masked: eight dots, then its **last 4 characters only if it has 12 or more** (otherwise eight dots alone); never its length, never its start. The **Show** button, at the right of the field, shows the token in place in clear on that line, and what you typed in the field; a second click hides them again, and so does every refresh, a change of language and closing the window (the shown state is written nowhere); while the token is shown, the field and the small window offer neither Ctrl+C nor a context menu (a convenience, not a guarantee). The **Current settings** button (in the row of the update buttons) opens a small read-only window: the path of the configuration file the assistant read and each key present in it (`adresse`, `jeton` masked, with its own **Show** button, `dossier`, `saved_games`, `purge_jours`, `stable_min`, `borne_extinction_s`, `maj_mode`, `maj_pilotage`, from 1.9.0 `ordres`, `etat` and `pilotage_serveur`, from 1.14.0 `arret_machine`, and from 1.4.0 `bg_actif`, `bg_dossier`, `bg_coalition`, `bg_psql`), a missing key saying its default; without a readable configuration it says why. The tooltips of the "Upload" line give the same facts, with the token masked. The saved diagnostics do not change: the token never appears in them, not even masked.

If in doubt: click **Save diagnostics** and **attach the file** `diagnostic_<date>.txt` written next to the package (the window gives its path) to your report to the project. **The token never appears in it.** From 1.10.0 the file ends with the agent's diagnostic report, and the window then offers to send that report to your Ready Room (§10). Without the window, the command `powershell.exe -NoProfile -ExecutionPolicy Bypass -File assistant\assistant.ps1 -Diagnostic` prints the assistant's part of that text, without the report, and sends nothing.

If the assistant finds no instance, it says which folder it looked in; attach the diagnostics to your report to the project.

What the assistant does not do: the upload at Windows shutdown (§7, point 5) remains manual (`gpedit.msc`), it only says whether it is set; it modifies neither `MissionScripting.lua`, nor the group policy, nor the firewall, nor the registry, and it uses the network only to test the connection and, when you click **Update**, to download the version your Ready Room designates (§8). To update: click **Update** when the "Update" light says a version is available (§8), or unzip the new package **in the same place** (or elsewhere, then relaunch the assistant: the task then points to the new folder) and click **Install or update** again.

---

## 1. Installing by hand

1. Locate the "Saved Games" folder of the server instance: `C:\Users\<account>\Saved Games\DCS.openbeta_server`.
2. In that folder, open `Scripts\Hooks\`. If `Scripts` or `Hooks` does not exist, create them.
3. Copy `readyroom_agent.lua` (the loader) into it.
4. Next to `Hooks`, create `Scripts\ReadyRoom\` and copy `readyroom_agent_noyau.lua` and `readyroom_agent_reglages.lua` into it. **Never put the core in `Scripts\Hooks\`**: DCS would load it on its own.
5. **Restart DCS completely** (shut the server down, start it again). Hooks are only read at startup: simply changing mission is not enough. **This restart is the last one**: afterwards, a new core (and any change of the settings) is picked up at the start of the next mission, without restarting DCS.

## 2. Checking that it runs

When a mission starts, `dcs.log` must contain a line like this (it reads “recording to …”):

```
[READYROOM] enregistrement dans C:\Users\...\Saved Games\DCS.openbeta_server\Logs\ReadyRoom\rr_20261022-190000_<mission>.rrlog (mode complet)
```

To see only the agent: search for `[READYROOM]` in `dcs.log` (the `Logs` folder of the instance).

## 3. Where the recordings are

`<Saved Games>\DCS.openbeta_server\Logs\ReadyRoom\` — one file per mission, named `rr_<UTC date>_<mission name>.rrlog`. It is text: you can open it in an editor. Order of magnitude: **about 2 MB per hour of mission for an air wing evening (about a hundred aircraft, most of them parked), 1 MB compressed**. **If the upload script of §7 is installed, it deletes the sent files 30 days after they were sent** (a file that was not sent is never deleted); without it, nothing is deleted: cleaning up is up to you.

The file is complete when its last line starts with `F`: it is **always the last one**, and is written only at the end of the mission. Stop the mission cleanly (do not kill the process) for it to be written. After a crash, the file remains readable, missing at most the last 10 seconds. A `Z` line, if it is in the file, says that the agent went to sleep and why (see the safeguard, §4).

## 4. Setting, switching off, uninstalling

The settings are in `Scripts\ReadyRoom\readyroom_agent_reglages.lua` (open it with a text editor). **A change takes effect at the start of the next mission, without restarting DCS** (the file is re-read only at the start of a mission, never during one). A missing line takes its default value; updating the agent never touches this file. If the file cannot be read, the previous settings keep serving (and `dcs.log` says so).

| line | effect |
|---|---|
| `MODE = "complet"` | positions + events + players + load (default setting) |
| `MODE = "evenements"` | events, players and load only: **no position is read**, this is the lightest mode |
| `MODE = "eteint"` | the agent does nothing any more (no file, no reading) |
| `SEUIL_AIR_M = 2` | an aircraft that has not moved by more than 2 m is only sampled every `GARDE_AIR_S` seconds: leave as is |
| `SEUIL_AIR_CAP = 2` | same for its heading, in degrees: leave as is |
| `GARDE_AIR_S = 60` | seconds between two samples of a motionless aircraft: leave as is |
| `DECOUPE_H = 4` | a recording is cut into parts of 4 mission hours at most (`0` = never cut on duration) |
| `DECOR_MAX = 2000` | the most `O` lines of category `decor` (buildings, trees and other map objects that an event names) written per part of a recording; beyond it the agent writes no more for that part and notes it once in `dcs.log`: leave as is |
| `VIDE_MIN = 15` | when players have been connected and none is left for 15 real minutes, the recording is cut there, so that an idle server does not keep one file open for days (`0` = never cut on emptiness) |

The other lines of the file set the sampling rates; leave them as they are unless the project says otherwise.

A cut closes the file (last line `F`, reason `partie`) and opens the next one at once, which can be read alone; the upload sends a closed part at its next pass, without waiting for the end of the mission. See `FORMAT_RRLOG_v6.md`.

If a value is invalid, the agent notes it in `dcs.log` (`configuration invalide`, "invalid configuration") and stays inactive: it never disturbs DCS.

**Uninstalling**: with the assistant, the **Uninstall** button (it asks what to remove: the task, the agent and, if you tick it, the upload configuration with the token and the recordings); the assistant removes the loader, the core and the settings (the settings are kept in the `corbeille` folder of the package); or by hand: delete `readyroom_agent.lua` from `Scripts\Hooks\` and the `Scripts\ReadyRoom\` folder, then restart DCS. You can also delete the `Logs\ReadyRoom\` folder. If you installed the upload (§7), remove it too (§7, last point).

**Safeguard**: if the agent meets 5 failures in a row on the same side, it goes to sleep until the end of the mission: it writes a `Z` line with the cause, notes it in `dcs.log` with the prefix `[READYROOM]` (for example `[READYROOM] sommeil pour le reste de la mission : collecteur:pont muet`, "sleeping for the rest of the mission"), and stops the part of the agent that runs inside the mission. **It keeps measuring the load** (one `S` line per minute) and noting the players until the end of the mission, when the `F` line is written. If the bridge does not answer, it retries a few times (5 polls, one every 10 seconds), then tells you and steps aside. An error in the agent never reaches DCS.

## 5. Measuring the impact on your server

An `S` line is written in the file **every minute**. It contains in particular:
- the server's frames per second (average over the minute) and the longest interval between two frames, in ms;
- the time spent in the agent's code over the minute, in ms;
- the duration of the longest poll, in ms.

These lines are used to measure the real cost; **they keep being written even if the agent has gone to sleep**. If you notice a slowdown, switch to `MODE = "evenements"` or `"eteint"` and note what time it was, to report it to the project.

## 6. What to attach to a report

1. the `.rrlog` file of the session, **zipped** (if the upload of §7 is installed, the script sends the file to the Ready Room itself);
2. the `dcs.log` file of the same session (the agent writes its warnings there, prefixed `[READYROOM]`).

Remember to retrieve it before the next DCS restart: `dcs.log` is replaced at each launch (the old one becomes `dcs.log.old`).

---

## 7. Uploading to the Ready Room, by hand (optional)

The agent itself sends nothing. The upload is **a separate script**, `envoi\readyroom_envoi.ps1`, run by a **Windows scheduled task** (at startup, then every 5 minutes) and, if you set it up, at Windows shutdown. You can choose not to install it: everything else in this guide remains true.

**What it sends, and nothing else**
- it reads **the `Logs\ReadyRoom\` folder of each DCS instance** of the account (the folders directly under `Saved Games` that have a `Logs\ReadyRoom` folder, 32 at most; links and junctions are ignored; an unreadable folder does not stop the pass; the key `saved_games` of the configuration gives the root, derived from `dossier` when absent), not their subfolders, and posts each **finished** `.rrlog` file to the Ready Room, compressed, over **HTTPS**, with a **token specific to your server** (given by the air wing);
- a file is finished when its last line starts with `F`, or when it has not been modified for 15 minutes **and nobody is writing it any more** (at Windows shutdown, it is enough that nobody is writing it); a file still in progress is left for the next pass;
- **a file in which no player connected is not sent**;
- next to each processed file, it puts **a small marker** (one line of text): `.envoye` (received), `.sansjoueur` (skipped), `.refuse` (the Ready Room refused it: it is not sent again);
- an upload that fails (network, Ready Room outage) is not marked: the file is sent again at the next pass;
- it writes these markers (in `Logs\ReadyRoom\`), its log, its lock and the signal `readyroom_envoi.ceder` (next to itself), and the `etat` folder of §10. The agent runs with the rights of the account that runs DCS. **If that account is an administrator, the task has all of its rights**, even when registered with limited rights: prefer a standard account for DCS. **No module to install. The only other network calls are the optional, off-by-default update check of §8 (a `GET` on your Ready Room, and a download from the project's GitHub releases only if you allow it), the optional, off-by-default Battleground layer of §9 (a `POST` on your Ready Room for the layer, and one per picture it asks for) and, unless you switch them off, the exchanges of §10: the server's state (a `POST`) and a waiting call that fetches the Ready Room's commands (a `GET`, and a `POST` for the result of each command), plus one `POST` of the diagnostic report when it is asked for and, box ticked only, the `GET` that fetches from your Ready Room the file of an uploaded mission.** The token is written only once, in its configuration, and never in the log.

The log names the instance on each line (`Instance\file`). You can install or update the agent while DCS is running: the assistant then says that the new agent will be loaded at the next DCS start and that the running mission keeps its agent version.

**Installing**
1. Put the `envoi\` folder **in a folder where the account that runs DCS can write** (the log and the lock are created there), for example under its profile: `C:\Users\<account>\ReadyRoomEnvoi\`. **Never under `Program Files`**, nor in `Scripts\Hooks\`.
2. Copy `readyroom_envoi.exemple.json` to `readyroom_envoi.json` and fill it in: `adresse` and `jeton` are given to you by the air wing; `dossier` is the full path of `Logs\ReadyRoom\` (in this file, double the backslashes: `C:\\Users\\<account>\\Saved Games\\DCS.openbeta_server\\Logs\\ReadyRoom`). Leave the other three settings (`purge_jours` 30, `stable_min` 15, `borne_extinction_s` 90) as they are unless the project says otherwise. The script refuses a configuration that is incomplete or that keeps the `<…>` of the example, and says so.
3. Open **PowerShell as administrator**, go to the folder where you put `envoi\`, then run:
   ```
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer_envoi.ps1 -Compte <DOMAIN\account>
   ```
   **`-Compte` is mandatory**: give it the Windows account that runs DCS, for example `-Compte <DOMAIN\account>` (or `.\account` for a local account), and not the administrator account you may be signed in with. The installer checks the configuration (and installs nothing if it is rejected, saying why), then registers the task **"ReadyRoom - envoi"**: at Windows startup, then every 5 minutes, with that account, **without a logged-on session and without a window** (nothing steals focus from DCS) and without storing a password. It touches nothing else: no group policy, no firewall, no DCS.
4. **Checking.** After a few minutes, open `readyroom_envoi.log` (next to the script): one line per fact, with the UTC date, for example `… envoye 201`. In `Logs\ReadyRoom\`, each processed file has its marker. You can also run a pass by hand: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Users\<account>\ReadyRoomEnvoi\readyroom_envoi.ps1`. A `jeton refuse 401` line means the token is wrong or out of date: tell the administrator of your Ready Room; an `echec` line makes up for itself at the next pass. The log rolls over to `readyroom_envoi.log.1` beyond 1 MB.
5. **The upload at Windows shutdown** (optional; Windows 10 or 11 **Pro**: the Home edition has no `gpedit.msc`). It is not installed by script: `gpedit.msc` › Computer Configuration › Windows Settings › Scripts (Startup/Shutdown) › **Shutdown** › **PowerShell Scripts** tab › **Add**: the full path of `readyroom_envoi.ps1`, with the parameter `-Mode extinction`. It sends what is finished at the moment of shutdown, and starts no new upload beyond 90 seconds (`borne_extinction_s`). Windows runs this script with the system account; if you prefer not to set it up, **the next startup sends what remains**.
6. **The purge.** A sent (or skipped) file is deleted, with its marker, **30 days** after the marker was written (`purge_jours`). A file that was not sent is never deleted.
7. **Stopping.** `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer_envoi.ps1 -Desinstaller` removes the task; it deletes no file. A pass that is running finishes by itself within a few minutes: wait for it before deleting the `envoi\` folder. Also remove, if it is set, the shutdown script from `gpedit.msc`. You can then delete the `envoi\` folder.

## 8. Updating the agent from the upload script (optional, off by default)

From version 1.3.0 the upload script can also keep the agent up to date. It never does so on its own initiative: it only follows what **you** allow in `readyroom_envoi.json`.

**What it sends.** At the end of a pass, **at most once an hour** (and after any pass that posted a recording), it makes **one** `GET` on the address of your configuration, its last segment `rrlog` replaced by `version`, with the same token, and these five headers: `X-RR-Agent-Version` (the installed version, read from `maj.json`), `X-RR-Agent-Mode` (`prevenir` or `automatique`, your setting), `X-RR-Agent-Pilotage` (`1` or `0`), `X-RR-Agent-Etat` (`a-jour`, `disponible`, `installee`, `manuelle` or `echec`) and `X-RR-Agent-Detail` (the reason of a failure, 200 characters at most, never a path). It receives the version your Ready Room designates and its SHA-256. A missing, refused or malformed answer does nothing.

**Your two settings** (both optional; without them: `prevenir` and no driving, so nothing is ever installed):

| key | values | effect |
|---|---|---|
| `maj_mode` | `"prevenir"` (default), `"automatique"` | `prevenir`: the assistant's "Update" light turns orange when a newer version is designated, nothing is installed (exception: with the box below ticked and the Ready Room in manual mode, the light is green, "Managed by the Ready Room: <version> available", and there is nothing to do here). `automatique`: the script installs it by itself. |
| `maj_pilotage` | `false` (default), `true` | `true`: you let the Ready Room drive: its mode (`prevenir` or `automatique`) replaces yours, and its "now" triggers the installation. `false`: whatever the Ready Room says, only your mode counts. |

The assistant shows both (a mode list and a box "Updates decided by the Ready Room") and writes them for you. When the box is ticked, the list of the mode is greyed (its value is kept as it is) and a short note says "decided by the Ready Room", followed by its mode (": manual" or ": automatic") when the Ready Room has designated one; unticked, the list comes back with the kept value.

**What it will and will not do.** The address of the archive is **never given by the Ready Room**: the script builds `https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/releases/download/<version>/ReadyRoom-Agent-<version>.zip` itself (the redirection GitHub answers with is followed only to GitHub's own storage hosts, over HTTPS), and the download never carries your token. It checks the SHA-256 it was given **before** opening the file, accepts 20 MiB at most, refuses any entry that would land outside the package or on a protected file (your configuration, `maj\`, the log), and **never installs an older version** this way. The agent core is replaced in every instance where the agent is in place, the files of the package are replaced, each written beside and then renamed; your settings of each instance and `readyroom_envoi.json` are **never touched**; the loader is rewritten only if its own revision changes (DCS then reads it at its next start; the light stays orange until then). The folder keeps its name and its place.

**Going back.** Before the first replacement, the version in place is copied to `maj\precedente\` (with a manifest). If anything fails halfway, everything already replaced is put back from there and the state becomes `echec` with the reason (the "Update" light turns red). The assistant's button **Back to the previous version** puts `maj\precedente\` back, byte for byte, by the same code (your settings stay). The manifest is checked in full first (each saved file, each target inside a Saved Games folder the assistant knows, only the agent core or the loader): a single malformed entry refuses the whole return and nothing is written. After a voluntary return, the version you left is not installed again by itself.

**When it asks you to do it by hand.** If the scheduled task itself changes in a release (its revision in `maj.json`), the script does not install: the state is `manuelle` (red) and **the assistant's "Update" button does it** (it has the rights to register the task again). A lock (`maj\verrou`, taken over after 30 minutes), held from the opening of the archive to the end of the placing, keeps two installations apart; a marker `maj\encours` is written before the first replacement and removed after: if it is still there on the next pass (or when the assistant opens), the previous version is put back and the state is `echec` ("pose interrompue"). A failure that cannot change by itself (wrong SHA-256, refused archive, changed task, .NET too old) is not retried while the version and the SHA-256 designated by the Ready Room stay the same, even with "now"; a passing failure is retried at the next call (once an hour at most). **.NET Framework 4.7.2 or later is required** to open the archive: without it the state is `echec` and the assistant's light says so. The assistant and the script write `maj\etat.json` under a short common lock; `maj\etat.json` and the log tell what happened. **Nothing is written outside the package and the instances' Scripts folders.**

## 9. Battleground drawings (optional, off by default)

If your server runs DCSServerBot with the **Battleground** plugin, the upload script can also send the drawings your pilots make on the Battleground map (marks, zones, routes, circles, recon points, missions with their tasks) to the Ready Room, as one map layer. **It does nothing until you tick the box in the assistant** (`bg_actif`, `false` by default); without it, the script's pass is exactly what it was.

**What it does, at each 5-minute pass, after the `.rrlog` files and before the update check.**
- It reads Battleground's configuration file, whatever its name, in the folder you choose (the folder that holds that file, often `DCSBattleground.json` or `config.json`): the `database` key (the account of the DCSServerBot database) and the `servers` list. In that folder it looks at the `.json` files (not those of the sub-folders) and uses the one that holds a `database` address and a `servers` list; the file is never renamed or changed. If several files fit, the one whose `servers` names this DCS server wins; files that point to different databases with no way to choose are refused, and nothing is sent. **The account and its password are read at each pass and never kept**: not in `readyroom_envoi.json`, not in the log, not in any file, not on a command line; the password reaches `psql` through its own environment only.
- It finds the name of the DCS server of this instance in `<instance>\Config\serverSettings.lua` (as DCS writes it, or as DCSServerBot rewrites it) and checks that Battleground knows it (`dcsname` in `servers`).
- It runs the server's own `psql.exe` (the one of the PostgreSQL installation: `bg_psql` if you give a path, else the highest version found in the registry), in a **read-only transaction**, with **one `SELECT`** on the three Battleground tables of drawings, missions and tasks. Nothing else is read (no user table), nothing is ever written to the database.
- It keeps **only the coalition you choose** (`bg_coalition`: `blue` or `red`; there is no default, nothing is sent without it) and sends the layer, compressed, over HTTPS to the same Ready Room, with the same token (`POST` on the address of your configuration with its last segment `rrlog` replaced by `battleground`). The whole layer is sent at each pass, even empty, so that a cleared layer shows.

**The pictures.** A Battleground drawing of any type can carry pictures. Battleground keeps them in its own pictures folder, the `assets_path_external` key of the configuration file it reads (a full path). The agent reads that folder at each pass, only for the drawings it keeps: it accepts PNG, JPEG, WebP and GIF, **recognised by the first bytes of the file, never by its name**, 8 MiB at most each, 10 per drawing, 300 different pictures and 256 MiB read at most per pass. It refuses a name that is not a plain file name of that folder (no sub-folder, no `..`, no link), a missing, empty or too large file, and any other type; a refused picture is counted, never named in the log, and **never stops the layer**, which is sent as without it. The layer names each picture by its SHA-256; **a picture leaves the server only if the Ready Room asks for it** (it answers the layer with the pictures it does not hold yet): the agent then sends them one per request (`POST` on the address of the layer followed by `/images`), at most 32 MiB and 120 seconds per pass, the rest at the next pass. A Ready Room that does not ask receives none. The log says, in one line, how many pictures were read and skipped (with the reasons) and how many were sent: never a path or a file name. Without the key, or if the folder does not exist, no picture is read (the log says so).

**What leaves the server, and what never does.** Leaves: the title, the shape and the position of each drawing, its colour, its notes (at most 20 tasks per mission, 10 `https` links per drawing), the name of its author as typed in Battleground, and the time of its last change, and the pictures of the drawings kept, when the Ready Room asks for them. **Never sent:** the database address, account or password; hidden drawings; the other coalition; the authors' avatar addresses; links that are not `https`; the rows of the other servers; the table of users. A drawing that cannot be read is skipped and counted. More than 2,000 objects or more than 1 MiB of JSON is taken for an error: nothing is sent. **A failure of the layer never delays or blocks the `.rrlog` upload**: the log says why (one line, `calque`), the next pass tries again. If the Ready Room answers `403` or `404` (the layer is not enabled for this instance, or the Ready Room is older), the script waits an hour before trying again (the time of the last refusal is the only thing it writes, in `calque\etat.json` next to the script).

**The settings** (in `readyroom_envoi.json`; the assistant writes them for you; a missing or malformed value is the default, and never makes the script refuse the configuration):

| key | values | effect |
|---|---|---|
| `bg_actif` | `false` (default), `true` | `true`: the layer is read and sent at each pass. |
| `bg_dossier` | a full path | the folder that holds Battleground's configuration file (often `DCSBattleground.json` or `config.json`). |
| `bg_coalition` | `"blue"`, `"red"` (no default) | the coalition whose drawings are sent. |
| `bg_psql` | a full path (optional) | the `psql.exe` to use, if the registry does not find it. |

**In the assistant.** A box "Battleground drawings", under the update row: the box "Send the Battleground drawings to the Ready Room" (unticked), the folder that holds Battleground's configuration file (often `DCSBattleground.json` or `config.json`) with **Browse…**, the choice **Blue / Red** (none chosen at first) and **Try reading**. The field, the choice and the button are greyed while the box is unticked. Under the folder, one line checks it, without connecting to the database: the name of the configuration file found (for example "DCSBattleground.json found"), the database as `account@host:port/database` (never the password), the DCS server of this instance found or not in `servers`, `psql` found or "psql not found". **Try reading** does everything a pass does up to the JSON, **sends nothing and writes nothing**, and says "12 drawings of the blue coalition ready to be sent (1 skipped)" or why it cannot. Under the folder, the line also says whether Battleground's pictures folder was found ("images folder found", "images folder not found: <path>" or "no images folder in the configuration (assets_path_external)"), and **Try reading** adds "· 3 images (1 skipped)" or "· no images" to its answer (it reads and hashes the pictures like a pass, and sends nothing). **Current settings** and the tooltips of the "Upload" line list the four keys, with "(default: …)" for a missing one.

## 10. What the agent exchanges with the Ready Room

This chapter applies as soon as the upload script of §7 is installed. **Reading is on by default, acting takes one box.**

**What is sent by default**
- the finished **recordings** (§7);
- the **state** of each DCS instance the agent is installed in: the name of its folder, the server's name (from `Config\serverSettings.lua`), the state (running, paused, no mission, DCS stopped or unknown) and, when it is unknown, why, since when, the mission's name, the **number of players** and the time of the reading; with it (from 1.11.0), for each instance, the agent version that is running, the one installed in the instance and, if they differ or DCS is stopped, what the installed one is waiting for (the next mission, the next start of DCS, or a failed load);
- the **version** of the agent, with your two update settings (§8);
- for each command of the Ready Room, its result: a status, a short detail and the version;
- **only when asked for**, a diagnostic report (below);
- **with the server-control box ticked only** (below), the list of the missions of each instance: their names, never their paths.

**The recordings contain the players' names and DCS identifiers (UCIDs).** The server's state and the results of commands never carry players' names, UCIDs, addresses, passwords or paths. The token is only used to authenticate.

**Four commands, and only these, while the server-control box is unticked.** The Ready Room can ask to: send the recordings now (`rrlog`), check for an update (`agent-maj`, with your settings: it installs nothing you do not already allow), give the version (`agent-version`), send a diagnostic report (`diagnostic`, from 1.10.0). Any other request is refused. The box described at the end of this chapter adds the mission commands. From 1.11.0, a request to send the recordings, check for an update or send a diagnostic that arrives too late in a pass is kept for the next one, one to three minutes later, instead of being refused; the script notes its id, type and time of arrival in `readyroom_envoi.ordres`, next to itself (30 at most, dropped after 15 minutes).

**The task now runs almost all the time.** After its pass, the script waits for commands (a waiting `GET` to your Ready Room, never a port opened on your side) until 4 min 30 s after its start, then the 5-minute task takes over again. The upload at Windows shutdown and the assistant's "Run a pass" take over from it within seconds when the script is waiting for a command: they put the small file `readyroom_envoi.ceder` next to the script, and the channel closes. During a pass or a command, shutdown and the assistant wait 15 s at most, then give up. For the state, the script creates `<instance>\Logs\ReadyRoom\etat\` (never through a link or a junction); the hook, which has no network access, writes `etat.txt` there. After an update, an instance may read "unknown" until its next mission.

**The diagnostic report** (from 1.10.0). A read-only text, in English, to troubleshoot a server that is hard to reach. It leaves the server only when it is asked for: by the `diagnostic` command (`"ordres": false` turns it off), or with **Save diagnostics** in the assistant, which adds the report to its file and then asks whether to send it as well (**No** is preselected; only the report is sent, not the rest of the file; `"ordres": false` does not affect the assistant). It is sent with your token, 256 KiB at most (the oldest log lines are cut first).

- **What it contains:** the versions (package, upload script, Windows, PowerShell); your upload settings without the token; the scheduled task; the last 300 lines of `readyroom_envoi.log`; and, for each instance with the agent: its state and cause, `etat.txt`, `erreur.txt`, `api.txt`, whether DCS holds `dcs.log` and when it was last written, the lines of `dcs.log` written by the agent (the first 20 and the last 80), the 40 most recent files of `Logs\ReadyRoom` (name, size, date), the agent version of the last recording and, from 1.11.0, the agent versions (running, installed, awaited).
- **What it never contains:** the rest of `dcs.log`, the content of a recording (beyond that agent version), the token, passwords, UCIDs, IP addresses, account or machine names. A filter replaces them with `[masque]` on the finished text; if the filter fails, the report is neither sent nor written. Mission and instance names can appear.

**An unknown state says why** (from 1.10.0):

| Cause | What it means |
|---|---|
| `attend-mission` | the instance still runs an older agent: it waits for its next mission |
| `erreur-hook` | the agent inside DCS cannot write the state (see `erreur.txt`) |
| `fige` | DCS is running and has not given its state for more than 2 minutes |
| `dossier` | the state folder is refused (link or junction) |
| `illisible` | `dcs.log` cannot be read |
| `sans-fichier` | DCS is running, no state has been written, and there is nothing more to say |

**`erreur.txt` and `api.txt`** (from 1.10.0), in `Logs\ReadyRoom\etat\`. When the agent inside DCS fails to write the state, it writes why in `erreur.txt` (one line: time, agent version, step, message), tries again every minute, and removes the file once it succeeds. At each mission start it also writes `api.txt`, one line saying which DCS server functions exist on your server, and what a successful write, close and rename return there (tried on a file of its own, removed at once); it calls none of the server functions for that.

**Switching off.** In `readyroom_envoi.json`: `"ordres": false` for the commands, `"etat": false` for the state (the `etat` folder is then removed at the next pass). A missing key is `true`; a value that is neither `true` nor `false` is `false`. A choice already written is kept, and the assistant does not touch it. The recordings and the update keep their own settings (§7, §8).

**The box "Control the server from the Ready Room"** (assistant, unticked; key `pilotage_serveur`, `false` by default). **Ticked, it lets the Ready Room act on the missions** (from 1.11.0). If you ticked it with 1.9.0 or 1.10.0, it takes effect with this version. It allows, and nothing else:
- load a mission of the server's own list;
- restart the current mission;
- pause and resume;
- stop the mission;
- set the **automatic pause** (from 1.12.0, below);
- **upload a mission** to the server and **delete one** (from 1.13.0, below).

DCS itself (start, stop) will come with later versions.

**Uploading and deleting a mission** (from 1.13.0). **A mission carries scripts: uploading one means running code inside DCS. The Ready Room keeps this for its administrators, flight leaders and their deputies.**

- **Upload.** A `.miz` file, 100 MB at most, goes to the instance's `Missions` folder and joins the server's list. It is not loaded. The script downloads it from your Ready Room, then checks its size, its checksum and that it is a mission before putting it in place. A file already there is only replaced if you ask for it.
- **Delete.** The mission leaves the server's list and its file goes to the bin.
- **The bin** is `Missions\ReadyRoom-corbeille`, on the server. A deleted or replaced file stays there for 30 days; the agent then erases its own files, once a day, box ticked. Uninstalling does not touch it. To take a file back, remove `.corbeille` and the date from its name.
- **With DCSServerBot**, delete from the bot, because it tracks the list by position: the Ready Room refuses to. Uploading and replacing still work, except for a mission the bot has already loaded: replace it from the bot, which keeps its own copy; the Ready Room refuses it. The Ready Room is told the bot is there.
- **Left where they are:** files outside the instance's `Missions` folder, used by another instance, or held by Windows: the mission leaves the list, the file does not move.
- **What is refused:** deleting or replacing the running mission; deleting the mission the server starts on (the one `serverSettings.lua` points to; replacing it is still allowed when it is not running); a name longer than 100 characters, with a folder separator or a character Windows forbids, a reserved name, or ending with a dot or a space; a file over 100 MB or one that is not a mission; a name already taken, without asking to replace it; not enough free disk space; a `Missions` folder that is missing, or is a link or a junction; and any upload or deletion while DCS is stopped.
- **DCS forgets these changes when it stops.** The agent applies them again each time DCS starts, without writing into `serverSettings.lua`. Untick the box and it stops doing so, and the files stay where they are.

**Automatic pause** (from 1.12.0). It is set from the Ready Room, instance by instance, and says whether the mission pauses by itself. Four choices:

| Choice | What the agent does |
|---|---|
| **DCS's own setting** (default) | nothing: DCS behaves as it is set |
| **never** | the mission is set running again |
| **without players** | paused when nobody is connected, running as soon as a player joins |
| **on load** | a mission that loads is paused; the first player joining and the last one leaving leave it as it was |

The agent applies the choice inside DCS as soon as it receives it, then when a mission loads, when the first player joins and when the last one leaves. At each of these moments it holds it for 10 seconds, then leaves it alone: a pause or a resume asked from the Ready Room wins until the next moment. The rule can be set while DCS is stopped, and stays in place from one mission to the next. **The agent does not edit `serverSettings.lua`**, and DCS's own setting (`resume_mode`) stays DCS's.

**Players are told first.** With players connected, the Ready Room can ask for a notice 1 or 5 minutes ahead: it shows in the chat and on screen, again 1 minute and 10 seconds before the end. The command can be cancelled until then, and is carried out at once if the last player leaves.

**Safeguards.** Only a mission of the server's list can be loaded. A command is refused if the mission is no longer the one seen in the Ready Room. A command DCS does not take within 15 seconds is dropped, never played later. `serverSettings.lua` is read, never written.

**What else leaves your server, box ticked only:** the names of the missions of the list (100 at most), never their paths, and which one is running; the result of each mission command; and, in the state, whether the instance can be driven right now and its automatic pause rule.

**How it works.** The script creates `<instance>\Logs\ReadyRoom\commande\` (never through a link or a junction). The agent inside DCS, which has no network access, reads the order there and writes the result; without that folder it does none of this. An instance can be driven from its first mission run by the new agent. The mission commands arrive through the command channel: with `"ordres": false`, none arrives.

**Turning it off.** Untick the box (or set `"pilotage_serveur": false`). While the script is waiting for commands, it takes effect within moments; otherwise when it next looks, at the latest at its next pass (within 5 minutes, or at once with **Run a pass** in the assistant). An order not yet played, including one announced to the players, is then refused; until then, it can still be carried out. A mission load already under way is not undone. The automatic pause rule is erased: tick the box again and it starts from DCS's own setting. The `commande` folder is removed once the results of what was played have reached your Ready Room (15 minutes at most); meanwhile nothing in it can be played. With `"ordres": false` it is removed at once. Uninstalling removes the folder too.

**The box "Shut down the machine from the Ready Room"** (from 1.14.0; assistant, under the previous one, unticked; key `arret_machine`, `false` by default). It only counts with "Control the server": greyed without it, and unticking that one unticks this one. An update never ticks it. **Ticked, it lets the Ready Room shut down the server's machine** (Windows only); the Ready Room keeps this for its administrators, flight leaders and their deputies.

**A machine that is off cannot be started again from the Ready Room.** Someone has to go to it, or you need another way to power it on.

The sequence:

1. **Notice** (none, 1 or 5 minutes): players are told in the chat and on screen. The command can be cancelled until the notice ends, and it ends at once if the last player leaves.
2. **DCS is closed**, on every instance where the agent is installed, by the agent inside DCS. A DCS that no longer responds, or is not closed after 60 seconds, has its process terminated: its own only. If the script cannot tell for sure which one it is, it terminates none and goes on.
3. **The recordings are sent**, for 150 seconds at most (less if `borne_extinction_s` is smaller). What does not leave goes at the next start.
4. **Windows is shut down completely**, with a 30-second delay. **Other open programs close without saving.**

Meanwhile there is no ordinary upload, no update and no other command.

**What is refused, with nothing touched:** the box unticked; an account without the right to shut Windows down; a shutdown without notice asked while players the Ready Room was not showing are connected; a notice asked while players are on an instance whose agent inside DCS is still older than 1.14.0 (it could not warn them: wait for its next mission); a shutdown already under way, or a command received more than 2 minutes earlier.

**The right to shut down.** The task's account needs the "Shut down the system" right. It is usually there on Windows 10 and 11; on Windows Server, a standard account may not have it. Without it the command is refused.

**When in doubt, the machine stays on.** If the script is interrupted on the way, if Windows restarts, or if the machine is suspended while the notice is running, the order is dropped. The current order is noted in `readyroom_envoi.arret`, next to the script. To stop it: untick the box; while the notice is running, the shutdown is then dropped. Once DCS is closing, nothing stops it from the Ready Room.

Do not hesitate to tell the project what bothers you, through one of these three channels (the same links are at the foot of the assistant's window):

- the Discord server "L'atelier DCS OS": https://discord.gg/X4h39UFWSp ;
- email: mirabellebenou@ikmail.com ;
- the *Issues* of the public repository: https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/issues.
