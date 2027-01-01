
-- ============================================================================
-- Noyau (environnement GUI du serveur) : ecrit sur disque, mesure, note les joueurs.
-- ============================================================================
local RR_VERSION = "1.14.0"
local RR_FORMAT = "6"                -- version du format .rrlog
local RELEVE_MAX_LIGNES = 1000       -- lignes rendues par appel de relève au plus
local RELEVE_MAX_APPELS = 4          -- appels par relève, tant que le tampon de la mission n'est pas vide
local FIN_MAX_APPELS = 60            -- appels de la relève finale (fin de mission)
local SEP = (package and package.config and package.config:sub(1, 1)) or "\\"
local TYPES = { "H", "C", "J", "O", "P", "E", "D", "S", "Z", "M", "A" }

local S = nil   -- etat de la mission en cours ; nil = agent inactif

local concat, fmt = table.concat, string.format

local function utc() return os.date("!%Y-%m-%dT%H:%M:%SZ") end
local function row(t) return concat(t, "\t") end
local function clean(s)
  if s == nil then return "" end
  s = tostring(s)
  s = s:gsub("[\t\r\n]", " ")
  return s
end

local function known(v) return v ~= nil and v ~= "" end

local function lv(name) return log and log[name] end
local function logw(msg, level)
  if msg:sub(1, 10) ~= "[READYROOM" then msg = "[READYROOM] " .. msg end
  pcall(function() log.write("READYROOM", level or lv("WARNING"), msg) end)
end

local function split(s, sep)
  local t, i = {}, 1
  while true do
    local j = s:find(sep, i, true)
    if not j then t[#t + 1] = s:sub(i); break end
    t[#t + 1] = s:sub(i, j - 1)
    i = j + 1
  end
  return t
end

local function mission_t()
  local ok, v = pcall(function() return DCS.getModelTime() end)
  if ok and type(v) == "number" then return v end
  return S and S.last_t or 0
end

-- ---------------------------------------------------------------- configuration
local function config_ok()
  local c = RR_CONFIG
  if c.MODE ~= "complet" and c.MODE ~= "evenements" and c.MODE ~= "eteint" then
    return false, "MODE inconnu : " .. tostring(c.MODE)
  end
  for _, k in ipairs({ "CADENCE_AIR", "CADENCE_ARME", "CADENCE_SOL", "CADENCE_MER", "RELEVE_S", "ARMES_MAX", "TAMPON_MAX", "GARDE_AIR_S", "DECOR_MAX" }) do
    if type(c[k]) ~= "number" or c[k] <= 0 then return false, k .. " doit etre un nombre > 0" end
  end
  for _, k in ipairs({ "SEUIL_M", "SEUIL_CAP", "SEUIL_AIR_M", "SEUIL_AIR_CAP" }) do
    if type(c[k]) ~= "number" or c[k] < 0 then return false, k .. " doit etre un nombre >= 0" end
  end
  local d = c.DECOUPE_H
  if type(d) ~= "number" or d ~= d or (d ~= 0 and d < 0.5) then
    return false, "DECOUPE_H doit valoir 0 (jamais) ou un nombre >= 0.5 (heures de mission)"
  end
  local v = c.VIDE_MIN
  if type(v) ~= "number" or v ~= v or (v ~= 0 and v < 1) then
    return false, "VIDE_MIN doit valoir 0 (jamais) ou un nombre >= 1 (minutes reelles)"
  end
  return true
end

local function cfg_chunk()
  local parts = {}
  for k, v in pairs(RR_CONFIG) do
    if type(v) == "number" then
      parts[#parts + 1] = k .. "=" .. fmt("%.17g", v)
    elseif type(v) == "string" then
      parts[#parts + 1] = k .. "=" .. fmt("%q", v)
    end
  end
  return "RRAGENT_CFG={" .. concat(parts, ",") .. "}\n"
end

-- ---------------------------------------------------------------- ecriture
local function out(lines)
  if #lines == 0 then return end
  local data = concat(lines, "\n") .. "\n"
  S.f:write(data)
  S.f:flush()
  S.bytes = S.bytes + #data
  S.lines = S.lines + #lines
  for _, l in ipairs(lines) do
    local ty = l:sub(1, 1)
    S.count[ty] = (S.count[ty] or 0) + 1
  end
end

local function head_row()
  local m = S.meta
  return row({ "H", "rrlog", RR_FORMAT, RR_VERSION, m.name, m.theatre, m.date, m.start, S.start_utc, S.rec, tostring(S.part) })
end

local function write_head(meta)
  if S.head_done then return end
  S.head_done = true
  meta = meta or {}
  local name = S.name
  if name == "" then name = clean(meta.sortie) end
  S.meta = { name = name, theatre = clean(meta.theatre), date = clean(meta.date), start = clean(meta.start) }
  out({ head_row() })
end

local function flush_pending()
  if S.pend and #S.pend > 0 then
    local p = S.pend
    S.pend = {}
    out(p)
  end
end

local function write_F(reason, cause)
  local parts = {}
  for _, ty in ipairs(TYPES) do parts[#parts + 1] = ty .. "=" .. (S.count[ty] or 0) end
  out({ row({ "F", utc(), fmt("%.3f", mission_t()), reason, concat(parts, ","), cause or "" }) })
end

-- ---------------------------------------------------------------- pont vers la mission
-- net.dostring_in("mission", ...) n'atteint pas directement l'environnement de script de la mission : il passe par
-- a_do_script, qui execute le code dans l'autre environnement et rend ses valeurs. Selon la version de DCS, ces valeurs
-- sont rendues telles quelles (2.9.13), ne le sont pas du tout (2.9.15), ou decalees d'un cran : nil en tete, derniere
-- valeur perdue (2.9.18 et apres, dont 2.9.30). Tout code injecte rend donc une chaine utile PUIS un 0 de bourrage, et la
-- passerelle ci-dessous garde la premiere chaine parmi les deux premieres valeurs rendues. Seules des chaines et ce 0
-- traversent a_do_script, jamais une table. La passerelle est une seule expression : elle ne depend pas de la facon dont
-- dostring_in compile son texte.
local GW_AVANT = "return (function(a, b)\n  if type(a) == \"string\" then return a end\n  if type(b) == \"string\" then return b end\n  return \"\"\nend)(a_do_script([====["
local GW_APRES = "]====]))"

-- rend la reponse (chaine non vide) ou (nil, cause)
local function bridge(code)
  local ok, res, ok2 = pcall(net.dostring_in, "mission", GW_AVANT .. code .. GW_APRES)
  if not ok then return nil, "pont:" .. clean(res) end
  if ok2 == false then return nil, "pont:dostring_in a echoue : " .. clean(res) end
  if type(res) ~= "string" then return nil, "pont:reponse de type " .. type(res) end
  if res == "" then return nil, "pont muet" end
  return res
end

local RELEVE_CHUNK = "if not RRAGENT then return \"#N\", 0 end\nreturn RRAGENT.releve(" .. RELEVE_MAX_LIGNES .. "), 0"

-- une relève (un appel) : rend (nombre de lignes ecrites, cause de sommeil du collecteur, lignes restant dans son tampon)
-- ou (nil, cause d'echec). Toute reponse se reconnait a son marqueur "#R" ; une reponse vide ou sans marqueur est un echec.
local function releve_once()
  local c0 = os.clock()
  local res, err = bridge(RELEVE_CHUNK)
  if not res then return nil, err end
  local marque = res:sub(1, 2)
  if marque == "#N" then return nil, "pont:collecteur absent" end
  if marque ~= "#R" then return nil, "pont:reponse inattendue : " .. clean(res:sub(1, 60)) end
  local lines, cause, reste = {}, nil, 0
  for l in res:gmatch("[^\n]+") do
    local tag = l:sub(1, 2)
    if tag == "#R" then
      local h = split(l, "\t")
      S.last_t = tonumber(h[2]) or S.last_t
      S.tracked = tonumber(h[3]) or S.tracked
      cause = h[5]
      reste = tonumber(h[6]) or 0
    elseif tag == "#W" then
      logw(l:sub(4))
    else
      lines[#lines + 1] = l
      if S.capture then
        local ty = l:sub(1, 2)
        if ty == "C\t" or ty == "M\t" then S.cm_lines[#S.cm_lines + 1] = l end
      end
    end
  end
  out(lines)
  local ms = (os.clock() - c0) * 1000
  if ms > S.longest then S.longest = ms end
  return #lines, cause, reste
end

-- une relève complete : jusqu'a RELEVE_MAX_APPELS appels, tant que le tampon de la mission n'est pas vide
local function releve_paquets()
  local total, cause = 0, nil
  for _ = 1, RELEVE_MAX_APPELS do
    local n, c, reste = releve_once()
    if not n then return nil, c end
    total = total + n
    if c and c ~= "" then cause = c end
    if (reste or 0) <= 0 then break end
  end
  return total, cause
end

-- ordre d'arret au collecteur : l'aller marche meme quand le retour est muet
local function stop_collector(cause)
  local c = tostring(cause):gsub("[^%w _:%.%-]", "_")
  bridge("if RRAGENT then RRAGENT.stop(\"" .. c .. "\") end\nreturn \"#X\", 0")
end

local function go_sleep(cause)
  if not S or S.asleep then return end
  cause = clean(cause):sub(1, 120)
  S.asleep = cause
  pcall(function()
    write_head(nil)
    flush_pending()
    out({ row({ "Z", utc(), fmt("%.3f", mission_t()), cause }) })
  end)
  pcall(stop_collector, cause)
  logw("sommeil pour le reste de la mission : " .. cause .. " (la charge du serveur reste mesuree)", lv("ERROR"))
end

local function inject()
  local res, err = bridge(cfg_chunk() .. RR_COLLECTOR)
  if not res then return false, err end
  if res:sub(1, 2) ~= "#M" then return false, "pont:reponse inattendue : " .. clean(res:sub(1, 60)) end
  S.injected = true
  local f = split(res, "\t")
  write_head({ sortie = f[2], theatre = f[3], date = f[4], start = f[5] })
  S.capture = true
  releve_once()       -- recupere tout de suite les lignes C, juste apres H
  S.capture = false
  flush_pending()
  return true
end

local function do_releve()
  local n, err
  if not S.injected then
    local ok, e = inject()
    n, err = ok and 0 or nil, e
  else
    n, err = releve_paquets()
  end
  if n then
    S.cfail = 0
    if err and err ~= "" then go_sleep(err) end
  else
    S.cfail = S.cfail + 1
    logw("relève en echec (" .. S.cfail .. "/5) : " .. tostring(err))
    if S.cfail >= 5 then go_sleep("collecteur:" .. tostring(err)) end
  end
end

-- ---------------------------------------------------------------- mesures
local function write_S(rt)
  local dt = rt - S.s_rt0
  local fps = dt > 0 and S.frames / dt or 0
  out({ row({ "S", utc(), fmt("%.3f", mission_t()), fmt("%.1f", fps), fmt("%.0f", S.maxdt * 1000),
    fmt("%.1f", S.cpu * 1000), fmt("%.1f", S.longest), tostring(S.tracked), tostring(S.lines), tostring(S.bytes) }) })
  S.frames, S.maxdt, S.cpu, S.longest = 0, 0, 0, 0
  S.s_rt0 = rt
  S.s_due = S.s_due + 60                       -- echeance ancree sur le depart : pas de derive
  if S.s_due <= rt then S.s_due = rt + 60 end  -- apres un long arret, on ne rattrape pas
end

local function base_name_of(path)
  return path:match("([^/\\]+)%.rrlog$") or path
end

local function open_file(name)
  local slug = name:gsub("[^%w%-_]", "_"):gsub("_+", "_"):sub(1, 60)
  if slug == "" then slug = "mission" end
  local root = lfs.writedir()
  local dir = root .. "Logs" .. SEP .. "ReadyRoom"
  pcall(lfs.mkdir, root .. "Logs")
  pcall(lfs.mkdir, dir)
  local base = dir .. SEP .. "rr_" .. os.date("!%Y%m%d-%H%M%S") .. "_" .. slug
  local path, n = base .. ".rrlog", 1
  while true do
    local t = io.open(path, "rb")
    if not t then break end
    t:close()
    n = n + 1
    path = base .. "_" .. n .. ".rrlog"
  end
  local f, err = io.open(path, "wb")
  if not f then error("ouverture impossible de " .. path .. " : " .. tostring(err)) end
  return f, path
end

local function server_id()
  local ok, v = pcall(function() return net.get_server_id() end)
  if ok and type(v) == "number" then return v end
  return 1
end

-- ---------------------------------------------------------------- la coupe en parties
local REPRISE_CHUNK = "if not RRAGENT then return \"#N\", 0 end\nreturn RRAGENT.reprise(), 0"
local CUT_RETRY_S = 300

-- ce qui justifie la coupe, a l'instant reel rt (secondes) : "vide", "duree" ou nil
local function cut_cause(rt)
  if not S.injected or S.asleep or not S.head_done then return nil end
  if S.cut_retry and rt < S.cut_retry then return nil end
  local v = RR_CONFIG.VIDE_MIN
  if v > 0 and S.had_conn and S.empty_since and rt - S.empty_since >= v * 60 then return "vide" end
  local d = RR_CONFIG.DECOUPE_H
  if d > 0 and mission_t() - S.part_t0 >= d * 3600 then return "duree" end
  return nil
end

local function drain(maxcalls)
  for _ = 1, maxcalls do
    local n, c, reste = releve_once()
    if not n then return false, c end
    if c and c ~= "" then return false, "collecteur arrete : " .. tostring(c) end
    if (reste or 0) <= 0 then break end
  end
  return true
end

-- Ferme la partie courante (F, raison "partie") et en ouvre une neuve, au tour de la minute reelle, jamais au milieu d'un
-- evenement : tout le tampon est d'abord ecrit dans l'ancienne partie. Si une etape echoue avant la fermeture, rien n'a change.
local function cut_part(cause, rt)
  local function fail(why)
    S.cut_retry = rt + CUT_RETRY_S
    logw("coupe de l'enregistrement impossible, reessai dans " .. CUT_RETRY_S .. " s : " .. tostring(why))
    return false
  end
  local ok, why = drain(FIN_MAX_APPELS)
  if not ok then return fail(why) end
  local okf, f, path = pcall(open_file, S.name)
  if not okf then return fail(f) end
  local res, err = bridge(REPRISE_CHUNK)
  if not res or res:sub(1, 2) ~= "#P" then
    pcall(function() f:close() end)
    pcall(os.remove, path)
    return fail(err or ("reponse inattendue : " .. clean(tostring(res):sub(1, 60))))
  end
  local okF, errF = pcall(write_F, "partie", cause)
  if not okF then
    pcall(function() f:close() end)
    pcall(os.remove, path)
    return fail(errF)
  end
  pcall(function() S.f:close() end)
  S.f, S.path = f, path
  S.part = S.part + 1
  S.lines, S.bytes, S.count = 0, 0, {}
  S.start_utc = utc()
  S.part_t0 = mission_t()
  S.cut_retry = nil
  S.empty_since = nil
  S.had_conn = next(S.conn) ~= nil
  local L = { head_row() }
  for _, l in ipairs(S.cm_lines) do L[#L + 1] = l end
  -- les joueurs presents : une J "reprise" chacun (ce n'est pas une connexion : la partie complete l'enregistrement, elle ne le remplace pas ;
  -- l'envoi compte connexion OU reprise pour dire qu'un fichier a eu des joueurs)
  local ids = {}
  for id in pairs(S.players) do ids[#ids + 1] = id end
  table.sort(ids)
  S.last_j = {}
  for _, id in ipairs(ids) do
    local m = S.players[id]
    if known(m.name) and id ~= server_id() then
      local cols = { "reprise", fmt("%.3f", mission_t()), clean(m.name), clean(m.ucid), clean(m.side), clean(m.slot) }
      S.last_j[id] = cols
      L[#L + 1] = row({ "J", cols[2], utc(), cols[1], tostring(id), cols[3], cols[4], cols[5], cols[6] })
    end
  end
  out(L)
  logw("partie " .. S.part .. " (" .. cause .. ") : " .. path, lv("INFO"))
  drain(FIN_MAX_APPELS)     -- la reprise du collecteur : O et P des objets vivants
  return true
end


-- Le sommeil n'arrete que la relève : la mesure de charge ne depend pas du pont, elle continue jusqu'a la fin.
local function frame()
  local rt = DCS.getRealTime()
  if S.last_rt then
    local d = rt - S.last_rt
    S.frames = S.frames + 1
    if d > S.maxdt then S.maxdt = d end
  end
  S.last_rt = rt
  if not S.asleep and rt - S.last_rel >= RR_CONFIG.RELEVE_S then
    S.last_rel = rt
    do_releve()
  end
  if rt >= S.s_due then
    write_S(rt)
    local cause = cut_cause(rt)
    if cause then cut_part(cause, rt) end
  end
end

-- ---------------------------------------------------------------- cycle de la mission
local function guarded(name, fn, ...)
  local c0 = os.clock()
  local ok, err = pcall(fn, ...)
  if S then
    S.cpu = S.cpu + (os.clock() - c0)
    if ok then
      S.hfail[name] = 0
    else
      S.hfail[name] = (S.hfail[name] or 0) + 1
      logw("erreur du hook (" .. name .. ", " .. S.hfail[name] .. "/5) : " .. tostring(err))
      if S.hfail[name] >= 5 then
        S.hfail[name] = 0
        if S.asleep then
          S.off = true    -- le hook lui-meme est en panne : on ne l'appelle plus, jusqu'a la fin de la mission
          logw("le hook ne peut plus ecrire, mesure de charge arretee jusqu'a la fin de la mission", lv("ERROR"))
        else
          go_sleep("hook:" .. name .. ":" .. tostring(err))
        end
      end
    end
  elseif not ok then
    logw("erreur du hook (" .. name .. ") : " .. tostring(err))
  end
  return ok
end

local function start_mission()
  if S and S.f then pcall(function() S.f:close() end) end
  S = nil
  if RR_CONFIG and RR_CONFIG.MODE == "eteint" then
    logw("mode eteint : rien n'est enregistre", lv("INFO"))
    return
  end
  local ok, why = config_ok()
  if not ok then
    logw("configuration invalide (" .. why .. ") : agent inactif", lv("ERROR"))
    return
  end
  local name = ""
  pcall(function() name = clean(DCS.getMissionName()) end)
  local f, path = open_file(name)
  S = {
    f = f, path = path, name = name, start_utc = utc(),
    lines = 0, bytes = 0, count = {}, pend = {}, players = {}, last_j = {}, hfail = {},
    cpu = 0, longest = 0, frames = 0, maxdt = 0, tracked = 0, last_t = 0,
    cfail = 0, injected = false, head_done = false, asleep = nil, off = false,
    rec = base_name_of(path), part = 1, part_t0 = 0, conn = {}, had_conn = false, empty_since = nil, cm_lines = {},
  }
  S.part_t0 = mission_t()
  local rt0 = 0
  pcall(function() rt0 = DCS.getRealTime() end)
  S.s_rt0, S.last_rel, S.last_s, S.s_due, S.last_rt = rt0, rt0, rt0, rt0 + 60, rt0
  if #RR_INCONNUS > 0 then logw("reglage(s) inconnu(s) ignore(s) : " .. concat(RR_INCONNUS, ", ")) end
  logw("enregistrement dans " .. path .. " (mode " .. RR_CONFIG.MODE .. ")", lv("INFO"))
  local okI, e = inject()
  if not okI then logw("injection du collecteur differee : " .. tostring(e)) end
end

-- La ligne F n'est ecrite qu'ici, a la fin de la mission, raison "fin" : un agent en sommeil l'ecrit aussi.
local function stop_mission()
  if not S then return end
  if not S.asleep and S.injected then
    for _ = 1, FIN_MAX_APPELS do
      local ok, n, _, reste = pcall(releve_once)
      if not ok or not n or (reste or 0) <= 0 then break end
    end
  end
  local okF, errF = pcall(function()
    write_head(nil)
    flush_pending()
    write_F("fin")
  end)
  if not okF then logw("ligne F non ecrite : " .. tostring(errF), lv("ERROR")) end
  pcall(function() S.f:close() end)
  S = nil
end

local PFIELDS = { "name", "ucid", "side", "slot" }

-- Une fiche lisible fait foi pour ses quatre champs (un slot vide s'ecrit vide : spectateur). Un changement de slot
-- dont la fiche est vide (le joueur s'en va : DCS l'envoie juste avant la deconnexion) n'ecrit rien ; la deconnexion
-- reprend, champ par champ, ce que le serveur rend encore, sinon ce qui est garde.
-- le compte des joueurs connectes : le serveur lui-meme (son id reseau) n'est pas un joueur
local function track_conn(action, id)
  if id == server_id() then return end
  if action == "deconnexion" then S.conn[id] = nil else S.conn[id] = true end
  if action == "connexion" then S.had_conn = true end
  if next(S.conn) == nil then
    if S.had_conn and not S.empty_since then
      local ok, rt = pcall(function() return DCS.getRealTime() end)
      S.empty_since = (ok and rt) or S.last_rt or 0
    end
  else
    S.empty_since = nil
  end
end

local function on_player(action, id)
  track_conn(action, id)
  local info = {}
  local ok, r = pcall(net.get_player_info, id)
  if ok and type(r) == "table" then info = r end
  local c = S.players[id] or {}
  local any = false
  for _, k in ipairs(PFIELDS) do if known(info[k]) then any = true end end
  if action == "slot" and not any then return end
  local m = {}
  for _, k in ipairs(PFIELDS) do
    if known(info[k]) or action ~= "deconnexion" then m[k] = info[k] else m[k] = c[k] end   -- fiche lisible : elle fait foi
  end
  if action == "deconnexion" then
    S.players[id] = nil
  else
    S.players[id] = m
  end
  -- DCS appelle deux fois onPlayerChangeSlot pour une prise de slot dynamique : une J identique a la derniere J ecrite pour
  -- le meme id reseau (action, t tel qu'ecrit, nom, ucid, cote, slot) n'est pas ecrite une seconde fois.
  local cols = { action, fmt("%.3f", mission_t()), clean(m.name), clean(m.ucid), clean(m.side), clean(m.slot) }
  local prev = S.last_j[id]
  if prev then
    local same = true
    for i = 1, #cols do if prev[i] ~= cols[i] then same = false; break end end
    if same then return end
  end
  S.last_j[id] = cols
  local l = row({ "J", cols[2], utc(), action, tostring(id), cols[3], cols[4], cols[5], cols[6] })
  if S.head_done then out({ l }) else S.pend[#S.pend + 1] = l end
end

-- ---------------------------------------------------------------- l'etat du serveur (1.8.0)
-- Logs\ReadyRoom\etat\etat.txt : une ligne, reecrite en entier. L'interrupteur est le dossier : le hook ne le cree jamais, sans lui
-- l'ouverture echoue et rien ne s'ecrit (la tache d'envoi le cree, sauf si la cle etat le coupe). Independant de l'enregistreur S.
-- v1.10.0 : une erreur retire etat.txt, s'ecrit dans etat\erreur.txt (RRERREUR, 1, instant, version, etape, message, fin) et un nouvel
-- essai a lieu toutes les ETAT_ESSAI_S de temps reel ; l'ecriture suivante qui reussit retire erreur.txt.
-- etat\api.txt : au chargement du noyau, ce que l'API de DCS offre (RRAPI, 1, instant, version, nom=1 ou nom=0 ..., fin), sans rien appeler.
local ETAT_GARDE_S = 10
local ETAT_ESSAI_S = 60
local ETAT_FIGE_S = 2          -- sans getPause : l'horloge de la mission immobile depuis ETAT_FIGE_S de temps reel vaut une pause
local ETAT_MESSAGE_MAX = 200
local E = { mission = false, depuis = utc(), etat = nil, joueurs = nil, lu = nil, ecrit = nil,
            etape = nil, echec = nil, panne = false, mt = nil, mt_rt = nil }

-- les n premiers caracteres (et non octets) d'un texte UTF-8
local function coupe(s, n)
  local t = {}
  for c in s:gmatch("[%z\1-\127\192-\255][\128-\191]*") do
    if #t == n then break end
    t[#t + 1] = c
  end
  return concat(t)
end

local function etat_dossier()
  return lfs.writedir() .. "Logs" .. SEP .. "ReadyRoom" .. SEP .. "etat"
end

local function reel()
  local ok, rt = pcall(function() return DCS.getRealTime() end)
  if ok and type(rt) == "number" then return rt end
  return 0
end

local function etat_mission()
  local ok, v = pcall(function() return DCS.getMissionName() end)
  if not ok or v == nil then return "" end
  return coupe(clean(tostring(v):match("[^/\\]*$")), 100)     -- sans dossier
end

local function etat_joueurs()
  local ok, n = pcall(function()
    local serveur, k = server_id(), 0
    for _, id in ipairs(net.get_player_list()) do
      if id ~= serveur then k = k + 1 end
    end
    return k
  end)
  if ok then return n end
  return nil
end

-- la table Sim a remplace DCS dans l'API : Sim.getPause d'abord ; absent ou en erreur, DCS.getPause. Rend (reussi, valeur).
local function lit_pause()
  if type(Sim) == "table" and type(Sim.getPause) == "function" then
    local ok, v = pcall(Sim.getPause)
    if ok then return true, v end
  end
  return pcall(function() return DCS.getPause() end)
end

-- getPause (Sim puis DCS), ou a defaut (absents ou en erreur) l'horloge de la mission : en pause si elle n'a pas bouge entre deux lectures
-- espacees d'au moins ETAT_FIGE_S de temps reel ; en cours tant que la seconde n'est pas faite
local function etat_pause(rt)
  local ok, v = lit_pause()
  if ok then
    E.mt = nil
    return v == true
  end
  local mt = DCS.getModelTime()
  if E.mt == nil or mt ~= E.mt or rt < E.mt_rt then
    E.mt, E.mt_rt = mt, rt
    return false
  end
  return rt - E.mt_rt >= ETAT_FIGE_S
end

-- une ecriture ou une fermeture qui ne rend rien n'est pas un echec : seul un message d'erreur en est un
local function etat_verifie(ok, err)
  if not ok and err ~= nil then error(err, 0) end
end

-- ecrit si l'etat ou le nombre a change, sinon toutes les ETAT_GARDE_S ; une ouverture refusee est une erreur
local function etat_ecrire(rt, etat, joueurs, mission, force)
  if not force and etat == E.etat and joueurs == E.joueurs and E.ecrit and rt - E.ecrit < ETAT_GARDE_S then return end
  E.etape = "ouverture"
  local f, e = io.open(etat_dossier() .. SEP .. "etat.txt", "wb")
  if not f then error(e or "", 0) end
  E.etape = "ecriture"
  local okw, errw = pcall(function()
    etat_verifie(f:write(row({ "RRETAT", "1", utc(), etat, E.depuis, joueurs and tostring(joueurs) or "", mission, "fin" }) .. "\n"))
  end)
  local okc, errc = pcall(function() etat_verifie(f:close()) end)     -- ferme meme apres une ecriture en echec : le retrait doit passer
  if not okw then error(errw, 0) end
  if not okc then
    E.etape = "fermeture"
    error(errc, 0)
  end
  E.etat, E.joueurs, E.ecrit = etat, joueurs, rt
  E.echec = nil
  pcall(function() os.remove(etat_dossier() .. SEP .. "erreur.txt") end)
  if E.panne then
    E.panne = false
    logw("etat du serveur de nouveau ecrit", lv("INFO"))
  end
end

local function etat_releve(rt, force)
  -- l'interrupteur d'abord : sans le dossier, aucun appel a DCS ni au reseau pour l'etat, aucune ouverture
  E.etape = "dossier"
  if lfs.attributes(etat_dossier(), "mode") ~= "directory" then
    E.ecrit, E.echec, E.mt = nil, nil, nil          -- le dossier qui renait sert des la seconde suivante
    return
  end
  if not E.mission then
    etat_ecrire(rt, "mission-arretee", nil, "", force)
    return
  end
  E.etape = "pause"
  local etat = "en-cours"
  if etat_pause(rt) then etat = "en-pause" end
  E.etape = "joueurs"
  local joueurs = etat_joueurs()
  E.etape = "mission"
  local mission = etat_mission()
  etat_ecrire(rt, etat, joueurs, mission, force)
end

-- la ligne de etat\erreur.txt ; ne leve jamais
local function etat_dire_erreur(message)
  pcall(function()
    local f = io.open(etat_dossier() .. SEP .. "erreur.txt", "wb")
    if not f then return end
    pcall(function() f:write(row({ "RRERREUR", "1", utc(), RR_VERSION, E.etape, message, "fin" }) .. "\n") end)
    f:close()
  end)
end

-- tout sous pcall ; apres une erreur, plus rien avant ETAT_ESSAI_S. Une ligne a dcs.log au premier echec, une a la reprise.
local function etat_sur(rt, force)
  if E.echec and rt >= E.echec and rt - E.echec < ETAT_ESSAI_S then return end
  E.etape = "dossier"
  local ok, err = pcall(etat_releve, rt, force)
  if ok then return end
  E.echec, E.ecrit, E.mt = rt, nil, nil
  pcall(function() os.remove(etat_dossier() .. SEP .. "etat.txt") end)     -- jamais un etat faux : l'agent dira « inconnu »
  local message = ""
  pcall(function() message = coupe(clean(tostring(err)), ETAT_MESSAGE_MAX) end)
  etat_dire_erreur(message)
  if not E.panne then
    E.panne = true
    logw("etat du serveur indisponible (" .. E.etape .. ") : " .. message .. " ; nouvel essai toutes les " .. ETAT_ESSAI_S .. " s")
  end
end

-- un debut ou une fin de mission reessaie tout de suite : apres la fin, aucune image ne vient plus le faire
local function etat_bascule(mission)
  E.mission, E.depuis = mission, utc()
  E.echec, E.mt = nil, nil
  local rt = reel()
  E.lu = rt
  etat_sur(rt, true)
end

-- au plus une lecture par seconde reelle (onSimulationFrame tourne aussi pendant une pause)
local function etat_image()
  local rt = reel()
  if E.lu and rt >= E.lu and rt - E.lu < 1 then return end
  E.lu = rt
  etat_sur(rt, false)
end

-- une fois par chargement du noyau, si le dossier etat existe ; les fonctions ne sont pas appelees
local function etat_api()
  pcall(function()
    if lfs.attributes(etat_dossier(), "mode") ~= "directory" then return end
    local tables = { Sim = Sim, DCS = DCS, net = net }
    local cols = { "RRAPI", "1", utc(), RR_VERSION }
    local function dit(nom, lire)
      local ok, v = pcall(lire)
      cols[#cols + 1] = nom .. ((ok and v ~= nil) and "=1" or "=0")
    end
    for _, t in ipairs({ "Sim", "DCS" }) do
      dit(t, function() return tables[t] end)
    end
    for _, t in ipairs({ "Sim", "DCS" }) do
      for _, n in ipairs({ "getPause", "setPause", "exitProcess", "getMissionFilename" }) do
        dit(t .. "." .. n, function() return tables[t][n] end)
      end
    end
    for _, n in ipairs({ "missionlist_get", "missionlist_run", "load_mission", "stop_game", "start_server", "send_chat" }) do
      dit("net." .. n, function() return tables.net[n] end)
    end
    -- ce que rendent ici une ecriture, une fermeture et un renommage reussis (rien, vrai, autre), sur un fichier d'essai retire aussitot
    local function rendu(...)
      if select("#", ...) == 0 then return "rien" end
      if (...) == true then return "vrai" end
      return "autre"
    end
    local essai = etat_dossier() .. SEP .. "api.essai"
    local vu = { "autre", "autre", "autre" }
    pcall(os.remove, essai)
    pcall(function()
      local e = io.open(essai .. ".tmp", "wb")
      if not e then return end
      vu[1] = rendu(e:write("x"))
      vu[2] = rendu(e:close())
      vu[3] = rendu(os.rename(essai .. ".tmp", essai))
    end)
    pcall(os.remove, essai)
    pcall(os.remove, essai .. ".tmp")
    cols[#cols + 1] = "io.write=" .. vu[1]
    cols[#cols + 1] = "io.close=" .. vu[2]
    cols[#cols + 1] = "os.rename=" .. vu[3]
    cols[#cols + 1] = "fin"
    local f = io.open(etat_dossier() .. SEP .. "api.txt", "wb")
    if not f then return end
    pcall(function() f:write(row(cols) .. "\n") end)
    f:close()
  end)
end

-- ---------------------------------------------------------------- le pilotage des missions (1.11.0)
-- Logs\ReadyRoom\commande\ : l'interrupteur. Le dossier est cree, vide et retire par la tache d'envoi (case "Piloter le serveur") ;
-- absent, aucune fonction de pilotage n'est appelee. Une ligne par fichier, champs separes par des tabulations, "fin" au bout ;
-- ecriture en deux temps (.tmp puis renommage). La prise d'un ordre est un renommage : la tache retire l'ordre par le meme geste,
-- un seul des deux gagne. Independant de l'enregistreur S et de l'ecriture de l'etat ; une lecture par seconde reelle au plus.
-- Dans DCS un geste reussi (write, close, os.rename, os.remove) peut ne rien rendre : un renommage se juge a son effet (P.renommer).
--   ordre.txt     (tache)  RRORDRE 1 id type instant mission attendue attendue_depuis preavis_s annule texte fin
--   annule.txt    (tache)  RRANNULE 1 id id_annule instant fin
--   ferme.txt     (tache)  RRFERME 1 instant fin : la case est decochee, le dossier attend des resultats ; plus rien ne se joue
--   pris.txt      (hook)   RRPRIS 1 id type etape instant fin_preavis puis : reels, visee, attendue, texte... fin
--   resultat.txt  (hook)   RRRESULTAT 1 id statut detail fin ; une ligne par resultat, ajoutee a celles que la tache n'a pas lues
--   missions.txt  (hook)   RRMISSIONS 1 en_cours tronquee fin, puis une ligne "id nom fin" par mission
--   chemins.txt   (hook)   RRCHEMINS 1 en_cours chemin fin, puis une ligne "id chemin fin" par mission de la liste (1.13.0) :
--                          local, jamais envoye ni ecrit a dcs.log
--   liste.txt     (hook)   RRLISTE 1 ajoutee|retiree nom_ou_chemin corbeille|reste fin, une ligne par changement de la liste en vigueur (1.13.0) :
--                          DCS oublie sa liste quand il la relit, le hook la refait alors (et seulement alors) ; liste.avant garde l'etat d'avant le geste
--   lancement.txt (hook)   RRLANCEMENT 1 instant n fin : l'instant de lancement du DCS pour lequel liste.txt est en vigueur ; puis une ligne
--                          RRLANCEMENT 1 ajoutee|retiree chemin fin par changement qui reste a finir
--   parti.txt     (tache)  RRPARTI 1 chemin fin : le fichier d'une mission retiree est parti a la corbeille (1.13.0) ; le hook le prend
--   vie.txt       (hook)   RRVIE 1 instant version fin
--   regle.txt     (tache)  RRREGLE 1 regle fin : la pause automatique (1.12.0) ; jamais ecrit ni retire par le hook
--   machine.txt   (tache)  RRMACHINE 1 preavis|fermer instant fin texte fin : l'arret de la machine (1.14.0)
-- L'ordre en cours vit dans pris.txt, jamais seulement en memoire : le noyau est relu a chaque mission.
local P = { lu = nil, vie = nil, liste = nil, chemins = nil, id = nil, panne = false, muette = false, inerte = false }

P.ORDRE_MAX_S = 15        -- un ordre.txt plus vieux est efface sans etre joue
P.GARDE_S = 300           -- au chargement du noyau, un pris.txt "chargement" ou "rendre" plus jeune est garde
P.VIE_S = 10
P.ECART_S = 30          -- au-dela, l'instant de lancement note est celui d'un autre lancement
P.ARRET_MAX_S = 60        -- net.stop_game sans fin de mission
P.TEXTE_MAX = 200
P.LISTE_MAX = 100
P.CHAMPS = { "id", "type", "etape", "instant", "fin_le", "fin_rt", "etape_rt", "visee", "visee_nom", "attendue", "depuis",
             "preavis", "dit60", "dit10", "statut", "detail", "annuleur", "texte" }

function P.dossier()
  return lfs.writedir() .. "Logs" .. SEP .. "ReadyRoom" .. SEP .. "commande"
end

function P.chemin(nom)
  return P.dossier() .. SEP .. nom
end

function P.dossier_la()
  local ok, v = pcall(function() return lfs.attributes(P.dossier(), "mode") == "directory" end)
  return ok and v == true
end

function P.actif()
  return type(os.rename) == "function" and P.dossier_la()
end

-- K2 : Sim si la table existe et porte la fonction, DCS a defaut ; net tel quel
function P.fonction(nom)
  if type(Sim) == "table" and type(Sim[nom]) == "function" then return Sim[nom] end
  if type(DCS) == "table" and type(DCS[nom]) == "function" then return DCS[nom] end
  return nil
end

function P.net(nom)
  if type(net) == "table" and type(net[nom]) == "function" then return net[nom] end
  return nil
end

-- secondes depuis 1970 d'un instant "AAAA-MM-JJTHH:MM:SSZ" (calendrier civil, sans fuseau) ; nil s'il est hors forme
function P.secondes(s)
  local y, m, d, h, mi, sec = tostring(s):match("^(%d%d%d%d)%-(%d%d)%-(%d%d)T(%d%d):(%d%d):(%d%d)Z$")
  if not y then return nil end
  y, m, d = tonumber(y), tonumber(m), tonumber(d)
  if m <= 2 then y, m = y - 1, m + 12 end
  local jours = 365 * y + math.floor(y / 4) - math.floor(y / 100) + math.floor(y / 400) + math.floor((153 * (m - 3) + 2) / 5) + d - 719469
  return jours * 86400 + tonumber(h) * 3600 + tonumber(mi) * 60 + tonumber(sec)
end

-- ---------------------------------------------------------------- les fichiers
function P.existe(nom)
  local f = io.open(P.chemin(nom), "rb")
  if not f then return false end
  f:close()
  return true
end

function P.lire(nom)
  local f = io.open(P.chemin(nom), "rb")
  if not f then return nil end
  local t = f:read("*a")
  f:close()
  return t
end

function P.present(chemin)
  return lfs.attributes(chemin, "mode") ~= nil
end

-- la case est decochee et le dossier attend encore des resultats : rien ne s'y joue plus, sans relire aucun reglage
function P.ferme()
  return P.present(P.chemin("ferme.txt"))
end

-- le seul renommage du pilotage. Dans DCS un renommage reussi peut ne rien rendre : il se juge a son effet. La destination
-- est videe d'abord (sous Windows, rename ne remplace pas) : presente apres, c'est que ce geste l'y a mise. Une destination
-- qui ne se vide pas : rien n'est tente. Vrai seulement si le geste est gagne.
function P.renommer(source, dest)
  pcall(os.remove, dest)
  if P.present(dest) then return false end
  pcall(os.rename, source, dest)
  return P.present(dest)
end

-- ecriture en deux temps. Rend ecrit (la destination est la et le .tmp est parti), puis pose (le .tmp est parti : le
-- renommage a eu lieu, meme si la tache a deja repris la destination ; rien d'ancien ne doit alors etre remis).
function P.ecrire(nom, texte)
  local dest = P.chemin(nom)
  local tmp = dest .. ".tmp"
  local f = io.open(tmp, "wb")
  if not f then return false end
  local okw = pcall(function() etat_verifie(f:write(texte)) end)
  local okc = pcall(function() etat_verifie(f:close()) end)
  if not (okw and okc) then
    os.remove(tmp)
    return false, false
  end
  local la = P.renommer(tmp, dest)
  local pose = not P.present(tmp)
  if not pose then os.remove(tmp) end
  return la and pose, pose
end

function P.retirer(nom)
  pcall(os.remove, P.chemin(nom))
end

-- les champs d'une ligne "TAG 1 ... fin" ; nil si elle est hors forme
function P.champs(texte, tag, n)
  if not texte then return nil end
  local l = texte:gsub("[\r\n]+$", "")
  local c = split(l, "\t")
  if #c ~= n or c[1] ~= tag or c[2] ~= "1" or c[n] ~= "fin" then return nil end
  return c
end

function P.ligne_pris(p)
  local c = { "RRPRIS", "1" }
  for _, k in ipairs(P.CHAMPS) do c[#c + 1] = clean(p[k]) end
  c[#c + 1] = "fin"
  return row(c) .. "\n"
end

function P.lire_pris()
  local c = P.champs(P.lire("pris.txt"), "RRPRIS", #P.CHAMPS + 3)
  if not c then return nil end
  local p = {}
  for i, k in ipairs(P.CHAMPS) do p[k] = c[i + 2] end
  return p
end

-- change l'etape de pris.txt : il est d'abord pris par renommage (la tache le retire par le meme geste).
-- true ; "absent" (la tache l'a retire : ne rien faire) ; false (a reessayer, ou ecriture impossible et pris.txt perdu)
function P.remplacer(p)
  if not P.renommer(P.chemin("pris.txt"), P.chemin("pris.tenu")) then
    if P.existe("pris.txt") then return false end
    return "absent"
  end
  local ecrit, pose = P.ecrire("pris.txt", P.ligne_pris(p))
  if not ecrit then
    if pose then P.retirer("pris.tenu") return "absent" end
    P.renommer(P.chemin("pris.tenu"), P.chemin("pris.txt"))
    return false
  end
  -- case decochee, la tache retire aussi pris.tenu : qui le renomme le premier gagne
  if not P.renommer(P.chemin("pris.tenu"), P.chemin("pris.vu")) then
    P.retirer("pris.txt")
    return "absent"
  end
  P.retirer("pris.vu")
  return true
end

-- ajoute des resultats { id, statut, detail } a ceux que la tache n'a pas encore lus
function P.resultats(liste)
  local lignes = {}
  for _, r in ipairs(liste) do
    lignes[#lignes + 1] = row({ "RRRESULTAT", "1", r[1], r[2], r[3], "fin" }) .. "\n"
  end
  local avant = ""
  local pris = P.renommer(P.chemin("resultat.txt"), P.chemin("resultat.ancien"))
  if pris then avant = P.lire("resultat.ancien") or ""
  elseif P.existe("resultat.txt") then return false end          -- ni pris par ici, ni par la tache : a reessayer
  local ecrit, pose = P.ecrire("resultat.txt", avant .. concat(lignes))
  if ecrit then
    P.retirer("resultat.ancien")
    return true
  end
  if pris and not pose then P.renommer(P.chemin("resultat.ancien"), P.chemin("resultat.txt")) end
  return false
end

-- rend le resultat d'un ordre deja a l'etape "rendre", puis retire pris.txt
function P.rendre(p)
  local l = { { p.id, p.statut, p.detail } }
  if p.annuleur ~= "" then l[#l + 1] = { p.annuleur, "fait", "annulé" } end
  if not P.resultats(l) then return false end
  P.retirer("pris.txt")
  return true
end

-- conclut l'ordre pris : l'etape "rendre" d'abord (jamais rejoue ensuite), le resultat apres
function P.conclure(p, statut, detail, annuleur)
  p.etape, p.statut, p.detail, p.annuleur, p.instant = "rendre", statut, detail, annuleur or "", utc()
  local r = P.remplacer(p)
  if r ~= true then return r == "absent" end
  P.rendre(p)
  return true
end

-- ---------------------------------------------------------------- les missions
-- 16 chiffres hexadecimaux sur le chemin en minuscules (deux empreintes polynomiales : Lua 5.1 n'a pas d'operateurs de bits)
function P.empreinte(chemin)
  local s = tostring(chemin):gsub("/", "\\"):lower()
  local a, b = 5381, 52711
  for i = 1, #s do
    local o = s:byte(i)
    a = (a * 131 + o) % 4294967291
    b = (b * 137 + o) % 4294967279
  end
  return fmt("%04x%04x%04x%04x", math.floor(a / 65536), a % 65536, math.floor(b / 65536), b % 65536)
end

function P.nom_mission(chemin)
  local n = tostring(chemin):match("[^/\\]*$") or ""
  n = n:gsub("%.[Mm][Ii][Zz]$", "")
  return coupe(clean(n), 100)
end

-- la liste du serveur DCS, relue a l'instant : { chemin, ... } ; nil si la fonction manque ou ne rend pas de liste
function P.liste_dcs()
  local get = P.net("missionlist_get")
  if not get then return nil end
  local t = get()
  if type(t) ~= "table" then return nil end
  local l = type(t.missionList) == "table" and t.missionList or t
  local r = {}
  for _, f in ipairs(l) do
    if type(f) == "string" then r[#r + 1] = f end
  end
  return r, tonumber(t.current)
end

-- le fichier de la mission en cours, ou nil
function P.fichier()
  local f = P.fonction("getMissionFilename")
  if not f then return nil end
  local ok, v = pcall(f)
  if ok and type(v) == "string" and v ~= "" then return v end
  return nil
end

-- la table cfg de Config\serverSettings.lua, lue a l'instant ; nil si elle ne se lit pas. Le fichier n'est jamais ecrit.
function P.reglages_serveur()
  local env = {}
  local f = loadfile(lfs.writedir() .. "Config" .. SEP .. "serverSettings.lua")
  if f then
    setfenv(f, env)
    if not pcall(f) then env = {} end
  end
  if type(env.cfg) ~= "table" then return nil end
  return env.cfg
end

function P.lisible(chemin)
  local f = io.open(chemin, "rb")
  if not f then return false end
  f:close()
  return true
end

function P.ecrire_vie()
  return (P.ecrire("vie.txt", row({ "RRVIE", "1", utc(), RR_VERSION, "fin" }) .. "\n"))
end

-- chemins.txt d'abord : qui voit une liste neuve dans missions.txt a deja ses chemins
function P.ecrire_missions()
  local l = P.liste_dcs()
  if not l then return end
  pcall(P.oublier, l)
  local une, vus = {}, {}          -- une mission n'est dite qu'une fois, meme si DCS l'a deux fois
  for i = 1, #l do
    local id = P.empreinte(l[i])
    if not vus[id] then vus[id] = true une[#une + 1] = l[i] end
  end
  l = une
  -- chemins.txt dit en cours le fichier que DCS annonce, mission ou non (il peut le charger) ; missions.txt, seulement en mission
  local fichier = P.fichier() or ""
  P.annonce = fichier
  local annonce = fichier ~= "" and P.empreinte(fichier) or ""
  local cours = E.mission and annonce or ""
  local t = { row({ "RRMISSIONS", "1", cours, #l > P.LISTE_MAX and "1" or "0", "fin" }) }
  local c = { row({ "RRCHEMINS", "1", annonce, clean(fichier), "fin" }) }
  for i = 1, #l do
    local id = P.empreinte(l[i])
    if i <= P.LISTE_MAX then t[#t + 1] = row({ id, P.nom_mission(l[i]), "fin" }) end
    c[#c + 1] = row({ id, clean(l[i]), "fin" })
  end
  local chemins = concat(c, "\n") .. "\n"
  if chemins ~= P.chemins or not P.existe("chemins.txt") then
    if not P.ecrire("chemins.txt", chemins) then return false end
    P.chemins = chemins
  end
  local texte = concat(t, "\n") .. "\n"
  if texte ~= P.liste or not P.existe("missions.txt") then
    if not P.ecrire("missions.txt", texte) then return false end
    P.liste = texte
  end
end

-- ---------------------------------------------------------------- le preavis
-- K9 : le texte est une donnee. Chaque octet part en \ddd dans le code envoye au pont.
function P.annoncer(p, reste)
  local msg = coupe(clean(p.texte), P.TEXTE_MAX)
  if msg ~= "" then msg = msg .. " " end
  msg = msg .. fmt("%d:%02d", math.floor(reste / 60), reste % 60)
  local chat = P.net("send_chat")
  if chat then pcall(chat, msg, true) end
  pcall(function()
    local octets = msg:gsub(".", function(c) return fmt("\\%03d", c:byte()) end)
    bridge("trigger.action.outText(\"" .. octets .. "\", 10)\nreturn \"#T\", 0")
  end)
end

-- ---------------------------------------------------------------- l'arret de la machine (1.14.0)
-- commande\machine.txt (tache) : RRMACHINE 1 preavis|fermer instant fin texte fin. Lu une fois par seconde reelle au plus, ignore
-- case fermee. preavis : le texte et le temps restant aux joueurs. fermer : DCS se ferme, mission arretee d'abord (la ligne F est
-- donc ecrite), une seule fois. Aucun ordre de mission n'est touche. Le hook n'eteint rien : Windows est l'affaire de la tache.
local AM = { fin = nil, texte = nil, joueurs = nil, dit60 = false, dit10 = false, fait = nil, attente = nil, panne = false }

AM.FERMER_S = 90        -- un "fermer" plus vieux ne fait rien
AM.SECOURS_S = 15       -- net.stop_game sans onSimulationStop : la fermeture n'attend pas davantage

function AM.oublier()
  AM.fin, AM.texte, AM.joueurs = nil, nil, nil
end

-- annonce a la premiere lecture s'il y a un joueur, quand un joueur arrive sur une instance vide, a 60 s et a 10 s de la fin
function AM.preavis(c)
  local fin = P.secondes(c[5])
  if not fin then return end
  local reste = fin - P.secondes(utc())
  if reste <= 0 then return end
  local n, annonce = etat_joueurs(), nil
  if AM.fin ~= c[5] or AM.texte ~= c[6] then
    AM.fin, AM.texte, AM.joueurs, AM.dit60, AM.dit10 = c[5], c[6], nil, false, false
    annonce = reste
  elseif AM.joueurs == 0 and n and n > 0 then annonce = reste
  elseif reste <= 10 and not AM.dit10 then annonce = 10
  elseif reste <= 60 and not AM.dit60 then annonce = 60
  end
  if reste <= 60 then AM.dit60 = true end
  if reste <= 10 then AM.dit10 = true end
  if n then AM.joueurs = n end
  if annonce and n ~= 0 then P.annoncer({ texte = coupe(c[6], P.TEXTE_MAX) }, annonce) end
end

function AM.quitter()
  AM.attente = nil
  guarded("stop", stop_mission)          -- la ligne F avant la fermeture
  local quitter = P.fonction("exitProcess")
  if not quitter then
    logw("arret de la machine : exitProcess absent de cette version de DCS, DCS reste ouvert")
    return
  end
  logw("arret de la machine : fermeture de DCS", lv("INFO"))
  quitter()
end

-- une seule fois : le fichier est pris par renommage avant tout geste, le noyau relu ou un DCS relance ne le rejoue pas
function AM.fermer(c, rt)
  local instant = P.secondes(c[4])
  if not instant then return end
  local age = P.secondes(utc()) - instant
  if age < -5 or age > AM.FERMER_S then return end
  if not P.renommer(P.chemin("machine.txt"), P.chemin("machine.vu")) then return end
  P.retirer("machine.vu")
  if AM.attente or AM.fait == c[4] then return end
  AM.fait = c[4]
  AM.oublier()
  if not E.mission then AM.quitter() return end
  local arreter = P.net("stop_game")
  if not arreter then
    logw("arret de la machine : net.stop_game absent de cette version de DCS, DCS reste ouvert")
    return
  end
  logw("arret de la machine : mission arretee avant la fermeture de DCS", lv("INFO"))
  AM.attente = rt          -- note AVANT le geste : onSimulationStop peut venir pendant lui
  arreter()
end

function AM.lire(rt)
  local c = P.champs(P.lire("machine.txt"), "RRMACHINE", 7)
  if c and c[3] == "preavis" then AM.preavis(c) return end
  AM.oublier()
  if c and c[3] == "fermer" then AM.fermer(c, rt) end
end

-- une erreur : une ligne a dcs.log, une fois ; rien d'autre du hook n'est touche
function AM.sur(fn, ...)
  local ok, err = pcall(fn, ...)
  if ok or AM.panne then return end
  AM.panne = true
  logw("arret de la machine en erreur : " .. coupe(clean(tostring(err)), 200))
end

-- ---------------------------------------------------------------- la pause automatique (1.12.0)
-- La regle de regle.txt : dcs (le defaut : aucun appel a DCS), jamais, sans-joueur, chargement. A chacun de quatre moments (la regle
-- change, la mission est chargee, le premier joueur arrive, le dernier part) un etat est voulu et tenu DUREE_S de temps reel, puis
-- plus rien : jamais en continu. Un ordre de mission ferme la tenue : la regle ne contredit pas une personne.
local A = { vue = nil, rate = false, charge = false, fenetre = nil, joueurs = nil, avant = nil, panne = false }

A.DUREE_S = 10
A.REGLES = { dcs = true, jamais = true, ["sans-joueur"] = true, chargement = true }

-- la regle en place, et si elle est sure : une ligne lisible ou un dossier ferme (case decochee). Absente, illisible, mal formee
-- ou inconnue : dcs, non sure.
function A.lire()
  local ok, r, sure = pcall(function()
    if P.ferme() then return "dcs", true end
    local c = P.champs(P.lire("regle.txt"), "RRREGLE", 4)
    if c and A.REGLES[c[3]] then return c[3], true end
    return "dcs", false
  end)
  if not ok then return "dcs", false end
  return r, sure
end

-- hors d'une mission ou sans dossier : tout est oublie, la lecture suivante n'est pas un changement
function A.oublier()
  A.vue, A.rate, A.charge, A.fenetre, A.joueurs, A.avant = nil, false, false, nil, nil, nil
end

-- le tableau du contrat : true (en pause), false (en cours) ou nil (rien)
function A.voulu(regle, moment)
  if regle == "jamais" then return false end
  if regle == "sans-joueur" then
    if moment == "premier" then return false end
    if moment == "dernier" then return true end
    if A.joueurs == nil then return nil end
    return A.joueurs == 0
  end
  if moment == "charge" then return true end
  if moment == "regle" then return nil end
  return A.avant          -- "chargement", premier ou dernier joueur : l'etat du tour d'avant ; inconnu : rien
end

-- un tour, au rythme de P.image : le moment, puis la tenue
function A.tour(rt)
  if not E.mission then A.oublier() return end
  local regle, sure = A.lire()
  -- une regle connue n'est quittee sans ligne sure qu'au second tour de suite : d'ici la elle continue
  if not sure and A.vue and A.vue ~= "dcs" and not A.rate then
    regle, A.rate = A.vue, true
  else
    A.rate = false
  end
  local change = A.vue ~= nil and regle ~= A.vue
  A.vue = regle
  if change then A.charge = false end          -- la regle a change avant que « mission chargee » ait pu jouer
  if regle == "dcs" then
    A.charge, A.fenetre, A.joueurs, A.avant = false, nil, nil, nil
    return
  end
  local connu, n = A.joueurs, etat_joueurs()          -- nil : illisible, ne declenche rien et le dernier compte connu reste
  if n ~= nil then A.joueurs = n end
  local moment
  if A.charge and (regle ~= "sans-joueur" or A.joueurs ~= nil) then          -- "sans-joueur" attend le premier compte lisible
    moment, A.charge = "charge", false
  elseif change then moment = "regle"
  elseif connu == 0 and n and n > 0 then moment = "premier"
  elseif n == 0 and connu and connu > 0 then moment = "dernier" end
  if moment then
    local voulu = A.voulu(regle, moment)
    A.fenetre = nil
    if voulu ~= nil then A.fenetre = { voulu = voulu, debut = rt } end
  end
  local f = A.fenetre
  if f and (rt < f.debut or rt - f.debut > A.DUREE_S) then f, A.fenetre = nil, nil end
  local p = P.lire_pris()
  if p and p.etape == "pause" then          -- un ordre de pause attend sa relecture : la regle ne joue rien avant elle
    A.avant = p.type == "mission-pause"
    return
  end
  if not f and regle ~= "chargement" then          -- hors tenue : seul "chargement" lit la pause, pour l'etat d'avant
    A.avant = nil
    return
  end
  local ok, v = lit_pause()
  if not ok then error(v, 0) end
  if f and (v == true) ~= f.voulu then
    local poser = P.fonction("setPause")
    if not poser then error("setPause absente de cette version de DCS", 0) end
    poser(f.voulu)
  end
  if f then A.avant = f.voulu else A.avant = v == true end
end

-- le geste d'une personne ferme la tenue, oublie un « mission chargee » en attente ; « l'etat d'avant » devient ce qu'elle demande
function A.geste(genre)
  A.fenetre, A.charge = nil, false
  if genre == "mission-pause" then A.avant = true elseif genre == "mission-reprendre" then A.avant = false end
end

-- une erreur : la tenue se ferme, une ligne a dcs.log par mission ; le reste continue
function A.sur(rt)
  local ok, err = pcall(A.tour, rt)
  if ok then return end
  A.fenetre, A.avant = nil, nil
  if not A.panne then
    A.panne = true
    pcall(function() logw("pause automatique en panne : " .. coupe(clean(tostring(err)), 200)) end)
  end
end

-- ---------------------------------------------------------------- agir
-- K3 : la mission en cours est celle que l'ecran montrait (ce que porte etat.txt), nom et depuis (a 2 s pres)
function P.meme_mission(attendue, depuis)
  local nom = E.mission and etat_mission() or ""
  if nom ~= attendue then return false end
  if depuis ~= "" then
    local a, b = P.secondes(depuis), P.secondes(E.depuis)
    if not a or not b or math.abs(a - b) > 2 then return false end
  end
  return true
end

local ABSENTE = "commande absente de cette version de DCS"
local FERME = "refusé sur le serveur"

-- ce que fera l'ordre, verifie a l'instant : { etape, faire, visee, visee_nom } ou nil, statut, detail
function P.viser(genre, mission)
  local changee = "la mission a changé"
  if genre == "mission-charger" then
    if not P.net("missionlist_get") then return nil, "echec", ABSENTE end
    local l = P.liste_dcs() or {}
    local fichier, index
    for i, f in ipairs(l) do
      if P.empreinte(f) == mission then fichier, index = f, i; break end
    end
    if not fichier or not P.lisible(fichier) then return nil, "refuse", "mission introuvable" end
    local v = { etape = "chargement", visee = mission, visee_nom = P.nom_mission(fichier) }
    if E.mission then
      local cours = P.fichier()
      if cours and P.empreinte(cours) == mission then
        local charger = P.net("load_mission")
        if not charger then return nil, "echec", ABSENTE end
        v.faire = function() return charger(fichier) end
      else
        local lancer = P.net("missionlist_run")
        if not lancer then return nil, "echec", ABSENTE end
        v.faire = function() return lancer(index) end
      end
      return v
    end
    -- mission arretee : les reglages du serveur relus, mais la liste est celle que DCS a en memoire (un depot n'est pas dans le fichier,
    -- 1.13.0) ; l'index de depart change en memoire seulement ; serverSettings.lua n'est jamais ecrit
    local demarrer = P.net("start_server")
    if not demarrer then return nil, "echec", ABSENTE end
    local cfg = P.reglages_serveur()
    if not cfg then return nil, "echec", "chargement refusé par DCS" end
    cfg.missionList, cfg.listStartIndex = l, index
    v.faire = function() return demarrer(cfg) end
    return v
  end
  if not E.mission then return nil, "refuse", changee end
  if genre == "mission-relancer" then
    local charger = P.net("load_mission")
    if not charger or not P.fonction("getMissionFilename") then return nil, "echec", ABSENTE end
    local fichier = P.fichier()
    if not fichier or not P.lisible(fichier) then return nil, "refuse", "mission introuvable" end
    return { etape = "chargement", visee = P.empreinte(fichier), visee_nom = etat_mission(), faire = function() return charger(fichier) end }
  end
  if genre == "mission-pause" or genre == "mission-reprendre" then
    local poser = P.fonction("setPause")
    if not poser or not P.fonction("getPause") then return nil, "echec", ABSENTE end
    local v = genre == "mission-pause"
    return { etape = "pause", visee = "", visee_nom = "", faire = function() poser(v) end }
  end
  if genre == "mission-arreter" then
    local arreter = P.net("stop_game")
    if not arreter then return nil, "echec", ABSENTE end
    return { etape = "arret", visee = "", visee_nom = "", faire = function() arreter() end }
  end
  return nil, "refuse", ABSENTE
end

-- ---------------------------------------------------------------- le depot et le retrait (1.13.0)
-- Deux gestes sur la liste de DCS, sans preavis ni mission attendue, rien ne se charge. Chacun finit par un point de passage unique
-- (P.fin_ajout, P.fin_retrait). Rend statut, detail.
function P.places(l, id)
  local r = {}
  for i, f in ipairs(l) do
    if P.empreinte(f) == id then r[#r + 1] = i end
  end
  return r
end

function P.fin_ajout(chemin)
  return "fait", "mission ajoutée"
end

function P.fin_retrait(chemin, index)          -- neutre : seul l'agent sait ce que devient le fichier
  return "fait", "retirée de la liste"
end

-- ---------------------------------------------------------------- ce que DCS ne garde pas : commande\liste.txt (1.13.0)
-- DCS n'ecrit jamais sa liste : chaque changement est note ici AVANT le geste, et refait au debut de chaque mission.
-- Une ligne par chemin, le dernier geste l'emporte. Le hook seul l'ecrit ; local, jamais envoye ni ecrit a dcs.log.
function P.changements()
  local r = {}
  for ligne in (P.lire("liste.txt") or ""):gmatch("[^\n]+") do
    local c = P.champs(ligne, "RRLISTE", 6)
    if c and (c[3] == "ajoutee" or c[3] == "retiree") and c[4] ~= "" then r[#r + 1] = { etat = c[3], cible = c[4], ou = c[5] } end
  end
  return r
end

function P.chemin_change(c)          -- le chemin de la liste de DCS : une ajoutee est notee par son nom, dans Missions de l'instance
  if c.etat == "ajoutee" then return lfs.writedir() .. "Missions" .. SEP .. c.cible end
  return c.cible
end

function P.ecrire_changements(l)
  if #l == 0 then
    P.retirer("liste.txt")
    return not P.existe("liste.txt")
  end
  local t = {}
  for _, c in ipairs(l) do t[#t + 1] = row({ "RRLISTE", "1", c.etat, clean(c.cible), c.ou, "fin" }) .. "\n" end
  return (P.ecrire("liste.txt", concat(t)))
end

-- une note que son geste n'a pas confirmee (echec, ou DCS tue pendant lui) est defaite : liste.avant est ce qu'il y avait
function P.defaire()
  if not P.existe("liste.avant") then return true end
  local avant = P.lire("liste.avant") or ""
  local rendu
  if avant == "" then
    P.retirer("liste.txt")
    rendu = not P.existe("liste.txt")
  else
    rendu = P.ecrire("liste.txt", avant)
  end
  if rendu then P.retirer("liste.avant") end
  return rendu
end

function P.noter(etat, cible, ou)
  if not P.defaire() then return false end
  -- la premiere ligne : la liste de DCS la porte, rien n'est a refaire pour ce lancement
  if not P.existe("liste.txt") then P.ecrire_lancement(P.instant_lancement()) end
  if not P.ecrire("liste.avant", P.lire("liste.txt") or "") then return false end
  local nouveau = { etat = etat, cible = cible, ou = ou }
  local id, l = P.empreinte(P.chemin_change(nouveau)), {}
  for _, c in ipairs(P.changements()) do
    if P.empreinte(P.chemin_change(c)) ~= id then l[#l + 1] = c end
  end
  l[#l + 1] = nouveau
  if P.ecrire_changements(l) then return true end
  P.defaire()
  return false
end

-- note, puis joue le geste (vrai s'il a abouti). nil : la note ne s'ecrit pas, aucun geste ; false : le geste a echoue, la note est defaite
function P.note_et_joue(etat, cible, ou, geste)
  if not P.noter(etat, cible, ou) then return nil end
  local ok, r = pcall(geste)
  if ok and r then
    P.retirer("liste.avant")
    P.fini(P.empreinte(P.chemin_change({ etat = etat, cible = cible })))
    return true
  end
  P.defaire()
  if not ok then error(r, 0) end
  return false
end

-- la tache dit les fichiers partis a la corbeille : leur retrait cede si le fichier revient a sa place
function P.partis()
  if not P.existe("parti.pris") then
    if not P.existe("parti.txt") or not P.renommer(P.chemin("parti.txt"), P.chemin("parti.pris")) then return end
  end
  if not P.defaire() then return end
  local partis = {}
  for ligne in (P.lire("parti.pris") or ""):gmatch("[^\n]+") do
    local c = P.champs(ligne, "RRPARTI", 4)
    if c then partis[P.empreinte(c[3])] = true end
  end
  local l, change = P.changements(), false
  for _, c in ipairs(l) do
    if c.etat == "retiree" and c.ou ~= "corbeille" and partis[P.empreinte(c.cible)] then c.ou, change = "corbeille", true end
  end
  if not change or P.ecrire_changements(l) then P.retirer("parti.pris") end
end

-- DCSServerBot designe une mission par sa place dans sa copie de la liste : un retrait la decalerait sans qu'il le sache
function P.bot()
  return lfs.attributes(lfs.writedir() .. "Scripts" .. SEP .. "Hooks" .. SEP .. "DCSServerBotGameGui.lua", "mode") ~= nil
end

-- l'instant de lancement de DCS : l'horloge du PC moins le temps ecoule depuis le lancement
function P.instant_lancement()
  return math.floor(os.time() - reel())
end

-- lancement.txt : rend l'instant note (nil a defaut) et ce qui reste a finir (empreinte -> etat)
function P.lancement()
  local note, reste = nil, {}
  for ligne in (P.lire("lancement.txt") or ""):gmatch("[^\n]+") do
    local c = P.champs(ligne, "RRLANCEMENT", 5)
    if c and c[3] == "instant" then note = tonumber(c[4])
    elseif c then reste[P.empreinte(c[4])] = c[3] end
  end
  return note, reste
end

function P.ecrire_lancement(instant, restes)          -- restes : { etat, chemin }
  local t = { row({ "RRLANCEMENT", "1", "instant", tostring(instant), "fin" }) .. "\n" }
  for _, r in ipairs(restes or {}) do t[#t + 1] = row({ "RRLANCEMENT", "1", r[1], clean(r[2]), "fin" }) .. "\n" end
  return (P.ecrire("lancement.txt", concat(t)))
end

-- un geste abouti sur un chemin : il n'y a plus rien a finir pour lui
function P.fini(id)
  local note, reste = P.lancement()
  if not note or not reste[id] then return end
  local garde = {}
  for _, c in ipairs(P.changements()) do
    local chemin = P.chemin_change(c)
    local i = P.empreinte(chemin)
    if i ~= id and reste[i] == c.etat then garde[#garde + 1] = { c.etat, chemin } end
  end
  P.ecrire_lancement(note, garde)
end

-- les missions de serverSettings.lua : empreinte -> chemin ; nil s'il est illisible
function P.fichier_reglages()
  local cfg = P.reglages_serveur()
  if not cfg or type(cfg.missionList) ~= "table" then return nil end
  local r = {}
  for _, f in pairs(cfg.missionList) do
    if type(f) == "string" then r[P.empreinte(f)] = f end
  end
  return r
end

-- DCS a relu serverSettings.lua sans etre relance : sa liste est celle du fichier (par chemins, sans ordre) ; une mission du fichier
-- absente du disque peut y manquer
function P.relue(l, fichier)
  local presents = {}
  for _, f in ipairs(l) do
    local id = P.empreinte(f)
    if not fichier[id] then return false end
    presents[id] = true
  end
  for id, f in pairs(fichier) do
    if not presents[id] and lfs.attributes(f, "mode") == "file" then return false end
  end
  return true
end

-- une fois les changements refaits, a chaque lecture de la liste (celle de missions.txt, aucune de plus) : le dernier geste l'emporte,
-- de qui qu'il vienne. Une ajoutee qui n'y est plus, une retiree qui y revient s'oublient ; avec DCSServerBot, toute retiree.
-- Rien ne s'oublie entre la fin d'une mission et le premier tour de la suivante : DCS a pu relire sa liste entre les deux.
function P.oublier(l)
  if not P.peut_oublier or #l == 0 or not P.defaire() then return end
  local changements = P.changements()
  if #changements == 0 then return end
  local _, reste = P.lancement()
  local presents, bot, garde = {}, P.bot(), {}
  for _, f in ipairs(l) do presents[P.empreinte(f)] = true end
  for _, c in ipairs(changements) do
    local id = P.empreinte(P.chemin_change(c))
    if not (bot and c.etat == "retiree") and (reste[id] == c.etat or (presents[id] == true) == (c.etat == "ajoutee")) then
      garde[#garde + 1] = c
    end
  end
  if #garde < #changements then P.ecrire_changements(garde) end
end

-- au premier tour de chaque mission, si liste.txt porte quelque chose : tout se refait quand DCS a ete relance (instant de lancement
-- different de celui note) ou a relu serverSettings.lua ; sinon seulement ce qui restait a finir. Sans changement, aucun appel a DCS.
function P.refaire()
  if not P.defaire() then return end
  local changements = P.changements()
  if #changements == 0 then P.peut_oublier = true return end
  local l = P.liste_dcs()
  if not l then return end
  local fichier = P.fichier_reglages()
  local note, reste = P.lancement()
  local instant = P.instant_lancement()
  local tout = not note or math.abs(instant - note) > P.ECART_S or (fichier ~= nil and P.relue(l, fichier))
  if not tout and not next(reste) then P.peut_oublier = true return end
  local ajouter, oter = P.net("missionlist_append"), P.net("missionlist_delete")
  local bot = P.bot()
  local garde, manque, oubli = {}, {}, false
  for _, c in ipairs(changements) do
    local chemin = P.chemin_change(c)
    local id = P.empreinte(chemin)
    local oublie = false
    if tout or reste[id] == c.etat then
      if c.etat == "ajoutee" then
        if lfs.attributes(chemin, "mode") ~= "file" or (fichier and fichier[id]) then oublie = true          -- deja dans serverSettings.lua : plus a refaire
        elseif #P.places(l, id) == 0 then
          if ajouter then ajouter(chemin) l = P.liste_dcs() or l end
          if #P.places(l, id) == 0 then manque[#manque + 1] = { c.etat, chemin } end
        end
      elseif bot or (fichier and not fichier[id]) or (c.ou == "corbeille" and P.present(chemin)) then
        oublie = true          -- un fichier remis a sa place : on ne le contredit pas
      elseif #P.places(l, id) > 0 then
        if oter and not P.en_jeu(id, chemin) then          -- la mission en cours se retirera au debut de la suivante
          local places = P.places(l, id)
          for i = #places, 1, -1 do oter(places[i]) end
          l = P.liste_dcs() or l
        end
        if #P.places(l, id) > 0 then manque[#manque + 1] = { c.etat, chemin } end
      end
    end
    if oublie then oubli = true else garde[#garde + 1] = c end
  end
  if oubli and not P.ecrire_changements(garde) then return end
  if P.ecrire_lancement(instant, manque) then P.peut_oublier = true end          -- ecrit apres avoir refait
end

-- un nom de fichier, jamais un chemin : le hook le compose lui-meme dans Missions de son instance
function P.ajouter(nom)
  local ajouter = P.net("missionlist_append")
  local l = ajouter and P.liste_dcs()
  if not l then return "echec", ABSENTE end
  if nom == "" or nom == "." or nom == ".." or nom:find("[/\\:]") then return "refuse", "nom refusé" end
  local chemin = lfs.writedir() .. "Missions" .. SEP .. nom
  if lfs.attributes(chemin, "mode") == "directory" or not P.lisible(chemin) then return "refuse", "mission introuvable" end
  local id = P.empreinte(chemin)
  local fait = P.note_et_joue("ajoutee", nom, "", function()
    if #P.places(l, id) > 0 then return true end          -- deja la : rien a faire, la note reste
    ajouter(chemin)
    local apres = P.liste_dcs()
    return apres ~= nil and #P.places(apres, id) > 0
  end)
  if fait == nil then return "echec", "fichier non écrit" end
  if not fait then return "echec", "DCS n'a pas répondu" end
  return P.fin_ajout(chemin)
end

-- la mission en cours, ou celle qui se charge. Sans mission, le fichier que DCS annonce est celui qu'il charge quand ce n'est pas
-- celui qu'on a vu tourner en dernier. (Un chargement demande par la Ready Room tient pris.txt : aucun autre ordre n'est pris.)
function P.en_jeu(id, chemin)
  local f = P.fichier()
  if not f then return E.mission and P.nom_mission(chemin) == etat_mission() end          -- DCS ne dit pas le fichier : le nom
  return P.empreinte(f) == id          -- hors mission aussi : DCS peut recharger ce fichier
end

-- un identifiant de la liste : l'index se calcule au tour du geste, la liste est relue ensuite
function P.oter(mission)
  if P.bot() then return "refuse", "liste gérée par DCSServerBot" end          -- avant tout geste
  local oter = P.net("missionlist_delete")
  local l = oter and P.liste_dcs()
  if not l then return "echec", ABSENTE end
  local places = P.places(l, mission)
  if #places == 0 then return "refuse", "mission introuvable" end
  local chemin, index = l[places[1]], places[1]
  if P.en_jeu(mission, chemin) then return "refuse", "mission en cours" end
  -- la mission de depart du serveur ne se supprime pas : relance, DCS chercherait un fichier parti
  local cfg = P.reglages_serveur()
  if not cfg or type(cfg.missionList) ~= "table" then return "echec", "réglages du serveur illisibles" end
  local depart = cfg.missionList[tonumber(cfg.listStartIndex) or 1] or cfg.missionList[1]
  if type(depart) == "string" and P.empreinte(depart) == mission then return "refuse", "mission de départ du serveur" end
  local restent = {}
  for _, f in ipairs(l) do
    if P.empreinte(f) ~= mission then restent[f] = (restent[f] or 0) + 1 end
  end
  local fait = P.note_et_joue("retiree", chemin, "reste", function()
    for i = #places, 1, -1 do oter(places[i]) end          -- du dernier au premier : les index d'avant restent justes
    local apres = P.liste_dcs()
    if not apres or #P.places(apres, mission) > 0 then return false end
    for _, f in ipairs(apres) do
      if restent[f] then restent[f] = restent[f] - 1 end
    end
    for _, n in pairs(restent) do
      if n > 0 then return false end
    end
    return true
  end)
  if fait == nil then return "echec", "fichier non écrit" end
  if not fait then return "echec", "DCS n'a pas répondu" end
  return P.fin_retrait(chemin, index)
end

P.GESTES = { ["mission-ajouter"] = P.ajouter, ["mission-retirer"] = P.oter }

-- la fin du preavis (ou l'ordre sans preavis) : tout est verifie de nouveau, l'etape est ecrite AVANT le geste
function P.agir(p)
  if P.ferme() then P.conclure(p, "refuse", FERME) return end
  if not P.meme_mission(p.attendue, p.depuis) then P.conclure(p, "refuse", "la mission a changé") return end
  local v, statut, detail = P.viser(p.type, p.visee)
  if not v then P.conclure(p, statut, detail) return end
  p.etape, p.etape_rt, p.instant = v.etape, fmt("%.3f", reel()), utc()
  p.visee, p.visee_nom = v.visee, v.visee_nom
  if P.remplacer(p) ~= true then return end
  A.geste(p.type)
  local ok, r = pcall(v.faire)
  if ok and r ~= false then return end       -- apres le geste, plus rien n'est ecrit : la mission a pu changer pendant lui
  logw("pilotage : " .. p.type .. " en echec : " .. clean(tostring(r)))
  local q = P.lire_pris()
  if q and q.id == p.id then
    P.conclure(q, "echec", p.etape == "chargement" and "chargement refusé par DCS" or "DCS n'a pas répondu")
  end
end

function P.suivre(p, rt)
  local t = tonumber(p.etape_rt) or rt
  if p.etape == "preavis" then
    if P.ferme() then P.conclure(p, "refuse", FERME) return end
    if not P.meme_mission(p.attendue, p.depuis) then P.conclure(p, "refuse", "la mission a changé") return end
    local reste = (tonumber(p.fin_rt) or rt) - rt
    if reste <= 0 or etat_joueurs() == 0 then P.agir(p) return end
    local total = tonumber(p.preavis) or 0
    if reste <= 10 and total > 10 and p.dit10 == "" then
      p.dit10, p.dit60 = "1", "1"
      if P.remplacer(p) == true then P.annoncer(p, 10) end
    elseif reste <= 60 and total > 60 and p.dit60 == "" then
      p.dit60 = "1"
      if P.remplacer(p) == true then P.annoncer(p, 60) end
    end
  elseif p.etape == "pause" then
    if rt - t < 1 then return end
    local ok, v = lit_pause()
    local voulu = p.type == "mission-pause"
    if ok and (v == true) == voulu then
      P.conclure(p, "fait", voulu and "en pause" or "reprise")
    else
      P.conclure(p, "echec", "DCS n'a pas répondu")
    end
  elseif p.etape == "arret" then
    if rt - t >= P.ARRET_MAX_S then P.conclure(p, "echec", "DCS n'a pas répondu") end
  elseif p.etape == "liste" then          -- un geste sur la liste reste sans resultat : jamais rejoue
    P.conclure(p, "echec", "DCS n'a pas répondu")
  elseif p.etape == "rendre" then
    P.rendre(p)
  end
  -- "chargement" : seul onSimulationStart conclut (la tache rend "chargement trop long")
end

-- K10 : l'annulation, lue a chaque seconde
function P.annulation()
  local c = P.champs(P.lire("annule.txt"), "RRANNULE", 6)
  if not c then return end
  local id, cible = c[3], c[4]
  P.id = id
  local p = P.lire_pris()
  local fait
  if p and p.id == cible and p.etape == "preavis" then
    fait = P.conclure(p, "refuse", "annulé", id)
  else
    fait = P.resultats({ { id, "refuse", "rien à annuler" } })
  end
  if fait then P.retirer("annule.txt") end
  P.id = nil
  if not fait then return cible end      -- annulation pas encore rendue : l'ordre vise ne bouge pas
end

-- l'etape est ecrite AVANT le geste ; les listes sont a jour avant que le resultat paraisse
function P.agir_liste(p)
  p.etape, p.preavis = "liste", "0"
  local ecrit, pose = P.ecrire("pris.txt", P.ligne_pris(p))
  P.retirer("prise.txt")
  if not ecrit then
    if not pose then P.resultats({ { p.id, "echec", "DCS n'a pas répondu" } }) end
    return
  end
  local statut, detail = P.GESTES[p.type](p.visee)
  P.annonces()
  P.conclure(p, statut, detail)
end

function P.prendre(rt)
  local c = P.champs(P.lire("ordre.txt"), "RRORDRE", 12)
  if not c then return end
  local emis = P.secondes(c[5])
  if not emis or P.secondes(utc()) - emis > P.ORDRE_MAX_S then P.retirer("ordre.txt") return end
  if P.existe("pris.txt") then return end
  if not P.renommer(P.chemin("ordre.txt"), P.chemin("prise.txt")) then return end      -- la tache l'a retire
  c = P.champs(P.lire("prise.txt"), "RRORDRE", 12)
  if not c then P.retirer("prise.txt") return end
  local p = { id = c[3], type = c[4], etape = "preavis", instant = utc(), fin_le = "", fin_rt = "", etape_rt = fmt("%.3f", rt),
              visee = c[6], visee_nom = "", attendue = c[7], depuis = c[8], preavis = c[9], dit60 = "", dit10 = "",
              statut = "", detail = "", annuleur = "", texte = coupe(c[11], P.TEXTE_MAX) }
  P.id = p.id
  if P.GESTES[p.type] then P.agir_liste(p) P.id = nil return end
  local v, statut, detail
  if not P.meme_mission(p.attendue, p.depuis) then statut, detail = "refuse", "la mission a changé"
  else v, statut, detail = P.viser(p.type, p.visee) end
  if not v then
    P.resultats({ { p.id, statut, detail } })
    P.retirer("prise.txt")
    P.id = nil
    return
  end
  p.visee, p.visee_nom = v.visee, v.visee_nom
  local s = tonumber(p.preavis) or 0
  local avec = s > 0 and etat_joueurs() ~= 0
  if avec then
    p.fin_rt, p.fin_le = fmt("%.3f", rt + s), os.date("!%Y-%m-%dT%H:%M:%SZ", os.time() + s)
  end
  local ecrit, pose = P.ecrire("pris.txt", P.ligne_pris(p))
  if not ecrit then
    if not pose then P.resultats({ { p.id, "echec", "DCS n'a pas répondu" } }) end      -- pose puis repris : la tache le tient
    P.retirer("prise.txt")
    P.id = nil
    return
  end
  P.retirer("prise.txt")
  if avec then P.annoncer(p, s) else P.agir(p) end
  P.id = nil
end

-- une erreur : l'ordre en cours rend "echec", une ligne a dcs.log, jamais plus
function P.sur(fn, ...)
  local ok, err = pcall(fn, ...)
  if ok then return end
  pcall(function()
    local p = P.lire_pris()
    local id = P.id or (p and p.id)
    P.id = nil
    if not id then return end
    P.retirer("prise.txt")
    if p and p.id == id then P.retirer("pris.txt") end
    P.resultats({ { id, "echec", "DCS n'a pas répondu" } })
  end)
  if not P.panne then
    P.panne = true
    logw("pilotage en erreur : " .. coupe(clean(tostring(err)), 200))
  end
end

-- vie.txt et missions.txt echouent seuls : ni ordre, ni preavis, ni chargement ne sont touches ; une ligne a dcs.log, une fois
function P.annonces()
  for _, ecrire in ipairs({ P.ecrire_vie, P.ecrire_missions }) do
    local ok, r = pcall(ecrire)
    if (not ok or r == false) and not P.muette then
      P.muette = true
      pcall(function() logw("pilotage : vie.txt ou missions.txt non ecrit" .. (ok and "" or " : " .. coupe(clean(tostring(r)), 200))) end)
    end
  end
end

function P.publier(rt)
  if P.vie and rt >= P.vie and rt - P.vie < P.VIE_S then return end
  P.vie = rt
  P.annonces()
end

-- dossier ferme (case decochee) : ni prise, ni annulation ; un preavis est refuse, ce qui est lance se conclut et se rend
function P.ordres(rt)
  local ferme = P.ferme()
  local tenu
  if not ferme then tenu = P.annulation() end
  local p = P.lire_pris()
  if p and p.id ~= tenu then
    P.id = p.id
    P.suivre(p, rt)
    P.id = nil
  end
  if not ferme then P.prendre(rt) end
end

-- liste.txt echoue seul : ni ordre, ni preavis, ni chargement ne sont touches ; une ligne a dcs.log, une fois, sans chemin
function P.sur_liste(fn)
  local ok = pcall(fn)
  if ok or P.muette_liste then return end
  P.muette_liste = true
  logw("pilotage : liste.txt non appliquee")
end

function P.image()
  local rt = reel()
  if P.lu and rt >= P.lu and rt - P.lu < 1 then return end
  P.lu = rt
  -- la mission arretee pour fermer DCS : la fermeture n'attend ni le dossier, ni la case
  if AM.attente and (rt - AM.attente >= AM.SECOURS_S or rt < AM.attente) then AM.sur(AM.quitter) end
  if not P.actif() then
    AM.oublier()
    A.oublier()
    P.vie, P.liste, P.chemins = nil, nil, nil
    if type(os.rename) ~= "function" and not P.inerte and P.dossier_la() then
      P.inerte = true
      logw("pilotage inerte : os.rename absent de cette version de DCS")
    end
    return
  end
  if P.ferme() then
    P.vie, P.liste, P.chemins = nil, nil, nil
    AM.oublier()
  else
    AM.sur(AM.lire, rt)
    P.sur_liste(P.partis)
    -- hors mission, le fichier que DCS annonce change sans prevenir : la liste se republie aussitot
    if not E.mission and P.annonce and (P.fichier() or "") ~= P.annonce then P.vie = nil end
    if P.a_refaire and E.mission then          -- au debut d'une mission, avant tout ordre
      P.a_refaire, P.vie = false, nil
      P.sur_liste(P.refaire)
    end
    P.publier(rt)
  end
  A.sur(rt)          -- avant les ordres : celui du meme tour a le dernier mot
  P.sur(P.ordres, rt)
end

-- K6 : un demarrage de mission conclut un chargement
function P.demarrage()
  P.a_refaire = true
  if not P.actif() then return end
  P.sur(function()
    local p = P.lire_pris()
    if not p then return end
    P.id = p.id
    if p.etape == "chargement" then
      local f = P.fichier()
      local bonne
      if f then bonne = P.empreinte(f) == p.visee else bonne = etat_mission() == p.visee_nom end
      if bonne then
        P.conclure(p, "fait", p.type == "mission-relancer" and "mission relancée" or "mission chargée")
      else
        P.conclure(p, "echec", "chargement refusé par DCS")
      end
    elseif p.etape == "preavis" then
      P.conclure(p, "refuse", "la mission a changé")
    elseif p.etape == "rendre" then
      P.rendre(p)
    else
      P.conclure(p, "echec", "DCS n'a pas répondu")
    end
    P.id = nil
  end)
  P.vie = nil
end

function P.arret()
  if not P.actif() then return end
  P.sur(function()
    local p = P.lire_pris()
    if not p then return end
    P.id = p.id
    if p.etape == "preavis" then
      P.conclure(p, "refuse", "la mission a changé")
    elseif p.etape == "arret" then
      P.conclure(p, "fait", "mission arrêtée")
    end
    P.id = nil
  end)
  if not P.ferme() then P.annonces() end
end

-- K7 : au chargement du noyau au demarrage de DCS (aucune mission vue), un ordre trouve est efface sans etre joue.
-- Le noyau n'ecrit aucune globale : "aucune mission vue" se demande a DCS (ni nom ni fichier de mission). Relu au debut d'une
-- mission, le noyau en voit une, et pris.txt reste. Un chargement en cours peut ne montrer ni l'un ni l'autre : un pris.txt
-- recent a l'etape "chargement" ou "rendre" reste (ces etapes ne rejouent rien).
function P.mission_vue()
  for _, n in ipairs({ "getMissionName", "getMissionFilename" }) do
    local f = P.fonction(n)
    if f then
      local ok, v = pcall(f)
      if ok and type(v) == "string" and v ~= "" then return true end
    end
  end
  return false
end

function P.au_chargement()
  if not P.actif() or P.mission_vue() then return end
  local p, garde = P.lire_pris(), false
  if p and (p.etape == "chargement" or p.etape == "rendre") then
    local t = P.secondes(p.instant)
    garde = t ~= nil and P.secondes(utc()) - t < P.GARDE_S
  end
  for _, n in ipairs({ "ordre.txt", "prise.txt", "pris.tenu", "annule.txt" }) do P.retirer(n) end
  if not garde then P.retirer("pris.txt") end
end

-- ---------------------------------------------------------------- rappels DCS
local agent = {}

function agent.onSimulationStart()
  etat_bascule(true)
  guarded("start", start_mission)
  P.demarrage()
  A.oublier()
  A.charge, A.panne = true, false
end

function agent.onSimulationFrame()
  etat_image()
  P.image()
  if not S or S.off then return end
  guarded("frame", frame)
end

function agent.onSimulationStop()
  P.peut_oublier = false          -- jusqu'au premier tour de la mission suivante
  etat_bascule(false)
  P.arret()
  A.oublier()
  guarded("stop", stop_mission)
  if AM.attente then AM.sur(AM.quitter) end          -- apres la ligne F
end

function agent.onPlayerConnect(id)
  if S and not S.off then guarded("J", on_player, "connexion", id) end
end

function agent.onPlayerChangeSlot(id)
  if S and not S.off then guarded("J", on_player, "slot", id) end
end

function agent.onPlayerDisconnect(id)
  if S and not S.off then guarded("J", on_player, "deconnexion", id) end
end

etat_api()
pcall(P.au_chargement)
etat_bascule(false)     -- au chargement : DCS demarre sans mission (au debut d'une mission, onSimulationStart l'ecrase aussitot)

-- Le noyau n'enregistre rien lui-meme : il rend sa version et sa table de rappels au chargeur.
return { version = RR_VERSION, callbacks = agent }
