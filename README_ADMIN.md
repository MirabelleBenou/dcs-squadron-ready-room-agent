# Ready Room server agent — v1.8.0 — administrator's guide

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

**What the assistant shows of the settings it takes over** (from 1.3.1). The "Token" field stays empty on purpose: empty means "keep the current one". Under it, a line says which token is in place, without hovering: *Token in place: ••••••••a7Kq — leave the field empty to keep it*. The token is masked: eight dots, then its **last 4 characters only if it has 12 or more** (otherwise eight dots alone); never its length, never its start. The **Show** button, at the right of the field, shows the token in place in clear on that line, and what you typed in the field; a second click hides them again, and so does every refresh, a change of language and closing the window (the shown state is written nowhere); while the token is shown, the field and the small window offer neither Ctrl+C nor a context menu (a convenience, not a guarantee). The **Current settings** button (in the row of the update buttons) opens a small read-only window: the path of the configuration file the assistant read and each key present in it (`adresse`, `jeton` masked, with its own **Show** button, `dossier`, `saved_games`, `purge_jours`, `stable_min`, `borne_extinction_s`, `maj_mode`, `maj_pilotage`, and from 1.4.0 `bg_actif`, `bg_dossier`, `bg_coalition`, `bg_psql`), a missing key saying its default; without a readable configuration it says why. The tooltips of the "Upload" line give the same facts, with the token masked. The saved diagnostics do not change: the token never appears in them, not even masked.

If in doubt: click **Save diagnostics** and **attach the file** `diagnostic_<date>.txt` written next to the package (the window gives its path) to your report to the project. **The token never appears in it.** Without the window, the command `powershell.exe -NoProfile -ExecutionPolicy Bypass -File assistant\assistant.ps1 -Diagnostic` prints the same text.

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
- it writes only these markers (in `Logs\ReadyRoom\`), its log and its lock (next to itself). **No elevation of rights, no module to install. The only other network calls are the optional, off-by-default update check of §8 (a `GET` on your Ready Room, and a download from the project's GitHub releases only if you allow it), the optional, off-by-default Battleground layer of §9 (a `POST` on your Ready Room for the layer, and one per picture it asks for) and, only if you tick the box of §10, a waiting call that fetches the Ready Room's requests (a `GET`, and a `POST` for the result of each request).** The token is written only once, in its configuration, and never in the log.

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
7. **Stopping.** `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer_envoi.ps1 -Desinstaller` removes the task; it deletes no file. Also remove, if it is set, the shutdown script from `gpedit.msc`. You can then delete the `envoi\` folder.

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

## 10. The Ready Room's requests (optional, off by default)

From version 1.7.0 the upload script can let your Ready Room **ask** it for three things, instead of waiting for the next pass. **It does nothing until you tick the box in the assistant** (`ordres`, `false` by default); unticked, the script's pass is exactly what it was in 1.6.0: no call, the same log lines, the same exit code.

**The box.** In the assistant, under the update row: "Accept commands from the Ready Room" (unticked). It is written like the update settings, in `readyroom_envoi.json`, and the summary says "Ready Room commands: yes" or "no".

| key | values | effect |
|---|---|---|
| `ordres` | `false` (default), `true` | `true`: during the periodic pass, once the update check is done, the script opens a channel to your Ready Room and answers its requests. A missing or malformed value is `false`, and never makes the script refuse the configuration. |

**The three requests, and only these.**
- `rrlog`: send the finished recordings now, by the very pass of the script (the same code, the same rules and the same markers as the 5-minute pass). The answer gives the counters: sent, without player, refused, failed, in progress.
- `agent-maj`: run the update step of §8 now, **with your settings** (`maj_mode`, `maj_pilotage`): the Ready Room cannot install anything your settings do not already allow, and the address of an archive is still never given by it. The answer gives the state of the update afterwards. If a version was installed, the channel closes after the answer.
- `agent-version`: give the installed version and the state of the update, nothing else is done.

Any other request is answered "refused" ("unknown request of this version"). A request that fails is answered "failed" with the type of the error only; a failure of the channel never changes the exit code of the pass, nor the markers, nor the state of the update.

**How it works.** It is a waiting call (long polling), only in the periodic pass (never at Windows shutdown), after the `.rrlog` files, the Battleground layer and the update check. The script makes a `GET` on the address of your configuration, its last segment `rrlog` replaced by `ordres`, followed by `?attente=25`, with the same token and the headers `X-RR-Agent-Version`, `X-RR-Agent-Mode`, `X-RR-Agent-Pilotage` and `X-RR-Agent-Ordres` (the types it knows: `rrlog,agent-maj,agent-version`). The Ready Room holds the call for 25 seconds at most; if it has requests, it answers them (10 are handled at most per answer, 64 KiB at most; any request beyond the tenth is not run, it is answered "refused": the Ready Room never sends more than ten), and the script calls again at once. Redirections are not followed. The delay of a call is 35 seconds at most, reduced to the time left before 285 seconds from the start of the pass, and no call starts if that delay would be under 20 seconds. A `204` answer, or any failure (`5xx`, no answer, no reply within the delay), is followed by a pause so that the script never calls more than once every 20 seconds; a `404`, `401` or `403` closes the channel for this pass (the Ready Room is older, or refuses the token). Each request is answered by a `POST` on `.../ordres/<identifier>` before the next one is taken (15 seconds at most, never after 290 seconds: nothing goes over the network after that). A request that is handed over but not run (already handled in this pass, beyond the tenth, channel closed, more than 30 in the pass) is answered "refused" with the reason, as long as that rule allows it.

**How long.** The channel stays open for the pass only: it closes at 270 seconds, its last call at 290 seconds at the latest (no `GET` starts after 265 seconds, and a request that runs begins no later than 270 seconds), before the next 5-minute pass (the task never runs two passes at once). Each request has its own limit so that a long one cannot push the pass past 300 seconds: `rrlog` is not started after 200 seconds (answered "refused", "too late in this pass: ask again"), no recording starts to be sent after 225 seconds and the delay of a send is cut to the time left before 285 seconds (the detail then says "borne atteinte"); `agent-maj` is not started after 150 seconds, and its download keeps its 120 seconds. At most 30 requests are run in one pass, and a request identifier already handled in the pass is refused ("deja traite"), not run again. If the version installed changed during the pass (the update step installed one), the channel does not open.

**What leaves the server.** The result of each request, nothing else: its status (`fait`, `refuse` or `echec`), a short detail (200 characters at most, **never a path or a file name**: the counters, the state of the update, or the type of an error) and the version of the agent. Never the token, never the content of a recording. The headers above carry the version, your two update settings and the list of the types the script knows.

**The log.** One line per event, in the `ordres` file column: "channel opened", each request (identifier, type, status), each refusal or outage (the code, or "no answer" and the type of the error), and "channel closed: n calls, m requests (reason)". Never the token, never a path.

**What does not change.** The scheduled task and the loader are the same as in 1.6.0 (revision 1 and `"1"`): the new file `envoi\readyroom_ordres.ps1` is placed by the update like the others. If it is missing or broken, the log says so in one line and the pass ends as in 1.6.0. The recordings format (v6) does not change.

## 11. The server's state (optional, off by default)

From version 1.8.0 the upload script can tell your Ready Room, for each DCS instance the agent is installed in, whether a mission is running. Nothing is sent until you tick the box.

**The box.** In the assistant, on the line of the commands box: "Send the server state to the Ready Room" (unticked). It is the key `etat` of `readyroom_envoi.json` (`false` by default, `true`; a missing or malformed value is `false`).

**What leaves the server.** For each instance: the name of its folder, the server's name (from `Config\serverSettings.lua`), the state (running, paused, no mission, DCS stopped or unknown), since when, the mission's name, the **number** of players, with the version of the agent and the time of the reading. **Never sent:** players' names, UCIDs, addresses, passwords, paths.

**When.** At the start of each 5-minute pass, before the recordings. If the box of §10 is ticked too, the state is read again while the script waits for requests, and sent only when it has changed (otherwise the waiting call just says it is the same, in the header `X-RR-Agent-Etat`). It goes by `POST` to the address of your configuration, its last segment `rrlog` replaced by `etat`, 64 KiB at most.

**The `etat` folder.** When the box is ticked, the script creates `<instance>\Logs\ReadyRoom\etat\` (never through a link or a junction); the hook, which has no network access, writes one small file there, `etat.txt`, only if the folder exists. Unticking the box removes the file and the folder at the next pass, and so does uninstalling the agent. The script tells a stopped DCS from a running one by whether `Logs\dcs.log` is held.

**After an update**, an instance reads "unknown" until its next mission.

Do not hesitate to tell the project what bothers you, through one of these three channels (the same links are at the foot of the assistant's window):

- the Discord server "L'atelier DCS OS": https://discord.gg/X4h39UFWSp ;
- email: mirabellebenou@ikmail.com ;
- the *Issues* of the public repository: https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/issues.
