-- banc/sim.lua : doublures minimales des API DCS + moteur du banc (Lua 5.1).
-- Trois environnements Lua separes, comme dans DCS :
--   * celui du hook (GUI) : io, lfs, net, DCS, log ;
--   * l'etat « mission » (MS), celui qu'atteint net.dostring_in("mission", ...) : il n'a que a_do_script et les
--     fonctions de base (ni world, ni env, ni trigger : la sonde du 22 octobre l'a montre) ;
--   * l'environnement de script de la mission (ME), assaini (ni io, ni lfs, ni require, ni net, ni DCS, ni log ;
--     os reduit a time/date/clock), ou a_do_script execute le code.
-- Trois variantes de a_do_script, choisies par le profil (sim.pont) :
--   "decale" (defaut, DCS 2.9.30) : rend nil, puis toutes les valeurs du chunk SAUF la derniere ;
--   "direct" (DCS 2.9.13)         : rend les valeurs du chunk telles quelles ;
--   "muet"   (DCS 2.9.15)         : execute le chunk et ne rend rien.
local M = {}
local cur = nil                         -- mission courante : les doublures du hook s'y referent

local function dans_fenetre(f)
  return f ~= nil and cur ~= nil and cur.real >= f[1] and cur.real < f[2]
end

local specs = setmetatable({}, { __mode = "k" })

-- ------------------------------------------------------------------ objets
local function pos_at(s, now)
  local dt = now - (s.t_ref or 0)
  return s.x + (s.vx or 0) * dt, s.y or 0, s.z + (s.vz or 0) * dt
end

local ALL = {}
function ALL.isExist(self)
  local s, now = specs[self], cur.now
  return now >= (s.t0 or 0) and (s.t1 == nil or now < s.t1)
end
function ALL.getPoint(self)
  local s = specs[self]
  cur.reads = cur.reads + 1                       -- compteur de "lectures d'objet"
  cur.last_read_t = cur.now
  if s.fail_point then error("getPoint en panne (doublure)") end
  if not ALL.isExist(self) then error("Object doesn't exist (doublure)") end
  local x, y, z = pos_at(s, cur.now)
  return { x = x, y = y, z = z }
end
function ALL.getPosition(self)
  local s = specs[self]
  local x, y, z = pos_at(s, cur.now)
  local vx, vz = s.vx or 0, s.vz or 0
  local sp = math.sqrt(vx * vx + vz * vz)
  local ux, uz = 1, 0
  if sp > 0 then ux, uz = vx / sp, vz / sp end
  return { p = { x = x, y = y, z = z }, x = { x = ux, y = 0, z = uz }, y = { x = 0, y = 1, z = 0 }, z = { x = -uz, y = 0, z = ux } }
end
function ALL.getVelocity(self)
  local s = specs[self]
  return { x = s.vx or 0, y = 0, z = s.vz or 0 }
end
function ALL.getTypeName(self) return specs[self].typ end
function ALL.getName(self) return specs[self].name end
function ALL.getCoalition(self) return specs[self].coal end
function ALL.getCountry(self) return specs[self].country end
function ALL.getGroup(self) return specs[self].group end
function ALL.getPlayerName(self) return specs[self].player end
function ALL.getID(self) return specs[self].mid end
-- v1.2.0 : Object.Category rendu par getCategory (unite 1, arme 2, statique 3, decor 5) ; spec.cat_error : l'appel leve une erreur
local CATEGORIE = { unit = 1, weapon = 2, static = 3, scenery = 5 }
function ALL.getCategory(self)
  local s = specs[self]
  if s.cat_error then error("getCategory en panne (doublure)") end
  return s.objcat, "sous-categorie"        -- DCS recent : categorie, puis sous-categorie ; l'agent ne garde que la premiere
end
-- desc.category : categorie de l'arme (0 obus, 1 missile, 2 roquette, 3 bombe) ou de l'unite (0 avion, 1 helicoptere...)
-- v0.2.0 : desc.life (vie initiale du type) existe pour toute unite : spec.life0, 1 par defaut ; une arme n'en a pas
function ALL.getDesc(self)
  local s = specs[self]
  local life = nil
  if s.mid then
    life = s.life0 or 1
    if s.sol then cur.desc_life_sol = cur.desc_life_sol + 1 end      -- compteur du banc : getDesc lu sur un vehicule
  end
  return { category = s.ucat or s.wcat, missileCategory = s.mcat, guidance = s.guid, life = life }
end
-- munitions : spec.ammo (liste de { nom, categorie, nombre }) rendue dans l'ordre ; sinon spec.shells (nil = l'unite n'a pas
-- de munitions) : un missile en plus, pour que le filtre par categorie serve
function ALL.getAmmo(self)
  local s = specs[self]
  if s.ammo then
    local r = {}
    for _, a in ipairs(s.ammo) do r[#r + 1] = { desc = { category = a[2], typeName = a[1] }, count = a[3] } end
    return r
  end
  if s.shells == nil then return nil end
  return { { desc = { category = 1, typeName = "AIM-9P" }, count = 2 }, { desc = { category = 0, typeName = "M61" }, count = s.shells } }
end

-- carburant : fuel0 (0.8 par defaut), moins 0.0001 par seconde depuis t_ref si l'unite bouge ; une unite qui n'existe plus ne repond pas
function ALL.getFuel(self)
  local s = specs[self]
  if not ALL.isExist(self) then error("Object doesn't exist (doublure)") end
  local f = s.fuel0 or 0.8
  if (s.vx or 0) ~= 0 or (s.vz or 0) ~= 0 then f = f - 0.0001 * (cur.now - (s.t_ref or 0)) end
  if f < 0 then f = 0 end
  return f
end
-- vie : repondent meme quand l'unite n'existe plus (comme DCS pour un objet qui vient de mourir, a verifier sur le serveur)
-- v0.2.0 : sur le serveur, getLife0() ne repond pas (nil) pour un vehicule au sol (spec.sol) ; les aeronefs gardent le leur
function ALL.getLife0(self)
  local s = specs[self]
  if s.sol then cur.life0_nil_sol = cur.life0_nil_sol + 1; return nil end     -- compteur du banc : nil rendu a l'agent
  return s.life0 or 1
end
function ALL.getLife(self)
  local s = specs[self]
  return s.life or s.life0 or 1
end

local function class(names)
  local c = {}
  for _, n in ipairs(names) do c[n] = ALL[n] end
  c.__index = c
  return c
end
local COMMON = { "isExist", "getPoint", "getPosition", "getVelocity", "getTypeName", "getCoalition", "getCountry" }
local function with(extra)
  local t = {}
  for _, n in ipairs(COMMON) do t[#t + 1] = n end
  for _, n in ipairs(extra) do t[#t + 1] = n end
  return class(t)
end
local CLASS = {
  unit = with({ "getName", "getGroup", "getPlayerName", "getID", "getDesc", "getAmmo", "getFuel", "getLife", "getLife0", "getCategory" }),
  static = with({ "getName", "getCategory" }),
  weapon = with({ "getDesc", "getCategory" }),
  -- v1.2.0 : un objet du decor (arbre, batiment) : ni coalition, ni pays, ni groupe, ni joueur ; une position, un type, un nom
  scenery = class({ "getPoint", "getTypeName", "getName", "getID", "getCategory" }),
}

-- ------------------------------------------------------------------ monde d'une mission
local Sim = {}
Sim.__index = Sim

function Sim:obj(kind, spec)
  self.nid = self.nid + 1
  local base = ({ unit = 16777472, static = 16800000, weapon = 33554432, scenery = 50331648 })[kind]
  local o = { id_ = base + self.nid }
  -- v1.2.0 : spec.reuse = un objet deja cree : le nouvel objet porte le meme id_ (DCS reutilise l'id_ d'un objet detruit)
  if spec.reuse then o.id_ = spec.reuse.id_ end
  specs[o] = spec
  spec.objcat = spec.objcat or CATEGORIE[kind]
  spec.coal = spec.coal or 2
  spec.country = spec.country or 2
  if kind == "unit" then self.nmid = self.nmid + 1; spec.mid = self.nmid end
  return setmetatable(o, CLASS[kind])
end

function Sim:spec(o) return specs[o] end

function Sim:group(name, side, gcat, units)
  local g = { _name = name, _units = units }
  function g.getName(_) return name end
  function g.getUnits(_) return units end
  for _, u in ipairs(units) do specs[u].group = g end
  self.groups[#self.groups + 1] = { side = side, gcat = gcat, obj = g }
  return g
end

function Sim:static(spec)
  local o = self:obj("static", spec)
  self.statics[#self.statics + 1] = { side = spec.coal, obj = o }
  return o
end

function Sim:at(t, fn)
  self.agenda[#self.agenda + 1] = { t = t, fn = fn, n = #self.agenda }
end

-- v1.1.0 : une action au temps REEL (secondes depuis le debut), pour les scenarios ou la mission est en pause
function Sim:at_real(r, fn)
  self.ragenda[#self.ragenda + 1] = { t = r, fn = fn, n = #self.ragenda }
end

function Sim:fire(e)
  e.time = e.time or self.now
  local r0 = self.reads
  if #self.handlers > 0 then self.last_handler_t = self.now end
  for _, h in ipairs(self.handlers) do h:onEvent(e) end
  local d = self.reads - r0
  if d > self.max_event_reads then self.max_event_reads = d end
end

local function pack(...) return { n = select("#", ...), ... } end

local function new_mission_env(sim)
  local ME = {}
  for _, k in ipairs({ "assert", "error", "ipairs", "pairs", "next", "pcall", "xpcall", "select", "setmetatable", "getmetatable",
    "tonumber", "tostring", "type", "unpack", "loadstring", "rawget", "rawset", "rawequal", "string", "table", "math" }) do
    ME[k] = _G[k]
  end
  ME.os = { time = os.time, date = os.date, clock = os.clock }
  ME._G = ME
  ME.env = { mission = sim.mission }
  ME.world = {
    event = {
      S_EVENT_SHOT = 1, S_EVENT_HIT = 2, S_EVENT_TAKEOFF = 3, S_EVENT_LAND = 4, S_EVENT_CRASH = 5, S_EVENT_EJECTION = 6,
      S_EVENT_DEAD = 8, S_EVENT_PILOT_DEAD = 9, S_EVENT_RUNWAY_TAKEOFF = 54,
      S_EVENT_BIRTH = 15, S_EVENT_MARK_ADDED = 25, S_EVENT_PLAYER_ENTER_UNIT = 20, S_EVENT_PLAYER_LEAVE_UNIT = 21,
      S_EVENT_SHOOTING_START = 23, S_EVENT_SHOOTING_END = 24, S_EVENT_KILL = 28, S_EVENT_UNIT_LOST = 30,
    },
    addEventHandler = function(h) sim.handlers[#sim.handlers + 1] = h end,
    removeEventHandler = function(h)
      for i = #sim.handlers, 1, -1 do
        if sim.handlers[i] == h then table.remove(sim.handlers, i) end
      end
    end,
  }
  ME.timer = {
    getTime = function() return sim.now end,
    scheduleFunction = function(f, arg, t)
      sim.timers[#sim.timers + 1] = { f = f, arg = arg, t = t }
      return #sim.timers
    end,
  }
  ME.coalition = {
    getGroups = function(side, gcat)
      local r = {}
      for _, g in ipairs(sim.groups) do
        if g.side == side and g.gcat == gcat then r[#r + 1] = g.obj end
      end
      return r
    end,
    getStaticObjects = function(side)
      local r = {}
      for _, s in ipairs(sim.statics) do
        if s.side == side then r[#r + 1] = s.obj end
      end
      return r
    end,
  }
  ME.coord = {
    LOtoLL = function(v)
      local lat = 42.0 + v.x / 111194.9
      return lat, 41.0 + v.z / (111194.9 * math.cos(math.rad(lat))), v.y
    end,
  }
  -- v1.2.0 : land.getHeight({ x, y }) (le y de land est le z de DCS) : un relief simple et deterministe ;
  -- o.sans_land : pas de `land` dans l'environnement ; o.land_erreur : getHeight leve une erreur
  if not sim.opts.sans_land then
    ME.land = { getHeight = function(v)
      sim.getheight_calls = sim.getheight_calls + 1
      if sim.opts.land_erreur then error("land.getHeight en panne (doublure)") end
      return 100 + 0.002 * v.x + 0.001 * v.y
    end }
  end
  ME.Unit, ME.Group, ME.Weapon, ME.StaticObject = { Category = {} }, { Category = {} }, { Category = {} }, { Category = {} }
  -- v1.2.0 : Object.Category (valeurs de DCS) ; o.sans_object : l'environnement n'a pas Object (profil decor_sans_object)
  if not sim.opts.sans_object then
    ME.Object = { Category = { UNIT = 1, WEAPON = 2, STATIC = 3, BASE = 4, SCENERY = 5, CARGO = 6 } }
  end

  -- l'etat « mission » : a_do_script execute le code dans ME ; rien d'autre de la mission n'y est visible
  local MS = {}
  for _, k in ipairs({ "type", "tostring", "tonumber", "string", "select", "pcall", "ipairs", "pairs", "table", "math" }) do
    MS[k] = _G[k]
  end
  MS.a_do_script = function(src)
    local f, e = loadstring(src, "=a_do_script")
    if not f then error(e, 0) end
    setfenv(f, ME)
    local r = pack(f())
    if sim.pont == "muet" then return end
    if sim.pont == "direct" then return unpack(r, 1, r.n) end
    return nil, unpack(r, 1, r.n - 1)       -- decale : nil en tete, derniere valeur perdue
  end
  return ME, MS
end

function M.new_mission(o)
  local sim = setmetatable({
    now = 0, real = 0, ragenda = {}, reads = 0, max_tick_reads = 0, max_event_reads = 0, max_buf = 0, nid = 0, nmid = 0,
    groups = {}, statics = {}, handlers = {}, timers = {}, agenda = {}, players = {},
    mission_name = o.name or "Mission de test",
    mission = { sortie = "DictKey_sortie_1", theatre = "Caucasus", date = { Day = 15, Month = 6, Year = 1985 }, start_time = 28800,
      weather = {
        wind = { atGround = { speed = 3, dir = 270 }, at2000 = { speed = 10.5, dir = 280 }, at8000 = { speed = 25, dir = 295 } },
        season = { temperature = 18 }, qnh = 760,
        clouds = { base = 1500, thickness = 800, density = 6, preset = "Preset4" }, visibility = { distance = 80000 },
        enable_fog = false, fog = { visibility = 0, thickness = 0 }, enable_dust = false, dust_density = 0, groundTurbulence = 0,
      } },
    duration = o.duration or 3600, opts = o,
    bridge_fail_from = o.bridge_fail_from, stall = o.stall, pont = o.pont or "decale",
    -- compteurs du banc
    last_read_t = 0, last_handler_t = 0, last_bridge_ok_t = 0, pauses_lues = 0, listes_lues = 0, modele_lues = 0, life0_nil_sol = 0, desc_life_sol = 0, getheight_calls = 0,
    parties_reel = {}, releve_calls = 0, releve_max_lines = 0, releve_full = 0, bridge_calls = 0,
  }, Sim)
  sim.ME, sim.MS = new_mission_env(sim)
  return sim
end

-- ------------------------------------------------------------------ doublures du hook
local HE = setmetatable({}, { __index = _G })
HE._G = HE
M.HE = HE
M.cb = nil

-- Horloge CPU deterministe : le hook mesure son temps avec os.clock (champs « ms dans l'agent » et « plus longue
-- relève » des lignes S). Dans le banc ces durees n'ont pas de sens (les doublures sont instantanees) et un os.clock
-- reel rendrait chaque run different du precedent : on la fige pour que deux runs identiques ecrivent des lignes
-- identiques (porte « pont direct »). Les dates reelles (os.date) restent reelles.
HE.os = setmetatable({ clock = function() return 0 end }, { __index = os })
-- v1.11.0 : M.muet_tout : comme dans DCS, un write, un close, un os.rename ou un os.remove reussi ne rend rien (l'effet a lieu)
for _, nom in ipairs({ "rename", "remove" }) do
  local vrai = os[nom]
  HE.os[nom] = function(...)
    local r, e, c = vrai(...)
    if r and M.muet_tout then return end
    return r, e, c
  end
end

HE.DCS = {
  getRealTime = function() return cur.real end,            -- temps reel = temps de mission, sauf pendant une pause (o.pause = { de, a } en temps reel)
  getModelTime = function()
    cur.modele_lues = cur.modele_lues + 1
    if cur.opts.modele_erreur and cur.real >= cur.opts.modele_erreur[1] and cur.real < cur.opts.modele_erreur[2] then
      error("getModelTime en panne (doublure)")
    end
    return cur.now
  end,
  getMissionName = function() return cur.mission_name end,
  getPause = function()
    cur.pauses_lues = cur.pauses_lues + 1
    if cur.opts.pause_erreur and cur.real >= cur.opts.pause_erreur then error("getPause en panne (doublure)") end
    return cur.en_pause == true
  end,
  setUserCallbacks = function(cb) M.cb = cb end,
}
HE.net = {
  dostring_in = function(envname, code)
    if envname ~= "mission" then return "environnement inconnu", false end
    -- panne : tout appel vers la mission leve une erreur, la relève comme l'ordre d'arret
    if cur.bridge_fail_from and cur.now >= cur.bridge_fail_from then
      error("net.dostring_in indisponible (panne simulee)")
    end
    local f, e = loadstring(code, "=dostring_in")
    if not f then return e, false end
    setfenv(f, cur.MS)
    local ok, r = pcall(f)
    if not ok then return tostring(r), false end
    cur.last_bridge_ok_t = cur.now
    cur.bridge_calls = cur.bridge_calls + 1
    r = (r == nil) and "" or tostring(r)              -- DCS rend toujours une chaine : "" pour nil
    if code:find("return RRAGENT.releve(", 1, true) then    -- porte « paquets » : lignes de donnees rendues par appel
      local n = 0
      for l in r:gmatch("[^\n]+") do
        if l:sub(1, 1) ~= "#" then n = n + 1 end
      end
      cur.releve_calls = cur.releve_calls + 1
      if n > cur.releve_max_lines then cur.releve_max_lines = n end
      if n == 1000 then cur.releve_full = cur.releve_full + 1 end
    end
    return r, true
  end,
  get_player_info = function(id) return cur.players[id] end,
  get_player_list = function()
    cur.listes_lues = cur.listes_lues + 1
    if cur.opts.liste_erreur then error("get_player_list en panne (doublure)") end
    local ids = {}
    for id in pairs(cur.players) do ids[#ids + 1] = id end
    table.sort(ids)
    return ids
  end,
}
HE.lfs = {
  writedir = function() return M.outdir .. "/" end,
  mkdir = function(p) os.execute("mkdir -p '" .. p .. "'") return true end,
  -- v1.8.0 : le mode seul ("directory", "file" ou nil), sans lancer de processus (lire un dossier rend EISDIR, 21)
  attributes = function(p)
    if cur and dans_fenetre(cur.opts.dossier_erreur) then error("lfs.attributes en panne (doublure)") end
    local f = io.open(p, "rb")
    if not f then return nil end
    local _, _, code = f:read(1)
    f:close()
    if code == 21 then return "directory" end
    return "file"
  end,
}
-- v1.8.0 : le temps reel de chaque ouverture reussie de etat.txt en ecriture (0 au chargement)
M.etat_ecritures = {}
-- v1.10.0 : le temps reel de chaque tentative d'ouverture de etat.txt et de erreur.txt en ecriture ; les pannes de l'ecriture de
-- l'etat, chacune sur une fenetre { de, a } de temps reel de la mission : ouverture_erreur, ecriture_erreur, fermeture_erreur,
-- erreur_refusee (erreur.txt ne s'ouvre pas non plus) ; M.muet : write et close ne rendent rien
M.etat_tentatives, M.erreur_ecritures, M.muet = {}, {}, false
M.muet_tout = false
-- la poignee d'un fichier ouvert en ecriture quand write et close ne rendent rien ; une erreur injectee reste rendue
local function muette(f, ecriture, fermeture)
  return {
    write = function(_, ...) if ecriture then return ecriture() end f:write(...) end,
    flush = function() f:flush() end,
    close = function() if fermeture then f:close() return fermeture() end f:close() end,
  }
end
M.sim_lues, M.appels_interdits = 0, 0
HE.io = setmetatable({ open = function(p, mode)
  local etat = mode == "wb" and p:find("etat.txt", 1, true) ~= nil
  local erreur = mode == "wb" and p:find("erreur.txt", 1, true) ~= nil
  local quand = string.format("%g", cur and cur.real or 0)
  local o = cur and cur.opts or {}
  if etat then M.etat_tentatives[#M.etat_tentatives + 1] = quand end
  if etat and dans_fenetre(o.ouverture_erreur) then return nil, p .. ": " .. (o.message or "Permission denied (doublure)"), 13 end
  if erreur and dans_fenetre(o.erreur_refusee) then return nil, p .. ": Permission denied (doublure)", 13 end
  local f, e = io.open(p, mode)
  if not f then return f, e end
  if erreur then M.erreur_ecritures[#M.erreur_ecritures + 1] = quand end
  local muet = M.muet_tout and mode ~= nil and mode:find("w") ~= nil
  if not etat then
    if muet then return muette(f) end
    return f, e
  end
  M.etat_ecritures[#M.etat_ecritures + 1] = quand
  local function plein() return nil, o.message or "No space left on device (doublure)", 28 end
  local function casse() return nil, o.message or "Input/output error (doublure)", 5 end
  if M.muet then return muette(f) end
  if dans_fenetre(o.ecriture_erreur) then
    if muet then return muette(f, plein) end
    return { write = plein, close = function() return f:close() end }
  end
  if dans_fenetre(o.fermeture_erreur) then
    if muet then return muette(f, nil, casse) end
    return { write = function(_, s) return f:write(s) end, close = function() f:close() return casse() end }
  end
  if muet then return muette(f) end
  return f, e
end }, { __index = io })

HE.log = {
  INFO = "INFO", WARNING = "WARNING", ERROR = "ERROR",
  write = function(name, level, msg)
    if cur and tostring(msg):find("^%[READYROOM%] partie %d+ %(") then cur.parties_reel[#cur.parties_reel + 1] = string.format("%g", cur.real) end
    local f = io.open(M.outdir .. "/dcs.log", "ab")
    if f then f:write(string.format("%s\t%s\t%s\n", tostring(level), tostring(name), tostring(msg))); f:close() end
  end,
}

-- ------------------------------------------------------------------ moteur
-- v1.1.0 (addendum 2) : le hook posé dans Scripts\Hooks est le CHARGEUR ; il relit, au debut de chaque mission,
-- le noyau et les reglages dans <instance>/Scripts/ReadyRoom/. Le banc pose ces deux fichiers et laisse le chargeur faire.
HE.loadfile = function(p)
  local f, e = loadfile(p)
  if f then setfenv(f, HE) end
  return f, e
end

local function lire_tout(p)
  local f = assert(io.open(p, "rb"))
  local s = f:read("*a")
  f:close()
  return s
end

local function ecrire_tout(p, s)
  local f = assert(io.open(p, "wb"))
  f:write(s)
  f:close()
end

function M.dossier_noyau() return M.outdir .. "/Scripts/ReadyRoom/" end
function M.ecrire_noyau(texte) ecrire_tout(M.dossier_noyau() .. "readyroom_agent_noyau.lua", texte) end
function M.supprimer_noyau() os.remove(M.dossier_noyau() .. "readyroom_agent_noyau.lua") end
function M.lire_noyau_source() return lire_tout(M.noyau_source) end
function M.ecrire_reglages(cfg, brut)
  if brut then ecrire_tout(M.dossier_noyau() .. "readyroom_agent_reglages.lua", brut) return end
  local ks, parts = {}, {}
  for k in pairs(cfg or {}) do ks[#ks + 1] = k end
  table.sort(ks)
  for _, k in ipairs(ks) do
    local v = cfg[k]
    parts[#parts + 1] = string.format("  %s = %s,", k, type(v) == "number" and string.format("%.17g", v) or string.format("%q", tostring(v)))
  end
  ecrire_tout(M.dossier_noyau() .. "readyroom_agent_reglages.lua", "return {\n" .. table.concat(parts, "\n") .. "\n}\n")
end

function M.load_agent(path, outdir, cfg, noyau, avant)
  M.outdir = outdir
  os.execute("mkdir -p '" .. outdir .. "' '" .. outdir .. "/Scripts/ReadyRoom'")
  M.noyau_source = noyau or ((path:match("^(.*)/[^/]*$") or ".") .. "/readyroom_agent_noyau.lua")
  M.ecrire_noyau(lire_tout(M.noyau_source))
  if cfg and next(cfg) then M.ecrire_reglages(cfg) end
  if avant then avant() end
  local f, e = loadfile(path)
  if not f then error(e) end
  setfenv(f, HE)
  f()
  assert(M.cb and M.cb.onSimulationStart, "le chargeur n'a pas enregistre ses rappels")
end

local function run_timers(sim)
  for _, tm in ipairs(sim.timers) do
    if not tm.dead and tm.t <= sim.now + 1e-9 then
      local r0 = sim.reads
      local ok, ret = pcall(tm.f, tm.arg, sim.now)
      local d = sim.reads - r0
      if d > sim.max_tick_reads then sim.max_tick_reads = d end
      if ok and type(ret) == "number" then tm.t = ret else tm.dead = true end
    end
  end
end

function M.run_mission(sim)
  cur = sim
  table.sort(sim.agenda, function(a, b)
    if a.t ~= b.t then return a.t < b.t end
    return a.n < b.n
  end)
  local ai = 1
  local cb = M.cb
  local get_pause = HE.DCS.getPause
  if sim.opts.pause_absent then HE.DCS.getPause = nil end
  -- v1.10.0 : la table Sim de l'API (opts.api = "sim_seul", "les_deux" ou "sim_err") ; absente sinon. M.appels_interdits compte les
  -- appels aux fonctions que l'agent ne doit que nommer (etat\api.txt).
  local api = sim.opts.api
  if api then
    local function interdite() M.appels_interdits = M.appels_interdits + 1 end
    local vraie = get_pause
    HE.Sim = { exitProcess = interdite, getPause = function()
      M.sim_lues = M.sim_lues + 1
      if api == "sim_err" then error("Sim.getPause en panne (doublure)") end
      return cur.en_pause == true
    end }
    if api == "sim_seul" then HE.DCS.getPause = nil end
    if api == "les_deux" then
      HE.DCS.getPause = function() cur.pauses_lues = cur.pauses_lues + 1 return vraie() and false end       -- un DCS.getPause qui mentirait
      HE.net.load_mission, HE.net.send_chat, HE.DCS.exitProcess = interdite, interdite, interdite
    end
  end
  cb.onSimulationStart()
  table.sort(sim.ragenda, function(a, b)
    if a.t ~= b.t then return a.t < b.t end
    return a.n < b.n
  end)
  local ri = 1
  local pause = sim.opts.pause
  local nframes = math.floor(sim.duration * 10 + 0.5)
  local mframes = 0
  for frame = 1, nframes do
    sim.real = frame / 10
    local en_pause = pause and sim.real > pause[1] and sim.real <= pause[2]
    sim.en_pause = en_pause == true
    if not en_pause then
      mframes = mframes + 1
      sim.now = mframes / 10
    end
    while sim.agenda[ai] and sim.agenda[ai].t <= sim.now + 1e-9 do
      sim.agenda[ai].fn(sim)
      ai = ai + 1
    end
    while sim.ragenda[ri] and sim.ragenda[ri].t <= sim.real + 1e-9 do
      sim.ragenda[ri].fn(sim)
      ri = ri + 1
    end
    run_timers(sim)
    local st = sim.stall
    if not (st and sim.now >= st[1] and sim.now < st[2]) then pcall(cb.onSimulationFrame) end
    local RRt = sim.ME.RRAGENT
    if RRt then
      local b = RRt.bufsize()
      if b > sim.max_buf then sim.max_buf = b end
    end
  end
  cb.onSimulationStop()
  HE.DCS.getPause = get_pause
  HE.Sim, HE.net.load_mission, HE.net.send_chat, HE.DCS.exitProcess = nil, nil, nil, nil
  cur = nil
end

return M
