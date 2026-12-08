# `.rrlog` format — version 5

*[Version française](FORMAT_RRLOG_v5.fr.md)*

*Delivered with the agent `readyroom_agent.lua` 1.1.0 (version 5 of the format was introduced by agent 1.1.0). It replaces `FORMAT_RRLOG_v4.md`. The first part is the format; the second says what changes with version 5, then with agent 0.2.0, then since version 3, then since version 2, then since version 1; the third fixes the implementation details of v0.2.0; the last says where to find, in a `.rrlog`, what the Debrief engine reads in a `debrief.log`.*

**A reader recognises the version by the 2nd field of the `H` line**: `1` for a v0.1 file, `2` for a v0.1.1 file, `3` for a v0.1.2 file, `4` for a v0.1.3, v0.2.0 or v1.0.0 file, `5` for a v1.1.0 file (the agent is given in the 3rd field).

## The `.rrlog` format, version 5

**UTF-8 text, one line per record, fields separated by a tab, type as the first field.** In names, any tab or line break is replaced by a space. `t` is the mission time in seconds
(`timer.getTime()`, three decimals). Positions are in the DCS frame, in metres: `x` points north, `z` points
east, `alt` is DCS's `y`. **The new fields of versions 2 and 4 were added at the end of the line** (version 3 adds none), never in the middle: in
`O` and `E` lines, the fields of earlier versions keep their rank.

| type | fields, in order | when |
|---|---|---|
| `H` | `rrlog`, **`5`**, agent version (`1.1.0`), mission name, theatre (`env.mission.theatre`), mission date `YYYY-MM-DD` (`env.mission.date`), start time in s (`env.mission.start_time`), real UTC start date, ISO 8601 | once, at the top |
| `C` | `x`, `z`, latitude, longitude — through `coord.LOtoLL` | 9 lines at the top: a 3 × 3 grid with a 100 km step around (0, 0) — **or none, if the agent went to sleep before receiving anything from the mission (see `Z`)** |
| `J` | `t`, real UTC date, action (`connexion` · `slot` · `deconnexion`), network id, name, ucid, side, slot (**as DCS gives it: `<pilot's slot>_2` is the second seat of a multi-seat aircraft**) — **the name is never empty** | hook: `onPlayerConnect`, `onPlayerChangeSlot`, `onPlayerDisconnect` |
| `O` | `t`, `id_`, mission id or empty, category (`avion` · `helico` · `sol` · `mer` · `statique` · `arme`), type (`getTypeName`), name, coalition, country, group, player or empty, **weapon category (`desc.category`), missile category (`desc.missileCategory`), guidance (`desc.guidance`)** | when the object is first met, before its first `P`; **or, for an aircraft or helicopter that is born, at the birth event** |
| `P` | `t`, `id_`, `x`, `z`, `alt`, heading in degrees (0 to 360, integer), speed in m/s (one decimal) | sample; **for an aircraft or helicopter, no sample while it is motionless (see the details)** |
| `E` | `t`, code, event name (`world.event`, reversed name), `id_` of the initiator, `id_` of the target, `id_` of the weapon, weapon type, place (base), `x`, `z`, `alt` of the initiator, `x`, `z`, `alt` of the target, **player of the initiator, player of the target, rounds left for the initiator**, **life of the target, initial life of the target (`S_EVENT_HIT` only)** — field empty if absent | every event of `world.addEventHandler`, **in `evenements` mode as in `complet` mode** |
| `D` | `t`, `id_` | when a tracked object no longer exists |
| **`M`** | wind direction and speed at ground level, at 2,000 m, at 8,000 m; ground temperature; QNH; clouds: base, thickness, density, preset; visibility; fog: active, visibility, thickness; dust: active, density; ground turbulence — **19 fields, raw values of `env.mission.weather`** | **once only, right after the `C` lines** (like `C`, absent if the agent went to sleep before receiving anything from the mission) |
| **`A`** | `t`, `id_`, moment (`debut` · `decollage` · `atterrissage` · `fin`), fuel (`getFuel`, three decimals), loadout (`getAmmo`: `type=number` separated by `;`, or empty) | **aircraft and helicopters only**: when announced, at each take-off, at each landing, and at their end (once); both modes |
| `S` | real UTC date, `t`, average frames/s, longest interval between two frames in ms, ms spent in the agent on the hook side over the minute, longest poll in ms, tracked objects, lines written, bytes written | every real minute, **until the end of the mission, including after `Z`** |
| **`Z`** | real UTC date, `t`, cause | **once only, when the agent goes to sleep** |
| `F` | real UTC date, `t`, reason (**`fin`** or **`partie`**), totals per line type, **cause** (`vide` or `duree` for the reason `partie`, empty for `fin`) | **once, at the end of the mission, or at the end of a part** |

**Consistency rules.**
- An `id_` has a `P` only after its `O`, and no more `P` after its `D`.
- **After `Z`, no more `C`, `M`, `O`, `P`, `E`, `D`, `A` lines.** Only `S` and `J` continue, then `F`.
- **`M` appears at most once, right after the `C` lines.** An `A` line concerns only an aircraft or helicopter `id_`; an `id_` has at most one `debut` and one `fin`.
- `H` is the first line, `F` the last; `Z` appears at most once.
- **A part is valid alone.** All the parts of a recording have the same `recording`; their `part` values are 1, 2, 3... without a gap; every part but the last ends with `F` reason `partie`, the last with reason `fin`.

---

## What changes with version 5

Two fields are added at the end of the `H` line and one at the end of the `F` line, and `partie` ("part") becomes a reason of `F`: **a long recording is cut into parts, each part being a file of its own.** No other line type changes. A version 4 reader that reads a version 5 file sees an `H` with two fields too many, an `F` with one field too many and a reason `partie` it does not know: it must be updated (`H` and `F` are the only lines that differ).

| | version 4 | version 5 |
|---|---|---|
| `H` | 9 fields, 2nd field `4`, agent `1.0.0` | **11 fields**, 2nd field **`5`**, agent **`1.1.0`**; at the end of the line: **`recording`** (the identifier of the recording, the same for all its parts: the name of the file of the **first** part, without `.rrlog`) and **`part`** (1, 2, 3...). A mission that is never cut has `part` = 1 |
| `F` | 5 fields, reason `fin` | **6 fields**; the new last field is the **cause**, empty for the reason `fin`. New reason **`partie`**: the part is closed because it is cut (the recording goes on in the next file); causes `vide` and `duree` |

**When the agent cuts.** At the turn of the real minute that writes the `S` line (it also runs while the mission is paused), never in the middle of an event: all that the mission has returned is first written into the part that closes.
- **`vide`** (setting `VIDE_MIN`, 15 real minutes by default; `0` = never): at least one player has connected during the part, **no player is connected any more**, and this has lasted `VIDE_MIN` real minutes (UTC clock, not the mission time `t`: an empty DCS server pauses the mission, `t` stands still for days). A player who comes back before then cancels the count. The server itself (network id 1) is not a player. A part with no player connection is not cut for this cause.
- **`duree`** (setting `DECOUPE_H`, 4 mission hours by default; `0` = never): the part has lasted `DECOUPE_H` hours of **mission** time: a safeguard for a very long, busy session.

**What a new part starts with** (so that it can be read alone), at the same `t` (the mission time at the cut, often paused): the `H` line (`part` + 1, same `recording`), the 9 `C` lines and the `M` line (repeated as they were at the start), then a `J` line of action **`reprise`** (never `connexion`) for each player present at that moment, then, in `complet` mode, an `O` line and a first `P` line for **every tracked object still alive** (aircraft, helicopters, vehicles, ships, weapons in flight, and the scenery objects that still exist), in the order in which they were first announced. An announced object that no longer exists at that moment gets its `O` and, right after, its `D`. **What a new part does not repeat**: the `A` lines (they stay in the part where the moment happened), the earlier `E` lines, the `Z` line (a sleep continues in the part where it was written; the next part does not know it). In `evenements` mode, a new part starts with `H`, `C`, `M` and the `J` lines (no `O`, no `P`). The new part is opened at once and its `S` lines go on every real minute.

**What the reader does with a part.** Read it **alone**: it is valid and complete (`H` first, `F` last, every `P` after its `O`, the `S` totals count the lines and bytes of this file). To follow a recording over time, **join its parts by `recording`, in the order of `part`**. The `J` `reprise` lines at the head of a part (other than the first) **restate** the players already connected: they are not connections, and a reader that counts connections or flights simply does not count them. `reprise` appears only in a part numbered 2 or more, before the first line that is not a head line (`H`, `C`, `M`, `J` `reprise`); it has the same fields as the other `J` lines. The upload counts a `connexion` **or** a `reprise` to decide that a file had players (a part cut by `duree` in the middle of a session has only `reprise` lines, and is sent). The last part of a recording ends with `F` reason `fin`, the others with reason `partie`. If DCS stops without closing the mission, the last part has no `F`, as before. **A part completes the recording, it does not replace it.** The parts of one `recording` are put end to end: part n continues part n − 1.
- At the head of a part n ≥ 2, the `C` and `M` lines, the `O` lines, the `P` lines at the `t` of the cut and the `J` `reprise` lines **restate the state** (who is there, where, who is playing): they are neither births, nor connections, nor new movements. No `E` line is restated: an event is written once, in the part where it happens.
- `F` of reason `partie` is **not** the end of the mission: nothing is deduced from it (neither a return nor a disconnection).
- A flight can cross a cut (cause `duree`): it is one single flight. After a cut of cause `vide`, no player was there.

**The upload** sends each part as soon as it is closed (it ends with an `F` line, whatever the reason), without waiting for the end of the mission.

---

## What changes with agent 0.2.0

**The format does not change**: the version stays **4**, no line type and no field is added or moved; only the agent version, in the 3rd field of `H`, becomes `0.2.0`. A version 4 reader reads a v0.2.0 file without changing anything. What changes is what the agent writes in two cases:

| | agent 0.1.3 | agent 0.2.0 |
|---|---|---|
| `E` `S_EVENT_HIT`, field 20 (initial life of the target) | `getLife0()`; **empty** when it does not answer, which is the case for ground vehicles and scenery on the server | `getLife0()` if it returns a number; **otherwise `getDesc().life`** if it returns a number; otherwise empty. Field 19 (`getLife()`) does not change |
| `J` of a dynamic slot take | DCS calls `onPlayerChangeSlot` twice: the line was written twice, at the same `t` | **the second one is not written** (rule below) |

The upload script (`envoi/readyroom_envoi.ps1`) reads a `.rrlog` only to post it as it is (it looks in it only for a `J` line of type `connexion` and, to know whether the file is finished, for a last `F` line); it never writes into a `.rrlog`.

---

## What changes since version 3

Two line types are added, two fields are added at the end of the `E` line; no existing field moves: a version 3 reader that ignores the `M` and `A` lines and fields 19 and 20 of `E` reads a version 4 file.

| | version 3 | version 4 |
|---|---|---|
| `H` | 2nd field `3`, agent `0.1.2` | 2nd field **`4`**, agent **`0.1.3`** |
| `E` | 18 fields | **20 fields**: life of the target and initial life of the target at the end of the line, on `S_EVENT_HIT` only |
| `M` | does not exist | **new line**: the mission's weather, once, right after the `C` lines |
| `A` | does not exist | **new line**: fuel and loadout of an aircraft or helicopter, when it is announced, at each take-off, at each landing and at its end |
| `F` | totals `H=…,C=…,J=…,O=…,P=…,E=…,D=…,S=…,Z=…` | the same, **followed by `M=…,A=…`**: `H=…,C=…,J=…,O=…,P=…,E=…,D=…,S=…,Z=…,M=…,A=…` |
| after `Z` | no more `C`, `O`, `P`, `E`, `D` | no more `C`, `M`, `O`, `P`, `E`, `D`, `A` |
| `J`, `O`, `E` of a multi-seat aircraft | (not stated) | **made precise**: the slot of a `J` is the one DCS gives (`<pilot's slot>_2` for the second seat); the “player” field of `O` and `E` names the pilot; the full crew is read in the `J` lines |

---

## What changes since version 2

No field is added, none moves: a version 2 reader reads a version 3 file. What changes is what the file contains.

| | version 2 | version 3 |
|---|---|---|
| `H` | 2nd field `2`, agent `0.1.1` | 2nd field **`3`**, agent **`0.1.2`** |
| `P` of an aircraft or helicopter | one sample every 2 s, moving or not | **a motionless aircraft has only one sample per minute**; when it moves off, its last sample at rest is written before the first one in motion (settings `SEUIL_AIR_M`, `SEUIL_AIR_CAP`, `GARDE_AIR_S`) |
| `J` | a slot change whose record is empty wrote an empty line, and the `deconnexion` had nothing left to take over | the slot change of a player who is leaving (empty record) **writes nothing**; the `deconnexion` carries name, ucid, side and slot; a switch to spectator is written with an empty slot |
| `E` | `t` = DCS's `event.time`, absolute for map marks | **`t` = mission time** for all events |

---

## What changes since version 1

| | version 1 | version 2 |
|---|---|---|
| `H` | 2nd field `1`, agent `0.1` | 2nd field **`2`**, agent **`0.1.1`** |
| `O` | 11 fields | **14 fields**: category, missile category, weapon guidance at the end |
| `E` | 15 fields | **18 fields**: player of the initiator, player of the target, rounds left at the end |
| `Z` | does not exist | **new line**, when going to sleep |
| `F` | reason `fin` or `sommeil:<cause>`; also written when going to sleep | reason **`fin`** only; **once, at the end of the mission**; the count per type includes `Z` |
| after a sleep | no more lines, `F` is the last | **`S` and `J` continue** until `F`; the cause is in `Z` |
| `C` | always 9 lines | 9 lines, **or none** if `Z` is there and the agent received nothing from the mission |
| birth of an aircraft | tracked at the next rebuild of the lists (30 s at most) | **tracked at the birth event** |
| global names in the mission | `RR`, `RR_CFG` | `RRAGENT`, `RRAGENT_CFG` (of interest only to the administrator who reads a `dcs.log` or debugs) |

---

## Implementation details (agent v0.2.0)

These points complete the part “The `.rrlog` format, version 4” without contradicting it. They describe what the agent actually writes; those from earlier versions that have not changed are repeated as they are, so that this document is self-sufficient.

**Numeric values**
- `coalition` (field of `O`) and `side` (field of `J`): the DCS numeric identifier — `0` neutral, `1` red, `2` blue. `country`: the DCS numeric identifier of the country.
- `x`, `z`, `alt` (`P`, `E`, `C`): metres, rounded to the integer. Latitude and longitude (`C`): six decimals.
- `heading`: integer from 0 to 359 (never 360); empty if `getPosition()` fails. `speed`: m/s, one decimal; empty if `getVelocity()` fails.
- `t`: three decimals. `S`: frames/s and durations in milliseconds with one decimal, except the maximum interval (integer).

**`O`, `P`, `D` lines**
- An object is announced (`O`) only at its first successful reading, right before its first `P`. An object that no longer exists at its first visit writes nothing (neither `O` nor `D`).
- The `player` field of `O` is filled only for aircraft, helicopters and ground vehicles, and only if a player occupies the unit at that moment; a later slot take is visible in the `J` lines and in the “player” field of the `E` lines.
- **Birth.** On `S_EVENT_BIRTH` of an aircraft or helicopter (unit category `desc.category` = 0 or 1), the collector immediately adds it to its aircraft list and samples it at the event itself: its `O` and its first `P` carry the `t` of the event, and the next `P` comes at the normal rate. The next rebuild of the lists does not duplicate it (a single `O`, no double `P` at the same `t`). Ground units, ships and statics are not tracked at birth.
- **Weapons.** Fields 12 to 14 of `O` are filled only for the `arme` category; they are the DCS numbers `desc.category` (`1` missile, `2` rocket, `3` bomb), `desc.missileCategory` and `desc.guidance`, **empty if DCS does not give them** (a bomb has no missile category). For any other object, the three fields are empty. The mapping to the Debrief engine's weapon family (submunitions, single weapons…) is not done by the agent: it will be done at ingestion.
- **Static** objects are read only once (one `O`, one `P`): their later destruction writes no `D`. It remains visible in the `E` lines.
- **Weapons** (missiles, rockets, bombs) have their `O` and a first `P` at the firing event, then one `P` per mission second as long as they exist; their `D` is written at the first sample that notes their disappearance. Shells have no `O`, no `P`, no `D` (their firing is an `E` line).
- **Aircraft and helicopters**: at each sample (every `CADENCE_AIR` s), the aircraft is compared with **its last written `P`**. It is **motionless** when it has moved by at most `SEUIL_AIR_M` m horizontally (2 by default), its altitude has changed by at most `SEUIL_AIR_M` m, and its heading has turned by at most `SEUIL_AIR_CAP` degrees (2 by default). A motionless sample writes no `P`, unless the last written `P` is `GARDE_AIR_S` mission seconds old or more (60 by default): this guard sample is written and becomes the last written `P`. When an aircraft moves off (a non-motionless sample follows one or more unwritten motionless samples), the **last unwritten motionless sample** is written first, with its `t` and position, then the current sample: an interpolation between two `P` never makes an aircraft that was waiting slide. An unreadable heading counts as unchanged; an unreadable position follows the rule of the other objects. The first `P` of an aircraft, the one of its birth and the `evenements` mode (no `P`) do not change. At the parking spot, an aircraft therefore has a `P` only every 60 s.
- Ground and sea: after the first `P`, a sample is written only if the object has moved by more than `SEUIL_M` metres or turned by more than `SEUIL_CAP` degrees since the last written `P`. A motionless vehicle therefore has only a single `P`.
- A fallback identifier of the form `u<N>` (where `N` is `Unit.getID`) is used only if the `id_` field of an object is unreadable. The agent does not claim that `id_` equals the `object_id` of `debrief.log`: that is a hypothesis to check.

**`E` lines**
- One line per event received, whatever it is. **Its `t` is the mission time**: `event.time` when it differs by at most 1 s from `timer.getTime()`, `timer.getTime()` otherwise (DCS dates map marks, `S_EVENT_MARK_ADDED`, `MARK_CHANGE` and `MARK_REMOVED`, in absolute time). The name is that of the `world.event` constant (for example `S_EVENT_SHOT`). Absent fields are empty.
- In `evenements` mode, the six position fields are empty: no position is read. **The three new fields are read in both modes.**
- **Life of the target, initial life of the target** (fields 19 and 20): `target:getLife()` and `target:getLife0()`, under `pcall`, in Lua's `%g` format (`12`, `30`), **on `S_EVENT_HIT` only** and when the target is there and answers; empty on any other event, and empty when the reading fails (each of the two fields separately). Both modes. **Since agent 0.2.0**, the initial life (field 20) is `target:getLife0()` if it returns a number, **otherwise `target:getDesc().life`** if it returns a number (`getLife0()` does not answer for ground vehicles or for scenery), otherwise empty; both readings are under `pcall`, on `S_EVENT_HIT` only; field 19 (`getLife()`) does not change. *It is not yet known whether DCS gives the life from before or after the hit, nor whether `getDesc().life` exists for scenery: to be checked on the server.*
- For a death event, the initiator may be the dead object itself, and its position may be empty (object already destroyed).
- **Player of the initiator, player of the target** (fields 16 and 17): `getPlayerName()` under `pcall`, on the initiator and on the target when they are units; empty otherwise, or if nobody occupies the unit, or if the object no longer exists. Each `E` of the same unit carries the name of the player occupying it at that moment: the `S_EVENT_BIRTH` and `S_EVENT_PLAYER_ENTER_UNIT` `E` lines mark each life of a player, and the `J` lines give their ucid and slot.
- **Rounds left** (field 18): **only on `S_EVENT_SHOOTING_START` and `S_EVENT_SHOOTING_END`**, empty on any other event. It is the sum of the `count` of the entries of `initiator:getAmmo()` whose `desc.category` is `0` (shells); empty if the call fails or if the unit has no shells. **The number of rounds fired in a burst is deduced from the difference between the `START` and the `END` of that burst** (it is for ingestion to do so). The weapon type of the burst is the “weapon type” field (DCS's `weapon_name`).

**`M` line — the weather**
- **A single line**, written by the collector at its start, **right after the `C` lines**, in `complet` and `evenements` modes. Like `C`, it does not exist if the agent went to sleep before receiving anything from the mission. If `env.mission.weather` is missing entirely, the line is written anyway, with its 19 fields empty.
- **Raw values, as DCS gives them**: no conversion (the wind direction is DCS's, the units too; ingestion will convert). The 19 fields, in order:

| rank | field | source in `env.mission.weather` |
|---|---|---|
| 1, 2 | ground wind: direction, speed | `wind.atGround.dir`, `wind.atGround.speed` |
| 3, 4 | wind at 2,000 m: direction, speed | `wind.at2000.dir`, `wind.at2000.speed` |
| 5, 6 | wind at 8,000 m: direction, speed | `wind.at8000.dir`, `wind.at8000.speed` |
| 7 | ground temperature | `season.temperature` |
| 8 | QNH | `qnh` |
| 9, 10, 11 | clouds: base, thickness, density | `clouds.base`, `clouds.thickness`, `clouds.density` |
| 12 | clouds: preset (text) | `clouds.preset` |
| 13 | visibility | `visibility.distance` |
| 14, 15, 16 | fog: active, visibility, thickness | `enable_fog`, `fog.visibility`, `fog.thickness` |
| 17, 18 | dust: active, density | `enable_dust`, `dust_density` |
| 19 | ground turbulence | `groundTurbulence` |

- **Writing**: a number in Lua's `%g` format (`3`, `10.5`, `80000`); a boolean `1` or `0`; a text cleaned like names (tab and line breaks become spaces); **empty** if the value is missing or has the wrong type.

**`A` line — the fuel and loadout of an aircraft**
- **Fields**: `A`, `t`, `id_`, moment, fuel, loadout. **Fuel**: `getFuel()`, three decimals (`0.797`). **Loadout**: the entries of `getAmmo()`, in their order, each `<desc.typeName>=<count>`, separated by `;` (`AIM-9P=2;M61=500`); in a type name, any `;`, `=`, tab or line break becomes `_`; **empty** if `getAmmo()` does not return a table (an aircraft without ammunition); an entry without a name or without an integer count is skipped.
- **An aircraft**: `getDesc().category` is `0` (aeroplane) or `1` (helicopter); failing that (an object that no longer answers), an object already announced as `avion` or `helico`. **The `A` line is written only if `getFuel()` returns a number**: a destroyed aircraft that no longer answers writes none.
- **The moments**:

| moment | when |
|---|---|
| `debut` | **`complet` mode**: right after the aircraft's `O` line, at the same `t` (whether the `O` comes from its birth or from the rebuild of the lists); **`evenements` mode** (there is no `O`): at its `S_EVENT_BIRTH` |
| `decollage` | `S_EVENT_TAKEOFF` of which it is the initiator (not `S_EVENT_RUNWAY_TAKEOFF`, which doubles it) |
| `atterrissage` | `S_EVENT_LAND` of which it is the initiator |
| `fin` | the **first** of `S_EVENT_PLAYER_LEAVE_UNIT`, `S_EVENT_EJECTION`, `S_EVENT_PILOT_DEAD`, `S_EVENT_CRASH`, `S_EVENT_DEAD`, `S_EVENT_UNIT_LOST` of which it is the initiator; **a single `fin` per `id_`** (the first event consumes it, even if the fuel reading failed) |

- The `A` line of an event is written **right after the `E` line of that event**, at the same `t`. Both modes, like the players and rounds of the `E` lines. **After `Z`, no `A`.** The readings are done under `pcall`.
- An aircraft may have several `decollage` and `atterrissage`: one line at each event.
- `S_EVENT_PLAYER_LEAVE_UNIT` closes the aircraft's life **from the agent's point of view** even if the aircraft goes on existing: this `fin` is the only one of the `id_`.

**Multi-seat aircraft and crew**
- DCS gives the second seat of an aircraft a slot of the form **`<pilot's slot>_2`** (`_3`… for the following ones): **the hook writes the slot of a `J` line as DCS gives it**, without truncating or converting it (the test bench exercises it with `Hind-1-1_2`).
- `getPlayerName()` of a unit, hence the “player” field of `O` and `E`, names **the pilot** (first seat). **The full crew of a unit is read in the `J` lines**: the player whose slot is `<pilot's slot>_2` is in the second seat.

**`J` lines**
- Written by the hook as soon as the event occurs, without going through the mission's buffer: a `J` line may therefore precede by up to `RELEVE_S` seconds mission lines whose `t` is lower. It is written only after the `H` line.
- **A readable record** (`net.get_player_info` returns at least one of the four fields) **is authoritative for its four fields**, at connection as at slot change: an empty slot is written empty (a player switching to spectator), and the record kept is the record returned.
- **A slot change for which `net.get_player_info` returns nothing writes no `J` line**: DCS calls it just before the disconnection, when the player's record has already disappeared. A real slot change (readable record) is written.
- `deconnexion` takes, field by field, what the server still returns, and otherwise what has been kept: name, ucid, side and slot. **No `J` line has an empty name.**
- **A `J` identical to the last `J` written for the same network id is not written** (agent 0.2.0): same action, same `t` (as written, to the thousandth), same name, ucid, side and slot. DCS calls `onPlayerChangeSlot` twice for a dynamic slot take; the second line would be identical to the first. A `J` that differs by a single field is written; nothing else changes in the `J` lines.
- **Also written after `Z`**: sleep stops only the polling of the mission.

**`S` lines**
- Written every real minute since the mission started (due at 60, 120, 180… s), without drift, **until the end of the mission, asleep or not**: the server load is measured without the bridge.
- `lines written` and `bytes written` are **totals since the file was opened** (they count the lines written before this one, not this one). `ms spent in the agent` and `longest poll` cover the elapsed minute. **`longest poll` is the duration of the longest polling call** (a call returns at most 1,000 lines): it is what will tell the weight of a big string through `a_do_script`.
- `tracked objects`: objects announced by `O` and not yet dead, at the time of the last poll (frozen after `Z`).

**`Z` line — going to sleep**
- `Z` is written **only once**, when the agent gives up polling the mission for the rest of that mission. Its fields: real UTC date, `t`, cause (120 characters at most). The causes:

| cause | what it says |
|---|---|
| `collecteur:pont muet` | five polls in a row returned an empty answer: on this version of DCS, `a_do_script` returns nothing any more (bridge silent) |
| `collecteur:pont:<message>` | five failures in a row of the bridge, other than silent (error of `net.dostring_in`, answer without marker…) |
| `collecteur:tour:<message>` | the collector's timer, inside the mission, failed five times in a row |
| `collecteur:garde-fou:<…>` | the hook had not spoken to the mission for 600 mission seconds: the collector stopped by itself (the hook learns of it only if it comes back) |
| `hook:<nom>:<message>` | the hook itself failed five times in a row (disk write, for example) |

- When going to sleep, the hook **sends a stop order** to the collector (the outward leg works even when the return is silent): the collector removes its event handler, no longer reschedules its timer and frees its buffer. If the order does not arrive, the collector stops by itself after 600 mission seconds without a poll.
- Before `Z`, the lines the mission had already returned are written; **after `Z`, no more `C`, `M`, `O`, `P`, `E`, `D`, `A` lines**.
- If the hook itself is down to the point of no longer being able to write, `Z` may be missing, and `S` and `J` stop: the agent says so in `dcs.log` (`[READYROOM]`).

**`F` lines**
- Written **once per part**: reason `fin` at the end of the mission, reason `partie` (and a cause) when the agent cuts the recording (see “What changes with version 5”), whether the agent slept or not. The “totals per line type” field has the form `H=1,C=9,J=13,O=307,P=24127,E=112,D=56,S=60,Z=0,M=1,A=21`: the lines written before the `F` line, `Z` included (`Z=0` or `Z=1`), then `M` and `A`, **at the end**.
- If DCS stops without closing the mission (crash), the file has no `F`; it remains readable up to the last poll (at most `RELEVE_S` seconds lost).

**File**
- `\n` (LF) line endings, never `\r\n`. Name: `rr_<YYYYMMDD-HHMMSS UTC>_<cleaned mission name>.rrlog`; if the name already exists, `_2`, `_3`… is added before the extension. The mission name is cleaned by keeping only letters, digits, `-` and `_` (the rest becomes `_`), limited to 60 characters.

---

## Where to find, in a `.rrlog`, what the Debrief engine reads in a `debrief.log`

The `.rrlog` replaces the pilots' `debrief.log` and the ACMI when the air wing flies on the server; those remain the fallback. The table says where to look, for **all** participants.

| what the engine reads in the `debrief.log` | for | in the v4 `.rrlog` |
|---|---|---|
| `shot` (weapon, shooter, `weapon_type`) | shots, accuracy | `E` `S_EVENT_SHOT`: `id_` of the shooter, `id_` of the weapon, weapon type |
| `hit`, and its `linked_event_id` to the shot | hits | `E` `S_EVENT_HIT`: the `id_` of the weapon equals that of the shot |
| `kill` | kills | `E` `S_EVENT_KILL` |
| `takeoff`, `land`, `engine startup/shutdown`, `crash`, `eject`, `pilot dead` | phases of a flight | the corresponding `E` lines, place (base) included |
| coalition and type of the initiator and of the target | sides, types | `O` (by the `id_`) |
| fuel, loadout (ammunition, missiles, rockets) of an aircraft at the start, at take-off, at landing, at the end | state of the aircraft, consumption | `A` (by the `id_`): `getFuel`, `getAmmo` |
| remaining life of the target of a hit | damage | `E` `S_EVENT_HIT`: fields 19 (life) and 20 (initial life) |
| crew of a multi-seat aircraft | who is in the second seat | `J`: the slot `<pilot's slot>_2`; `O` and `E` name the pilot only |
| weather | conditions of the mission | `M` (raw values of `env.mission.weather`) |
| `graveyard` (position of each destruction) | map, graveyard | positions of the `E` lines of death, loss, crash; failing that, the object's last `P` |
| `start shooting` / `end shooting` and `ammo_consumption` (rounds fired per burst) | bursts, gun accuracy | `E` `S_EVENT_SHOOTING_START` and `S_EVENT_SHOOTING_END`: “rounds left” field; the burst fired `left(START) − left(END)` rounds |
| `under control` (each life of a player) and the `PLAYER` marker | who flies what | the “player of the initiator / of the target” fields of each `E`; `E` `S_EVENT_BIRTH` and `S_EVENT_PLAYER_ENTER_UNIT` for each life; `J` for the ucid and the slot |
| `weapon_type` (weapon family) | weapon families | fields 12 to 14 of a weapon's `O` (`desc.category`, `desc.missileCategory`, `desc.guidance`); the family is deduced at ingestion |
