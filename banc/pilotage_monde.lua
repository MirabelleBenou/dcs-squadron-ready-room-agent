-- Le monde du banc du pilotage (1.11.0) : une instance et un DCS de doublures autour du vrai chargeur et du noyau assemble.
-- Troisieme argument vrai : comme dans DCS, write, close, os.rename et os.remove reussis ne rendent rien (l'effet a lieu).
-- require("pilotage_monde")(noyau_src, racine) rend { monde, lire, ecrire, champs, iso, BASE, TAB }. monde(o) :
--   o.dir : le dossier de l'instance (sinon racine/m<n>, vide d'abord) ; o.dossier = false : pas de dossier commande ; o.missions ; o.mission = false ;
--   o.avant(w) : avant le chargement du chargeur ; o.reel : l'horloge est la vraie (os.date du systeme) ; o.depart : l'instant (s) du lancement de
--   ce DCS (getRealTime en repart de 0) ; w.decale : l'horloge du PC avancee de tant de secondes.
return function(noyau_src, racine, muet)
local agent = noyau_src:gsub("readyroom_agent_noyau%.lua$", "readyroom_agent.lua")
local BASE = 1766570000          -- l'instant UTC (s) du temps reel 0
local TAB = "\t"

local function lire(p)
  local f = io.open(p, "rb")
  if not f then return nil end
  local s = f:read("*a")
  f:close()
  return s
end

local function ecrire(p, s)
  local f = assert(io.open(p, "wb"))
  f:write(s)
  f:close()
end

local function champs(l)
  local c = {}
  for x in (l .. TAB):gmatch("([^\t]*)\t") do c[#c + 1] = x end
  return c
end

local function iso(t) return os.date("!%Y-%m-%dT%H:%M:%SZ", BASE + math.floor(t)) end

local M1, M2, M3 = "Alpha.miz", "Bravo Été.miz", "Charlie.miz"
local numero = 0

-- ------------------------------------------------------------------ un monde : une instance, un DCS
local function monde(o)
  o = o or {}
  numero = numero + 1
  local w = { dir = o.dir or (racine .. "/m" .. numero), t = o.depart or 0, lance = o.depart or 0, decale = 0, appels = {}, retires = {}, chat = {}, ecran = {}, joueurs = {}, execute = 0, lignes = {}, file = {} }
  os.execute((o.dir and "" or "rm -rf '" .. w.dir .. "'; ") .. "mkdir -p '" .. w.dir .. "/Scripts/ReadyRoom' '" .. w.dir .. "/Config' '" .. w.dir .. "/miz' '" .. w.dir .. "/Missions' '" .. w.dir .. "/Logs/ReadyRoom'")
  w.cmd = w.dir .. "/Logs/ReadyRoom/commande"
  if o.dossier ~= false and not o.reel then os.execute("mkdir -p '" .. w.cmd .. "'") end
  w.liste = {}
  for _, n in ipairs(o.missions or { M1, M2, M3 }) do
    local p = w.dir .. "/miz/" .. n
    ecrire(p, "miz")
    w.liste[#w.liste + 1] = p
  end
  ecrire(w.dir .. "/Scripts/ReadyRoom/readyroom_agent_noyau.lua", assert(lire(noyau_src)))
  ecrire(w.dir .. "/Scripts/ReadyRoom/readyroom_agent_reglages.lua", "return { MODE = \"eteint\" }\n")
  local reglages = { "cfg = {", "  listStartIndex = 1, name = \"Serveur\", password = \"secret\",", "  missionList = {" }
  for i, p in ipairs(w.liste) do reglages[#reglages + 1] = string.format("    [%d] = %q,", i, p) end
  reglages[#reglages + 1] = "  },"
  reglages[#reglages + 1] = "}"
  w.reglages = table.concat(reglages, "\n") .. "\n"
  ecrire(w.dir .. "/Config/serverSettings.lua", w.reglages)

  local function compte(n) w.appels[n] = (w.appels[n] or 0) + 1 end
  local HE = setmetatable({}, { __index = _G })
  HE._G = HE
  w.HE = HE
  HE.os = o.reel and os or setmetatable({
    clock = function() return 0 end,
    date = function(f, t) return os.date(f, t or (BASE + math.floor(w.t + w.decale + 1e-6))) end,
    time = function(x) if x then return os.time(x) end return BASE + math.floor(w.t + w.decale + 1e-6) end,
  }, { __index = os })
  HE.lfs = {
    writedir = function() return w.dir .. "/" end,
    mkdir = function(p) os.execute("mkdir -p '" .. p .. "'") return true end,
    attributes = function(p)
      local f = io.open(p, "rb")
      if not f then return nil end
      local _, _, code = f:read(1)
      f:close()
      if code == 21 then return "directory" end
      return "file"
    end,
  }
  HE.log = { INFO = "INFO", WARNING = "WARNING", ERROR = "ERROR", write = function(_, _, m) w.lignes[#w.lignes + 1] = tostring(m) end }
  HE.loadfile = function(p)
    local f, e = loadfile(p)
    if f then setfenv(f, HE) end
    return f, e
  end

  local function nom_de(p) return (p:match("[^/\\]*$"):gsub("%.miz$", "")) end
  local DCS = {
    getRealTime = function() return w.t - w.lance end,
    getModelTime = function() return w.t end,
    getMissionName = function() return w.cours and nom_de(w.cours) or "" end,
    getMissionFilename = function() compte("getMissionFilename") return w.cours end,
    getPause = function() compte("getPause") return w.pause == true end,
    setPause = function(v) compte("setPause") if not w.pause_tetue then w.pause = v end end,
    exitProcess = function() compte("exitProcess") if w.a_la_fermeture then w.a_la_fermeture() end end,
    setUserCallbacks = function(cb) w.cb = cb end,
  }
  HE.DCS = DCS
  local ME = { trigger = { action = { outText = function(m, d) w.ecran[#w.ecran + 1] = { t = w.t, m = m, d = d } end } },
               string = string, os = { exit = function() w.execute = w.execute + 1 end } }
  local MS = { type = type, a_do_script = function(src)
    local f = assert(loadstring(src, "=a_do_script"))
    setfenv(f, ME)
    local a, b = f()
    return nil, a, b
  end }
  HE.net = {
    dostring_in = function(_, code)
      compte("dostring_in")
      if w.pont_refuse then return "refuse", false end
      local f = assert(loadstring(code, "=dostring_in"))
      setfenv(f, MS)
      return f(), true
    end,
    get_server_id = function() return 1 end,
    get_player_info = function() return {} end,
    get_player_list = function()
      compte("get_player_list")
      if w.liste_erreur then error("get_player_list en panne (doublure)") end
      local r = { 1 }
      for _, id in ipairs(w.joueurs) do r[#r + 1] = id end
      return r
    end,
    missionlist_get = function()
      compte("missionlist_get")
      local l = {}
      for i, p in ipairs(w.liste) do l[i] = p end
      return { current = 1, missionList = l }
    end,
    missionlist_run = function(i) compte("missionlist_run") w.file[#w.file + 1] = { "charger", w.liste[i] } return true end,
    load_mission = function(p) compte("load_mission") if w.load_faux then return false end w.file[#w.file + 1] = { "charger", p } return true end,
    missionlist_append = function(p)
      compte("missionlist_append")
      if not w.ajout_sourd then w.liste[#w.liste + 1] = p end
      return not w.ajout_sourd
    end,
    missionlist_delete = function(i)
      compte("missionlist_delete")
      w.retires[#w.retires + 1] = i
      if not w.retrait_sourd then table.remove(w.liste, i) end
      if w.retrait_de_trop then table.remove(w.liste) end
      return not w.retrait_sourd
    end,
    stop_game = function() compte("stop_game") if not w.stop_sourd then w.file[#w.file + 1] = { "arreter" } end end,
    start_server = function(cfg)
      compte("start_server")
      w.demarrage_cfg = cfg
      w.file[#w.file + 1] = { "demarrer", cfg.missionList[cfg.listStartIndex] }
      return 0
    end,
    send_chat = function(m) compte("send_chat") w.chat[#w.chat + 1] = { t = w.t, m = m } end,
  }
  function w.id(p)
    local s = p:gsub("/", "\\"):lower()
    local a, b = 5381, 52711
    for i = 1, #s do
      a = (a * 131 + s:byte(i)) % 4294967291
      b = (b * 137 + s:byte(i)) % 4294967279
    end
    return string.format("%04x%04x%04x%04x", math.floor(a / 65536), a % 65536, math.floor(b / 65536), b % 65536)
  end
  if muet then
    local function rien_si_reussi(...) if (...) then return end return ... end
    local vrai = HE.os
    HE.os = setmetatable({ rename = function(a, b) return rien_si_reussi(os.rename(a, b)) end,
                           remove = function(a) return rien_si_reussi(os.remove(a)) end }, { __index = vrai })
    HE.io = setmetatable({ open = function(p, mode)
      local f, e, c = io.open(p, mode)
      if not f or not (mode or ""):find("w") then return f, e, c end
      return { write = function(_, ...) f:write(...) end, flush = function() f:flush() end, close = function() f:close() end }
    end }, { __index = io })
  end
  function w.regle(r)          -- regle.txt comme la tache la pose (1.12.0)
    ecrire(w.cmd .. "/regle.tmp", "RRREGLE" .. TAB .. "1" .. TAB .. r .. TAB .. "fin\n")
    os.rename(w.cmd .. "/regle.tmp", w.cmd .. "/regle.txt")
  end
  if o.avant then o.avant(w) end

  local f = assert(loadfile(agent))
  setfenv(f, HE)
  f()

  -- la mission courante demarre (rappels dans l'ordre de DCS)
  function w.demarrer(p)
    w.cours, w.pause, w.depuis = p, false, iso(w.t)
    w.cb.onSimulationStart()
  end
  function w.arreter()
    w.cb.onSimulationStop()
    w.cours, w.pause, w.depuis = nil, false, iso(w.t)
  end
  -- les effets des gestes du hook arrivent a l'image suivante
  function w.effets()
    local f_ = w.file
    w.file = {}
    for _, e in ipairs(f_) do
      if e[1] == "arreter" then w.arreter()
      elseif not w.chargement_perdu then
        if e[1] == "charger" and w.cours then w.cb.onSimulationStop() end
        w.demarrer(w.autre or e[2])
      end
    end
  end
  function w.passer(s)
    for _ = 1, math.floor(s * 10 + 0.5) do
      w.t = w.t + 0.1
      if not w.retenir then w.effets() end
      w.cb.onSimulationFrame()
    end
  end
  function w.relire_noyau()          -- le chargeur relit le noyau comme a un debut de mission
    w.cb.onSimulationStart()
  end
  function w.ordre(t)
    local attendue = t.attendue
    if attendue == nil then attendue = w.cours and nom_de(w.cours) or "" end
    local depuis = t.depuis
    if depuis == nil then depuis = w.cours and w.depuis or "" end
    local l = table.concat({ "RRORDRE", "1", t.id, t.type, t.emis or iso(w.t), t.mission or "", attendue, depuis, tostring(t.preavis or 0), t.annule or "", t.texte or "", "fin" }, TAB) .. "\n"
    ecrire(w.cmd .. "/ordre.tmp", l)
    os.rename(w.cmd .. "/ordre.tmp", w.cmd .. "/ordre.txt")
  end
  function w.annuler(id, cible)
    ecrire(w.cmd .. "/annule.txt", table.concat({ "RRANNULE", "1", id, cible, iso(w.t), "fin" }, TAB) .. "\n")
  end
  function w.resultats()
    local r = {}
    for l in (lire(w.cmd .. "/resultat.txt") or ""):gmatch("[^\n]+") do
      local c = champs(l)
      if c[1] == "RRRESULTAT" and c[6] == "fin" then r[#r + 1] = { c[3], c[4], c[5] } end
    end
    return r
  end
  function w.dit()
    local s = {}
    for _, r in ipairs(w.resultats()) do s[#s + 1] = table.concat(r, " ") end
    return table.concat(s, " ; ")
  end
  function w.existe(n) return lire(w.cmd .. "/" .. n) ~= nil end
  function w.gestes()
    local n = 0
    for _, k in ipairs({ "missionlist_run", "load_mission", "stop_game", "start_server", "setPause" }) do n = n + (w.appels[k] or 0) end
    return n
  end
  function w.erreurs()
    local n = 0
    for _, l in ipairs(w.lignes) do if l:find("pilotage", 1, true) then n = n + 1 end end
    return n
  end
  if o.mission ~= false then
    w.demarrer(w.liste[1])
    w.passer(2)
  end
  return w
end

return { monde = monde, lire = lire, ecrire = ecrire, champs = champs, iso = iso, BASE = BASE, TAB = TAB }
end
