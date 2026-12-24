
-- ============================================================================
-- Noyau (environnement GUI du serveur) : ecrit sur disque, mesure, note les joueurs.
-- ============================================================================
local RR_VERSION = "1.10.0"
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
    cols[#cols + 1] = "fin"
    local f = io.open(etat_dossier() .. SEP .. "api.txt", "wb")
    if not f then return end
    pcall(function() f:write(row(cols) .. "\n") end)
    f:close()
  end)
end

-- ---------------------------------------------------------------- rappels DCS
local agent = {}

function agent.onSimulationStart()
  etat_bascule(true)
  guarded("start", start_mission)
end

function agent.onSimulationFrame()
  etat_image()
  if not S or S.off then return end
  guarded("frame", frame)
end

function agent.onSimulationStop()
  etat_bascule(false)
  guarded("stop", stop_mission)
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
etat_bascule(false)     -- au chargement : DCS demarre sans mission (au debut d'une mission, onSimulationStart l'ecrase aussitot)

-- Le noyau n'enregistre rien lui-meme : il rend sa version et sa table de rappels au chargeur.
return { version = RR_VERSION, callbacks = agent }
