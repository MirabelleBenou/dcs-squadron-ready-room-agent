-- Collecteur Ready Room v1.11.0 : environnement de script de la mission.
-- Injecte par le hook via net.dostring_in("mission", "return (...)(a_do_script(...))").
-- Seules des chaines (et un 0 de bourrage en fin de chunk) traversent a_do_script : jamais une table.
-- Ce code ne doit contenir aucun crochet fermant suivi de 4 ou 5 signes egal (verifie a la construction).
if RRAGENT then return RRAGENT.meta(), 0 end

local CFG = RRAGENT_CFG
local VERSION = "1.11.0"
local floor, ceil, sqrt, atan2, abs, max, min = math.floor, math.ceil, math.sqrt, math.atan2, math.abs, math.max, math.min
local fmt, concat = string.format, table.concat
local pcall, tostring, type, pairs, ipairs = pcall, tostring, type, pairs, ipairs

local GROUPS_PER_TICK = 16      -- groupes developpes par tour (reconstitution des listes)
local REFRESH_S = 30            -- s entre deux reconstitutions des listes
local STATIC_MAX_PER_TICK = 8   -- statiques lus par tour au plus
local GARDE_FOU_S = 600         -- s de mission sans relève : le collecteur s'arrete de lui-meme
local SIDES = { 1, 2, 0 }       -- rouge, bleu, neutre (valeurs DCS de coalition.side)

RRAGENT = { version = VERSION }

-- ---------------------------------------------------------------- etat
local buf, bh, bt = {}, 1, 0    -- tampon de lignes, tete et queue
local limit = CFG.TAMPON_MAX
local dropped = 0               -- relevés P jetes faute de place
local seen = {}                 -- id_ -> enregistrement
local ntracked = 0
local warns, warned = {}, {}
local asleep = nil              -- cause d'arret du collecteur (rendue dans l'en-tete de chaque relève)
local stopped = false           -- gestionnaire d'evenements retire, minuteur arrete
local last_poll = timer.getTime()   -- derniere fois que le hook a parle (injection ou relève)
local fails = 0                 -- echecs consecutifs du tour de minuteur
local wlist = {}                -- armes suivies
local adeb, afin = {}, {}       -- id_ -> true : un aeronef dont la ligne A `debut` (resp. `fin`) est deja ecrite, pour sa vie en cours
local dseen = {}                -- id_ -> true : un objet du decor dont la ligne O `decor` est ecrite dans la partie en cours (jamais suivi, jamais dans `seen`)
local ndecor = 0                -- lignes O `decor` ecrites dans la partie en cours
local decor_full = false        -- DECOR_MAX atteint dans la partie en cours : plus aucune nouvelle O `decor` jusqu'a la partie suivante
local npart = 1                 -- numero de la partie en cours, du point de vue du collecteur (la reprise le fait avancer)
local P = {   -- acc demarre a ~1 : la premiere visite d'une liste a lieu des son premier tour
  air = { list = {}, cur = 1, acc = 0.999999, cadence = CFG.CADENCE_AIR },
  sol = { list = {}, cur = 1, acc = 0.999999, cadence = CFG.CADENCE_SOL },
  mer = { list = {}, cur = 1, acc = 0.999999, cadence = CFG.CADENCE_MER },
}
local ST = {}                   -- lecture unique des objets statiques
local rb = { on = false, gen = 0, next_t = 0 }
local handler = {}              -- gestionnaire d'evenements (defini plus bas)

-- ---------------------------------------------------------------- utilitaires
local function clean(s)
  if s == nil then return "" end
  s = tostring(s)
  s = s:gsub("[\t\r\n]", " ")
  return s
end

local function f3(v) return fmt("%.3f", v) end
local function int(v) return fmt("%d", floor(v + 0.5)) end
local function dnum(v) if type(v) == "number" then return int(v) end return "" end

local function warn(key, msg)
  if warned[key] or #warns >= 50 then return end
  warned[key] = true
  warns[#warns + 1] = clean(msg)
end

-- appel de methode protege, sans argument : rend la valeur ou nil
local function m(obj, name)
  local ok, v = pcall(function() return obj[name](obj) end)
  if ok then return v end
  return nil
end

-- identifiant interne id_ ; repli getID prefixe "u" (a verifier sur le serveur)
local function oid(obj)
  local ok, v = pcall(function() return obj.id_ end)
  if ok and v ~= nil then
    if type(v) == "number" then return fmt("%.0f", v) end
    return tostring(v)
  end
  local mid = m(obj, "getID")
  if mid ~= nil then return "u" .. tostring(mid) end
  return nil
end

local function row(t) return concat(t, "\t") end

-- tampon : on jette les plus vieux P au-dela de la limite, jamais les E, O, D, M, A
local function compact()
  local n = bt - bh + 1
  local drop = n - floor(CFG.TAMPON_MAX * 0.9)
  local out, k = {}, 0
  for i = bh, bt do
    local l = buf[i]
    if drop > 0 and l:byte(1) == 80 then   -- 'P'
      drop = drop - 1
      dropped = dropped + 1
    else
      k = k + 1
      out[k] = l
    end
  end
  buf, bh, bt = out, 1, k
  -- Si seules des lignes protegees (E, O, D, M, A) restent au-dela de la cible, on releve la limite de 64 lignes
  -- pour ne pas recompacter a chaque ligne ; sinon la limite reste TAMPON_MAX.
  if k > floor(CFG.TAMPON_MAX * 0.9) then limit = max(CFG.TAMPON_MAX, k + 64) else limit = CFG.TAMPON_MAX end
end

local function push(l)
  bt = bt + 1
  buf[bt] = l
  if bt - bh + 1 > limit then compact() end
end

-- ---------------------------------------------------------------- etat des appareils (lignes A, M, champs de degats)
local function finite(v) return type(v) == "number" and v == v and v ~= math.huge and v ~= -math.huge end

-- nombre rendu par une methode sans argument, sous pcall, au format %g ; vide si l'appel echoue ou ne rend pas un nombre
local function gnum(obj, name)
  local v = m(obj, name)
  if finite(v) then return fmt("%g", v) end
  return ""
end

-- emport : les entrees de getAmmo() dans leur ordre, "<desc.typeName>=<count>" separees par ";" ;
-- vide si getAmmo ne rend pas une table ; une entree sans nom ou sans nombre entier est sautee
local function emport(u)
  local ok, ammo = pcall(function() return u:getAmmo() end)
  if not ok or type(ammo) ~= "table" then return "" end
  local out, n = {}, 0
  for _, a in ipairs(ammo) do
    local d = type(a) == "table" and a.desc or nil
    local name = type(d) == "table" and d.typeName or nil
    local cnt = type(a) == "table" and a.count or nil
    if type(name) == "string" and name ~= "" and finite(cnt) and cnt == floor(cnt) then
      n = n + 1
      out[n] = name:gsub("[;=\t\r\n]", "_") .. "=" .. fmt("%d", cnt)
    end
  end
  return concat(out, ";")
end

-- "avion", "helico" ou nil. Categorie d'unite desc.category (0, 1) ; a defaut (objet qui ne repond plus), un objet deja
-- annonce comme avion ou helico.
local function aircraft_of(u, id)
  local d = m(u, "getDesc")
  local c = type(d) == "table" and d.category or nil
  if c == 0 then return "avion" end
  if c == 1 then return "helico" end
  if c == nil then
    local rec = id and seen[id]
    if rec and rec.announced and (rec.cat == "avion" or rec.cat == "helico") then return rec.cat end
  end
  return nil
end

-- ligne A : carburant (getFuel, 3 decimales) et emport. Rien si getFuel ne rend pas un nombre.
local function write_A(id, moment, obj, t)
  local fuel = m(obj, "getFuel")
  if not finite(fuel) then return end
  if fuel < 0 then fuel = 0 end
  push(row({ "A", f3(t), id, moment, f3(fuel), emport(obj) }))
end

-- ---------------------------------------------------------------- arret
-- Retire le gestionnaire d'evenements ; le minuteur ne se reprogramme plus (voir tick). `free` libere aussi le
-- tampon et les listes : c'est le cas de l'ordre du hook et du garde-fou, quand plus personne ne viendra relever.
local function shutdown(cause, free)
  if stopped then return end
  stopped = true
  asleep = asleep or cause
  pcall(world.removeEventHandler, handler)
  if free then
    buf, bh, bt = {}, 1, 0
    seen, wlist, warns = {}, {}, {}
    adeb, afin = {}, {}
    dseen = {}
    for _, p in pairs(P) do p.list = {} end
    rb.on, rb.fresh = false, nil
    ST.q = nil
  end
end

-- ---------------------------------------------------------------- lecture d'un objet
local function pos3(obj)
  local ok, p = pcall(function() return obj:getPoint() end)
  if ok and type(p) == "table" and p.x and p.z then return p.x, p.z, p.y or 0 end
  return nil, nil, nil, p
end

local seqn = 0   -- ordre d'annonce des objets : une partie neuve les redit dans le meme ordre

-- la ligne O d'un objet (annonce ; rec.announced est pose par l'appelant)
local function push_o(rec, t)
  local o = rec.obj
  local ply = ""
  if rec.cat == "avion" or rec.cat == "helico" or rec.cat == "sol" then ply = clean(m(o, "getPlayerName")) end
  local wc, wm, wg = "", "", ""     -- armes : categorie, categorie de missile, guidage (desc.*) ; vides sinon
  if rec.wd then wc, wm, wg = rec.wd[1], rec.wd[2], rec.wd[3] end
  if not rec.seq then
    seqn = seqn + 1
    rec.seq = seqn
  end
  push(row({ "O", f3(t), rec.id, clean(m(o, "getID")), rec.cat, clean(m(o, "getTypeName")), clean(m(o, "getName")),
    clean(m(o, "getCoalition")), clean(m(o, "getCountry")), clean(rec.grp), ply, wc, wm, wg }))
end

local function describe(rec, t)
  local o = rec.obj
  push_o(rec, t)
  rec.announced = true
  ntracked = ntracked + 1
  if (rec.cat == "avion" or rec.cat == "helico") and not adeb[rec.id] then   -- A debut, juste apres l'O, au meme t
    adeb[rec.id] = true
    local okA, errA = pcall(write_A, rec.id, "debut", o, t)
    if not okA then warn("A" .. clean(tostring(errA)):sub(1, 60), "[READYROOM] ligne A en erreur : " .. tostring(errA)) end
  end
end

-- 9e colonne de P (v6), agl : hauteur au-dessus du sol en m, entier (meme arrondi que alt), alt - land.getHeight au point du releve ;
-- avions, helicopteres et armes suivies (depuis 1.6.0), vide pour tout autre objet, ou si land.getHeight manque, echoue ou ne rend pas un nombre fini.
-- Appelee a l'ecriture du releve seulement (jamais pour un releve a l'arret qui ne sera pas ecrit).
local function agl_of(avec, x, z, alt)
  if not avec then return "" end
  local ok, h = pcall(function() return land.getHeight({ x = x, y = z }) end)
  if ok and finite(h) then return int(alt - h) end
  return ""
end

-- la ligne P : base (7 champs) + agl
local function p_line(base, avec, x, z, alt)
  return base .. "\t" .. agl_of(avec, x, z, alt)
end

-- rend "gone", "err", "still" ou "ok"
local function read(rec, t, always)
  local obj = rec.obj
  local okx, ex = pcall(function() return obj:isExist() end)
  if okx and ex == false then return "gone" end
  local x, z, alt, err = pos3(obj)
  if not x then
    warn("u" .. rec.id, "[READYROOM] lecture en erreur, objet saute : id_=" .. rec.id .. " " .. tostring(err))
    return "err"
  end
  local cap, spd = nil, ""
  local okp, pm = pcall(function() return obj:getPosition() end)
  if okp and type(pm) == "table" and type(pm.x) == "table" and pm.x.x and pm.x.z then
    cap = floor(atan2(pm.x.z, pm.x.x) * 180 / math.pi + 0.5) % 360
  end
  local okv, v = pcall(function() return obj:getVelocity() end)
  if okv and type(v) == "table" and v.x then
    spd = fmt("%.1f", sqrt(v.x * v.x + (v.y or 0) ^ 2 + (v.z or 0) ^ 2))
  end
  local air = (rec.cat == "avion" or rec.cat == "helico")   -- aeronef : la decision « immobile » ne concerne que lui
  local avec = air or rec.cat == "arme"                     -- releve avec agl : aeronef ou arme suivie
  local line = row({ "P", f3(t), rec.id, int(x), int(z), int(alt), cap and fmt("%d", cap) or "", spd })   -- sans agl : ajoute a l'ecriture
  if not always and rec.lx then
    local dx, dz = x - rec.lx, z - rec.lz
    local dc = 0
    if cap and rec.lc then
      dc = abs(cap - rec.lc)
      if dc > 180 then dc = 360 - dc end
    end
    local dist = sqrt(dx * dx + dz * dz)
    if air then
      -- aeronef : immobile quand position, altitude et cap tiennent dans les seuils du dernier P ecrit
      local da = rec.la and abs(alt - rec.la) or 0
      if dist <= CFG.SEUIL_AIR_M and da <= CFG.SEUIL_AIR_M and dc <= CFG.SEUIL_AIR_CAP then
        if rec.wt and t - rec.wt < CFG.GARDE_AIR_S then
          rec.pend = { line, x, z, alt }      -- dernier releve immobile non ecrit (son agl se calcule a son ecriture, de son propre point)
          return "still"
        end
        -- releve de garde : il s'ecrit et devient le dernier P ecrit
      elseif rec.pend then
        push(p_line(rec.pend[1], avec, rec.pend[2], rec.pend[3], rec.pend[4]))   -- l'aeronef repart : son dernier releve a l'arret d'abord
      end
    elseif dist <= CFG.SEUIL_M and dc <= CFG.SEUIL_CAP then
      return "still"
    end
  end
  rec.pend = nil
  if not rec.announced then describe(rec, t) end
  rec.lx, rec.lz, rec.la = x, z, alt
  if cap then rec.lc = cap end
  rec.wt = t
  push(p_line(line, avec, x, z, alt))
  return "ok"
end

local function visit(rec, t, always)
  if rec.wt == t then return end   -- deja releve a cet instant (naissance, puis tour du minuteur) : pas de P double
  local r = read(rec, t, always)
  if r == "gone" then
    rec.dead = true
    if rec.announced then
      push(row({ "D", f3(t), rec.id }))
      ntracked = ntracked - 1
    end
    -- l'objet est mort : son id_ peut renaitre sous un objet neuf (DCS le reutilise parfois). Tout sauf un statique (lu une seule
    -- fois, jamais suivi) libere son entree de `seen`, et pour un aeronef les marques de ses lignes A : la naissance suivante
    -- sous cet id_ est un objet neuf (O, P, A debut puis fin, D). Une arme etait deja liberee ainsi.
    if rec.cat ~= "statique" and seen[rec.id] == rec then
      seen[rec.id] = nil
      adeb[rec.id], afin[rec.id] = nil, nil
    end
  end
end

-- ---------------------------------------------------------------- listes, par tranches
local COMBOS = {}   -- (categorie de groupe, camp) ; l'air d'abord
for _, spec in ipairs({ { 0, "air", "avion" }, { 1, "air", "helico" }, { 2, "sol", "sol" }, { 3, "mer", "mer" } }) do
  for _, side in ipairs(SIDES) do
    COMBOS[#COMBOS + 1] = { side = side, gcat = spec[1], pool = spec[2], label = spec[3] }
  end
end

do  -- le dernier combo de chaque liste declenche l'echange de cette liste, sans attendre les autres
  local lastof = {}
  for i, c in ipairs(COMBOS) do lastof[c.pool] = i end
  for _, i in pairs(lastof) do COMBOS[i].last = true end
end

local function swap_pool(name)
  local p, l = P[name], rb.fresh[name]
  for _, old in ipairs(p.list) do      -- objets plus listes : une derniere visite dira s'ils existent encore
    if not old.dead and old.gen ~= rb.gen then l[#l + 1] = old end
  end
  p.list = l
  if p.cur > #l then p.cur = 1 end
end

local function expand(group, c, fresh)
  local units = group and m(group, "getUnits")
  if type(units) ~= "table" then return end
  local gname
  for _, u in ipairs(units) do
    local id = oid(u)
    if id then
      local rec = seen[id]
      if not rec then
        -- un objet mort libere son entree de `seen` (l'id_ peut renaitre) : un objet encore liste qui n'existe plus ne doit pas en
        -- recreer une a chaque reconstitution
        local okx, ex = pcall(function() return u:isExist() end)
        if not (okx and ex == false) then
          gname = gname or m(group, "getName")
          rec = { obj = u, id = id, cat = c.label, grp = gname }
          seen[id] = rec
        end
      end
      if rec and not rec.dead then
        rec.gen = rb.gen
        fresh[#fresh + 1] = rec
      end
    end
  end
end

local function rebuild_step(t)
  if not rb.on then
    if t < rb.next_t then return end
    rb.on, rb.ci, rb.groups, rb.gi = true, 1, nil, 1
    rb.gen = rb.gen + 1
    rb.fresh = { air = {}, sol = {}, mer = {} }
  end
  local budget = GROUPS_PER_TICK
  while budget > 0 and rb.ci <= #COMBOS do
    local c = COMBOS[rb.ci]
    if not rb.groups then
      local ok, gl = pcall(coalition.getGroups, c.side, c.gcat)
      if not ok or type(gl) ~= "table" then
        warn("gg" .. c.side .. "_" .. c.gcat, "[READYROOM] coalition.getGroups(" .. c.side .. "," .. c.gcat .. ") en erreur : " .. tostring(gl))
        gl = {}
      end
      rb.groups, rb.gi = gl, 1
      budget = budget - 1
    elseif rb.gi > #rb.groups then
      rb.groups = nil
      rb.ci = rb.ci + 1
      if c.last then swap_pool(c.pool) end
    else
      expand(rb.groups[rb.gi], c, rb.fresh[c.pool])
      rb.gi = rb.gi + 1
      budget = budget - 1
    end
  end
  if rb.ci > #COMBOS then
    rb.on, rb.next_t, rb.fresh = false, t + REFRESH_S, nil
  end
end

-- une tranche : chaque objet est visite une fois toutes les `cadence` secondes
local function pool_step(p, t, always)
  local list = p.list
  local n = #list
  if n == 0 then return end
  p.acc = p.acc + n / p.cadence
  local k = floor(p.acc + 1e-9)
  p.acc = p.acc - k
  if k > n then k = n end
  local guard = 0
  while k > 0 and guard < 2 * n do
    guard = guard + 1
    if p.cur > #list then p.cur = 1 end
    local rec = list[p.cur]
    p.cur = p.cur + 1
    if not rec.dead then
      k = k - 1
      visit(rec, t, always)
    end
  end
end

local function statics_step(t)
  if ST.done then return end
  if not ST.q then
    ST.q = {}
    for _, side in ipairs(SIDES) do
      local ok, l = pcall(coalition.getStaticObjects, side)
      if ok and type(l) == "table" then
        for _, o in ipairs(l) do ST.q[#ST.q + 1] = o end
      end
    end
    ST.qi = 1
    ST.per = min(STATIC_MAX_PER_TICK, max(1, ceil(#ST.q / 30)))
  end
  local k = ST.per
  while k > 0 and ST.qi <= #ST.q do
    local o = ST.q[ST.qi]
    ST.qi = ST.qi + 1
    k = k - 1
    local id = oid(o)
    if id and not seen[id] then
      local rec = { obj = o, id = id, cat = "statique", grp = "" }
      seen[id] = rec
      visit(rec, t, true)
      rec.dead = true    -- lu une seule fois, plus suivi ensuite
    end
  end
  if ST.qi > #ST.q then ST.done, ST.q = true, nil end
end

local function weapons_step(t)
  local keep = {}
  for _, rec in ipairs(wlist) do
    if not rec.lt or t - rec.lt >= CFG.CADENCE_ARME - 0.001 then
      rec.lt = t
      visit(rec, t, true)
    end
    if not rec.dead then keep[#keep + 1] = rec end
  end
  wlist = keep
end

-- ---------------------------------------------------------------- minuteur
local function tick_body(t)
  rebuild_step(t)
  pool_step(P.air, t, false)
  pool_step(P.sol, t, false)
  pool_step(P.mer, t, false)
  statics_step(t)
  weapons_step(t)
end

-- Un tour par seconde de mission, dans les deux modes : en mode `evenements` il ne fait que le garde-fou.
-- Garde-fou : le hook peut etre en panne au point de ne plus rien envoyer, pas meme l'ordre d'arret. Sans relève ni
-- injection depuis GARDE_FOU_S s de mission, le collecteur s'arrete de lui-meme.
local function tick(_, time)
  if stopped then return nil end
  if time - last_poll >= GARDE_FOU_S then
    shutdown("collecteur:garde-fou:aucune releve depuis " .. GARDE_FOU_S .. " s de mission", true)
    return nil
  end
  if CFG.MODE == "complet" then
    local ok, err = pcall(tick_body, time)
    if ok then
      fails = 0
    else
      fails = fails + 1
      warn("tick" .. fails, "[READYROOM] tour du collecteur en erreur (" .. fails .. "/5) : " .. tostring(err))
      if fails >= 5 then
        shutdown("collecteur:tour:" .. clean(tostring(err)):sub(1, 100), false)   -- le tampon reste relevable
        return nil
      end
    end
  end
  return time + 1
end

-- ---------------------------------------------------------------- evenements
local names = {}
for k, v in pairs(world.event) do names[v] = k end
local SHOT = world.event.S_EVENT_SHOT
local BIRTH = world.event.S_EVENT_BIRTH
local SHOOTING_START = world.event.S_EVENT_SHOOTING_START
local SHOOTING_END = world.event.S_EVENT_SHOOTING_END
local HIT = world.event.S_EVENT_HIT
local TAKEOFF = world.event.S_EVENT_TAKEOFF     -- jamais S_EVENT_RUNWAY_TAKEOFF, qui le double
local LAND = world.event.S_EVENT_LAND
local FIN = {}      -- evenements qui ferment la vie d'un aeronef (ligne A fin, la premiere seulement)
for _, nm in ipairs({ "S_EVENT_PLAYER_LEAVE_UNIT", "S_EVENT_EJECTION", "S_EVENT_PILOT_DEAD", "S_EVENT_CRASH", "S_EVENT_DEAD",
  "S_EVENT_UNIT_LOST" }) do
  local v = world.event[nm]
  if v ~= nil then FIN[v] = true end
end

local function track_weapon(w, t)
  local d = m(w, "getDesc")
  local c = type(d) == "table" and d.category or nil
  if c ~= 1 and c ~= 2 and c ~= 3 then return end   -- missile, roquette, bombe ; jamais les obus
  if #wlist >= CFG.ARMES_MAX then return end
  local id = oid(w)
  if not id or seen[id] then return end
  local rec = { obj = w, id = id, cat = "arme", grp = "" }
  rec.wd = { dnum(d.category), dnum(d.missileCategory), dnum(d.guidance) }
  seen[id] = rec
  wlist[#wlist + 1] = rec
  rec.lt = t
  visit(rec, t, true)
end

-- Naissance d'un avion ou d'un helicoptere : on le suit tout de suite (son O, son premier P a l'evenement meme),
-- sans attendre la reconstitution des listes. Elle ne le doublera pas : il est deja dans `seen`.
local function track_aircraft(u, t)
  local d = m(u, "getDesc")
  local c = type(d) == "table" and d.category or nil
  local label = (c == 0 and "avion") or (c == 1 and "helico") or nil
  if not label then return end
  local id = oid(u)
  if not id or seen[id] then return end
  local g = m(u, "getGroup")
  local rec = { obj = u, id = id, cat = label, grp = g and m(g, "getName") or "" }
  seen[id] = rec
  P.air.list[#P.air.list + 1] = rec
  visit(rec, t, true)
end

-- nombre d'obus restant a l'unite : somme des count des entrees de getAmmo dont desc.category vaut 0 (obus) ;
-- vide si l'appel echoue ou si l'unite n'a pas d'obus
local function shells_left(u)
  local ok, ammo = pcall(function() return u:getAmmo() end)
  if not ok or type(ammo) ~= "table" then return "" end
  local n, found = 0, false
  for _, a in ipairs(ammo) do
    local d = type(a) == "table" and a.desc or nil
    if type(d) == "table" and d.category == 0 and type(a.count) == "number" then
      n = n + a.count
      found = true
    end
  end
  if not found then return "" end
  return int(n)
end

-- Objet du decor (arbre, batiment, mur...) rencontre dans un evenement : sa ligne O `decor`, une fois par objet et par partie, juste
-- avant la ligne E, au meme t. Jamais suivi : ni P, ni D, ni A, ni `seen`, ni le compte des objets suivis. Le decor est l'objet
-- dont getCategory() (premiere valeur rendue) vaut Object.Category.SCENERY ; tout sous pcall : si Object.Category, SCENERY ou
-- getCategory manque ou echoue, l'objet n'est pas du decor et rien ne change. Mode `complet` seulement (l'appelant).
local function scenery_value()
  local ok, v = pcall(function() return Object.Category.SCENERY end)
  if ok then return v end
  return nil
end

local function decor_O(obj, id, t)
  if decor_full or not obj or not id or id == "" or seen[id] or dseen[id] then return end
  local scenery = scenery_value()
  if scenery == nil then return end
  local okc, cat = pcall(function() return obj:getCategory() end)
  if not okc or cat ~= scenery then return end
  local cap = CFG.DECOR_MAX or 2000
  if ndecor >= cap then
    decor_full = true
    warn("decor_max" .. npart, "[READYROOM] DECOR_MAX (" .. tostring(cap) .. ") atteint : plus de nouvelle ligne O decor pour cette partie, les evenements continuent")
    return
  end
  dseen[id] = true
  ndecor = ndecor + 1
  push(row({ "O", f3(t), id, clean(m(obj, "getID")), "decor", clean(m(obj, "getTypeName")), clean(m(obj, "getName")),
    "", "", "", "", "", "", "" }))
end

local function on_event(e)
  -- t : temps de mission ; event.time est parfois absolu (marques de carte)
  local now = timer.getTime()
  local t = now
  if type(e.time) == "number" and abs(e.time - now) <= 1 then t = e.time end
  local ini, tgt, wpn = e.initiator, e.target, e.weapon
  local full = CFG.MODE == "complet"
  local pi, pt = { "", "", "" }, { "", "", "" }
  if full and ini then
    local x, z, y = pos3(ini)
    if x then pi = { int(x), int(z), int(y) } end
  end
  if full and tgt then
    local x, z, y = pos3(tgt)
    if x then pt = { int(x), int(z), int(y) } end
  end
  local wtype = e.weapon_name
  if wtype == nil and wpn then wtype = m(wpn, "getTypeName") end
  local place = e.place and m(e.place, "getName") or nil
  -- joueurs aux commandes (initiateur, cible) et obus restants : lus dans les deux modes
  local pli = ini and clean(m(ini, "getPlayerName")) or ""
  local plt = tgt and clean(m(tgt, "getPlayerName")) or ""
  local ammo = ""
  if ini and e.id ~= nil and (e.id == SHOOTING_START or e.id == SHOOTING_END) then ammo = shells_left(ini) end
  -- degats : vie et vie initiale de la cible, sur S_EVENT_HIT seulement ; vides si la lecture echoue
  local life, life0 = "", ""
  if tgt and e.id ~= nil and e.id == HIT then
    life, life0 = gnum(tgt, "getLife"), gnum(tgt, "getLife0")
    if life0 == "" then
      -- getLife0 ne repond pas pour les vehicules au sol ni pour le decor : a defaut, la vie du descripteur du type
      local d = m(tgt, "getDesc")
      if type(d) == "table" then
        local okl, lf = pcall(function() return d.life end)
        if okl and finite(lf) then life0 = fmt("%g", lf) end
      end
    end
  end
  local iid = ini and oid(ini) or ""
  local tid = tgt and oid(tgt) or ""
  -- decor : l'O de l'initiateur puis celle de la cible, avant la ligne E, au meme t (mode complet seulement)
  if full then
    local okD, errD = pcall(function()
      if ini then decor_O(ini, iid, t) end
      if tgt then decor_O(tgt, tid, t) end
    end)
    if not okD then warn("D" .. clean(tostring(errD)):sub(1, 60), "[READYROOM] ligne O decor en erreur : " .. tostring(errD)) end
  end
  push(row({ "E", f3(t), tostring(e.id), clean(names[e.id] or ("EVENT_" .. tostring(e.id))),
    iid, tid, wpn and oid(wpn) or "", clean(wtype), clean(place),
    pi[1], pi[2], pi[3], pt[1], pt[2], pt[3], pli, plt, ammo, life, life0 }))
  -- carburant et emport de l'aeronef initiateur : la ligne A suit la ligne E, au meme t
  if ini and iid ~= "" and e.id ~= nil then
    local okA, errA = pcall(function()
      local moment
      if e.id == TAKEOFF then moment = "decollage"
      elseif e.id == LAND then moment = "atterrissage"
      elseif FIN[e.id] then moment = "fin"
      elseif e.id == BIRTH and not full then moment = "debut" end   -- mode complet : le debut suit l'O (describe)
      if not moment or not aircraft_of(ini, iid) then return end
      if moment == "fin" then
        if afin[iid] then return end
        afin[iid] = true
      elseif moment == "debut" then
        if adeb[iid] then return end
        adeb[iid] = true
      end
      write_A(iid, moment, ini, t)
    end)
    if not okA then warn("A" .. clean(tostring(errA)):sub(1, 60), "[READYROOM] ligne A en erreur : " .. tostring(errA)) end
  end
  if full then
    if e.id == SHOT and wpn then
      track_weapon(wpn, t)
    elseif e.id ~= nil and e.id == BIRTH and ini then
      track_aircraft(ini, t)
    end
  end
end

function handler:onEvent(e)
  if stopped then return end
  local ok, err = pcall(on_event, e)
  if not ok then warn("ev" .. clean(tostring(err)):sub(1, 60), "[READYROOM] evenement en erreur : " .. tostring(err)) end
end

-- ---------------------------------------------------------------- pont vers le hook
-- Toute reponse commence par un marqueur : "#M" (injection), "#R" (relève), "#N" (collecteur absent, rendu par le hook
-- lui-meme). Le hook traite une reponse vide ou sans marqueur comme un echec.
function RRAGENT.meta()
  last_poll = timer.getTime()
  local mm = (env and env.mission) or {}
  local d = mm.date
  local ds = ""
  if type(d) == "table" then
    ds = fmt("%04d-%02d-%02d", d.Year or 0, d.Month or 0, d.Day or 0)
  elseif d ~= nil then
    ds = tostring(d)
  end
  return concat({ "#M", clean(mm.sortie), clean(mm.theatre), ds, clean(mm.start_time) }, "\t")
end

function RRAGENT.bufsize() return bt - bh + 1 end

-- ordre d'arret du hook (il se met en sommeil) : plus de gestionnaire, plus de minuteur, tampon libere
function RRAGENT.stop(why)
  shutdown("ordre du hook : " .. clean(why), true)
end

-- rend l'en-tete "#R" (t, objets suivis, P jetes, cause d'arret, lignes restant au tampon), les avertissements "#W",
-- puis au plus maxn lignes du tampon
function RRAGENT.releve(maxn)
  last_poll = timer.getTime()
  maxn = maxn or 1000
  local body, n = {}, 0
  while bh <= bt and n < maxn do
    n = n + 1
    body[n] = buf[bh]
    buf[bh] = nil
    bh = bh + 1
  end
  if bh > bt then bh, bt = 1, 0 end
  local out = { concat({ "#R", f3(timer.getTime()), tostring(ntracked), tostring(dropped), asleep or "", tostring(bt - bh + 1) }, "\t") }
  for i = 1, #warns do out[#out + 1] = "#W\t" .. warns[i] end
  warns = {}
  for i = 1, n do out[#out + 1] = body[i] end
  return concat(out, "\n")
end

-- Reprise : le hook ouvre une partie neuve ; chaque objet suivi encore en vie y est redit (O, puis un P force), au meme t,
-- dans l'ordre ou il a ete annonce, pour que la partie se lise seule. Un objet annonce qui n'existe plus : son O puis son D.
-- Un statique qui n'existe plus n'est pas redit, ni un objet du decor (jamais suivi). Les lignes A ne sont pas redites. Rend "#P" et le nombre d'objets.
function RRAGENT.reprise()
  last_poll = timer.getTime()
  -- une partie neuve : un objet du decor n'est pas repris en tete (il n'est pas suivi) ; cite de nouveau, il recoit une O neuve
  -- avant son premier E de la partie, et DECOR_MAX compte par partie
  dseen, ndecor, decor_full = {}, 0, false
  npart = npart + 1
  if stopped or CFG.MODE ~= "complet" then return "#P\t0" end
  local t = timer.getTime()
  local recs = {}
  for _, rec in pairs(seen) do
    if rec.announced and (not rec.dead or rec.cat == "statique") then recs[#recs + 1] = rec end
  end
  table.sort(recs, function(a, b) return a.seq < b.seq end)
  local n = 0
  for _, rec in ipairs(recs) do
    local okx, ex = pcall(function() return rec.obj:isExist() end)
    if not (rec.cat == "statique" and okx and ex == false) then
      local ok, err = pcall(function()
        push_o(rec, t)
        rec.wt, rec.pend = nil, nil
        visit(rec, t, true)
      end)
      if ok then n = n + 1 else warn("reprise" .. clean(tostring(err)):sub(1, 60), "[READYROOM] reprise en erreur : " .. tostring(err)) end
    end
  end
  return "#P\t" .. n
end

-- ---------------------------------------------------------------- demarrage
do
  for _, x in ipairs({ -100000, 0, 100000 }) do
    for _, z in ipairs({ -100000, 0, 100000 }) do
      local ok, lat, lon = pcall(coord.LOtoLL, { x = x, y = 0, z = z })
      if ok and lat then
        push(row({ "C", int(x), int(z), fmt("%.6f", lat), fmt("%.6f", lon) }))
      else
        warn("coord", "[READYROOM] coord.LOtoLL en erreur : " .. tostring(lat))
      end
    end
  end
  -- M : la meteo de la mission, une fois, juste apres les C ; valeurs brutes de env.mission.weather, vides si absentes
  local function sub(t, k) local v = type(t) == "table" and t[k] or nil; return type(v) == "table" and v or nil end
  local function wn(t, k) local v = type(t) == "table" and t[k] or nil; if finite(v) then return fmt("%g", v) end return "" end
  local function wb(t, k)
    if type(t) ~= "table" then return "" end
    local v = t[k]
    if v == true then return "1" elseif v == false then return "0" end
    return ""
  end
  local function wt(t, k) local v = type(t) == "table" and t[k] or nil; if type(v) == "string" then return clean(v) end return "" end
  local okM, lm = pcall(function()
    local w = sub(env and env.mission, "weather")
    local wind = sub(w, "wind")
    local g, a2, a8 = sub(wind, "atGround"), sub(wind, "at2000"), sub(wind, "at8000")
    local cl, fog = sub(w, "clouds"), sub(w, "fog")
    return row({ "M", wn(g, "dir"), wn(g, "speed"), wn(a2, "dir"), wn(a2, "speed"), wn(a8, "dir"), wn(a8, "speed"),
      wn(sub(w, "season"), "temperature"), wn(w, "qnh"), wn(cl, "base"), wn(cl, "thickness"), wn(cl, "density"), wt(cl, "preset"),
      wn(sub(w, "visibility"), "distance"), wb(w, "enable_fog"), wn(fog, "visibility"), wn(fog, "thickness"),
      wb(w, "enable_dust"), wn(w, "dust_density"), wn(w, "groundTurbulence") })
  end)
  if okM then
    push(lm)
  else
    warn("meteo", "[READYROOM] meteo en erreur : " .. tostring(lm))
    push("M" .. string.rep("\t", 19))
  end
  world.addEventHandler(handler)
  timer.scheduleFunction(tick, nil, timer.getTime() + 1)
end

return RRAGENT.meta(), 0
