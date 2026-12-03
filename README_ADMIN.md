# Ready Room server agent — v1.0.0 — administrator's guide

*[Version française](README_ADMIN.fr.md)*

The agent is **a single file**, `readyroom_agent.lua`. During each mission it records positions, events (shots, kills…), connected players and its own load into a **local text file**. **The agent (the hook) still sends nothing** over the network. Sending the files to the Ready Room is a **separate, optional script** (§7), which only reads `Logs\ReadyRoom\` and posts the finished files to the Ready Room, over HTTPS: without it, nothing changes for you.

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

If in doubt: click **Save diagnostics** and **attach the file** `diagnostic_<date>.txt` written next to the package (the window gives its path) to your report to the project. **The token never appears in it.** Without the window, the command `powershell.exe -NoProfile -ExecutionPolicy Bypass -File assistant\assistant.ps1 -Diagnostic` prints the same text.

If the assistant finds no instance, it says which folder it looked in; attach the diagnostics to your report to the project.

What the assistant does not do: the upload at Windows shutdown (§7, point 5) remains manual (`gpedit.msc`), it only says whether it is set; it modifies neither `MissionScripting.lua`, nor the group policy, nor the firewall, nor the registry, and it uses the network only to test the connection. To update: unzip the new package **in the same place** (or elsewhere, then relaunch the assistant: the task then points to the new folder) and click **Install or update** again.

---

## 1. Installing by hand

1. Locate the "Saved Games" folder of the server instance: `C:\Users\<account>\Saved Games\DCS.openbeta_server`.
2. In that folder, open `Scripts\Hooks\`. If `Scripts` or `Hooks` does not exist, create them.
3. Copy `readyroom_agent.lua` into it.
4. **Restart DCS completely** (shut the server down, start it again). Hooks are only read at startup: simply changing mission is not enough.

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

The settings are in the `RR_CONFIG` block at the top of `readyroom_agent.lua` (open it with a text editor). **After any change, restart DCS completely.**

| line | effect |
|---|---|
| `MODE = "complet"` | positions + events + players + load (default setting) |
| `MODE = "evenements"` | events, players and load only: **no position is read**, this is the lightest mode |
| `MODE = "eteint"` | the agent does nothing any more (no file, no reading) |
| `SEUIL_AIR_M = 2` | an aircraft that has not moved by more than 2 m is only sampled every `GARDE_AIR_S` seconds: leave as is |
| `SEUIL_AIR_CAP = 2` | same for its heading, in degrees: leave as is |
| `GARDE_AIR_S = 60` | seconds between two samples of a motionless aircraft: leave as is |

The other lines of `RR_CONFIG` set the sampling rates; leave them as they are unless the project says otherwise.

If a value is invalid, the agent notes it in `dcs.log` (`configuration invalide`, "invalid configuration") and stays inactive: it never disturbs DCS.

**Uninstalling**: with the assistant, the **Uninstall** button (it asks what to remove: the task, the agent and, if you tick it, the upload configuration with the token and the recordings); or by hand, as before: delete `readyroom_agent.lua` from `Scripts\Hooks\`, then restart DCS. You can also delete the `Logs\ReadyRoom\` folder. If you installed the upload (§7), remove it too (§7, last point).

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
- it reads **the `Logs\ReadyRoom\` folder only** (not its subfolders) and posts each **finished** `.rrlog` file to the Ready Room, compressed, over **HTTPS**, with a **token specific to your server** (given by the air wing);
- a file is finished when its last line starts with `F`, or when it has not been modified for 15 minutes **and nobody is writing it any more** (at Windows shutdown, it is enough that nobody is writing it); a file still in progress is left for the next pass;
- **a file in which no player connected is not sent**;
- next to each processed file, it puts **a small marker** (one line of text): `.envoye` (received), `.sansjoueur` (skipped), `.refuse` (the Ready Room refused it: it is not sent again);
- an upload that fails (network, Ready Room outage) is not marked: the file is sent again at the next pass;
- it writes only these markers (in `Logs\ReadyRoom\`), its log and its lock (next to itself). **No other network call, no code downloaded, no elevation of rights, no module to install.** The token is written only once, in its configuration, and never in the log.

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

Do not hesitate to tell the project what bothers you, through one of these three channels (the same links are at the foot of the assistant's window):

- the Discord server "L'atelier DCS OS": https://discord.gg/8SMcWkYzY ;
- email: mirabellebenou@ikmail.com ;
- the *Issues* of the public repository: https://github.com/MirabelleBenou/dcs-squadron-ready-room-agent/issues.
