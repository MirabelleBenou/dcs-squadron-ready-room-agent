-- banc/scenario.lua : le scenario de reference du §6, deterministe.
-- 10 aeronefs vivants (5 avions bleus, 3 rouges, 2 helicos bleus) a 150 m/s ; 200 vehicules immobiles ;
-- 20 vehicules a 10 m/s ; 2 navires a 5 m/s ; 30 statiques ; 40 missiles (600 + 60k, 20 s de vie) ;
-- 10 tirs d'obus ; vehicules mobiles n°1..15 tues a 620 + 60k (touche, tue, mort) ;
-- 2 decollages, 2 atterrissages ; 2 joueurs (connexion puis slot).
-- v0.1.1 : un 11e aeronef (F-5E-3, joueur Pilote3, groupe Eagle-3) qui n'apparait qu'a t = 900, comme un slot client
-- (naissance puis entree du joueur) ; Pilote3 se connecte a 890 et prend son slot a 899 ; trois rafales de l'aeronef
-- n° 1 (Pilote1) a 1200, 1800 et 2400, avec obus restants (500 au depart, 60 de moins par rafale).
return function(sim, cb, opts)
  opts = opts or {}
  local BLUE, RED = 2, 1

  -- v1.1.0 : scenario du serveur qui se vide. La mission se met en pause (o.pause) : t fige, les minutes reelles passent ;
  -- les joueurs vont et viennent au temps REEL (o.retour : un joueur revient a ce temps reel, repart a 1500).
  if opts.vide then
    local function unit(name, typ, x, z, vx, vz, extra)
      local s = { typ = typ, name = name, coal = BLUE, country = 2, x = x, y = 5000, z = z, vx = vx, vz = vz, t_ref = 0, ucat = 0 }
      for k, v in pairs(extra or {}) do s[k] = v end
      return sim:obj("unit", s)
    end
    local a1 = unit("F-5E-3 #1", "F-5E-3", 1000, 2000, 0, 150, { player = "Pilote1", shells = 500 })
    local a2 = unit("F-5E-3 #2", "F-5E-3", 2000, 2000, 0, 0, {})
    sim:group("Eagle-1", BLUE, 0, { a1, a2 })
    local v1 = unit("T-72B #1", "T-72B", 10000, 10000, 10, 0, { sol = true, y = 100, life0 = 10 })
    local v2 = unit("T-72B #2", "T-72B", 10500, 10000, 0, 0, { sol = true, y = 100, t1 = 150 })
    sim:group("Sol-1", BLUE, 2, { v1, v2 })
    sim:static({ typ = "Fuel tank", name = "Statique 1", coal = BLUE, country = 2, x = 5000, y = 50, z = -8000, t_ref = 0 })
    local EV = sim.ME.world.event
    sim:at(30, function(s) s:fire({ id = EV.S_EVENT_TAKEOFF, initiator = a1, place = { getName = function() return "Batumi" end } }) end)
    -- un evenement pendant la pause, avant la coupe (500 s reels) et un apres (1100 s)
    for _, r in ipairs({ 500, 1100 }) do
      sim:at_real(r, function(s) s:fire({ id = EV.S_EVENT_MARK_ADDED, time = s.now }) end)
    end
    if opts.joueurs ~= false then
      local P = sim.players
      sim:at_real(5, function() P[1] = { name = "Serveur", ucid = "ucid-0000", side = 0, slot = "" }; cb.onPlayerConnect(1) end)
      if opts.joueurs ~= "serveur" then
      sim:at_real(20, function() P[2] = { name = "Pilote1", ucid = "ucid-0001", side = 2, slot = "" }; cb.onPlayerConnect(2) end)
      sim:at_real(25, function() P[2].slot = "Eagle-1-1"; cb.onPlayerChangeSlot(2) end)
      sim:at_real(100, function() P[2] = nil; cb.onPlayerChangeSlot(2); cb.onPlayerDisconnect(2) end)
      if opts.retour then
        sim:at_real(opts.retour, function() P[3] = { name = "Pilote2", ucid = "ucid-0002", side = 2, slot = "Eagle-1-1" }; cb.onPlayerConnect(3) end)
        sim:at_real(1500, function() P[3] = nil; cb.onPlayerDisconnect(3) end)
      end
      end
    end
    return {}
  end

  -- ---------------------------------------------------------------- aeronefs
  local ac = {}   -- ac[i] = { obj, x0, z0, vx, vz }
  local function aircraft(i, typ, coal, x0, z0, vx, vz)
    local spec = { typ = typ, name = typ .. " #" .. i, coal = coal, country = coal == BLUE and 2 or 0,
      x = x0, y = 5000, z = z0, vx = vx, vz = vz, t_ref = 0 }
    spec.ucat = (typ == "UH-1H") and 1 or 0
    if i == 1 then spec.player = "Pilote1"; spec.shells = 500 end
    if i == 2 then spec.player = "Pilote2" end
    local o = sim:obj("unit", spec)
    ac[i] = { obj = o, x0 = x0, z0 = z0, vx = vx, vz = vz }
    return o
  end
  local function acpos(i, t) local a = ac[i]; return a.x0 + a.vx * t, a.z0 + a.vz * t end

  local blue = {}
  for i = 1, 5 do blue[#blue + 1] = aircraft(i, "F-5E-3", BLUE, 1000 * i, 2000, 0, 150) end
  local red = {}
  for i = 6, 8 do red[#red + 1] = aircraft(i, "MiG-21Bis", RED, -20000 - 1000 * i, 50000, 150, 0) end
  local helo = {}
  for i = 9, 10 do helo[#helo + 1] = aircraft(i, "UH-1H", BLUE, 3000 * i, -4000, 106.07, 106.07) end
  sim:group("Eagle-1", BLUE, 0, { blue[1], blue[2], blue[3] })
  sim:group("Eagle-2", BLUE, 0, { blue[4], blue[5] })
  sim:group("Fishbed-1", RED, 0, red)
  sim:group("Huey-1", BLUE, 1, helo)

  -- v0.1.2 : deux avions immobiles au parking, un qui roule a partir de 1500 s
  do
    local parked = {}
    for i = 12, 13 do
      local o = aircraft(i, "MiG-21Bis", RED, -50000 - 100 * i, 60000, 0, 0)
      sim:spec(o).y = 50
      parked[#parked + 1] = o
    end
    sim:group("Parking-1", RED, 0, parked)
    local o = aircraft(14, "F-5E-3", BLUE, 20000, -20000, 0, 0)
    sim:spec(o).y = 50
    sim:group("Roulage-1", BLUE, 0, { o })
    sim:at(1500, function(s)
      local sp = s:spec(o)
      sp.t_ref, sp.vz = 1500, 5       -- 5 m/s vers le nord jusqu'a la fin
    end)
  end

  -- ---------------------------------------------------------------- sol
  local n = 0
  local function vehicle(i, mobile, tdeath)
    n = n + 1
    local spec = { typ = mobile and "BTR-80" or "T-72B", name = (mobile and "Mobile " or "Fixe ") .. i,
      coal = (i % 2 == 0) and RED or BLUE, country = (i % 2 == 0) and 0 or 2,
      x = 10000 + (i % 40) * 500, y = 100, z = 10000 + math.floor(i / 40) * 500,
      vx = mobile and 10 or 0, vz = 0, t_ref = 0, t1 = tdeath, life0 = mobile and 10 or nil, sol = true }
    return sim:obj("unit", spec)
  end
  local still = {}
  for g = 1, 40 do
    local units = {}
    for u = 1, 5 do
      local o = vehicle((g - 1) * 5 + u, false)
      units[#units + 1] = o
      still[#still + 1] = o
    end
    sim:group("Fixes-" .. g, (g % 2 == 0) and RED or BLUE, 2, units)
  end
  local mobile = {}
  for g = 1, 4 do
    local units = {}
    for u = 1, 5 do
      local k = (g - 1) * 5 + u                       -- n° 1 a 20
      local o = vehicle(1000 + k, true, k <= 15 and (620 + 60 * (k - 1)) or nil)
      units[#units + 1] = o
      mobile[k] = o
    end
    sim:group("Mobiles-" .. g, BLUE, 2, units)
  end
  if opts.fail_unit then
    -- une unite fixe dont getPoint leve une erreur
    sim:spec(still[3]).fail_point = true
  end

  -- ---------------------------------------------------------------- mer
  for i = 1, 2 do
    local o = sim:obj("unit", { typ = i == 1 and "ALBATROS" or "PERRY", name = "Navire " .. i, coal = i == 1 and RED or BLUE,
      country = i == 1 and 0 or 2, x = -30000, y = 0, z = 20000 + 3000 * i, vx = 0, vz = 5, t_ref = 0 })
    sim:group("Flotte-" .. i, i == 1 and RED or BLUE, 3, { o })
  end

  -- ---------------------------------------------------------------- statiques
  for i = 1, 30 do
    sim:static({ typ = "Fuel tank", name = "Statique " .. i, coal = (i % 2 == 0) and RED or BLUE, country = 2,
      x = 5000 + i * 300, y = 50, z = -8000, t_ref = 0 })
  end

  -- ---------------------------------------------------------------- tirs
  local missiles = {}
  local airbase = { getName = function() return "Batumi" end }
  for k = 0, 39 do
    local t = 600 + 60 * k
    sim:at(t, function(s)
      local i = (k % 5) + 1
      local x, z = acpos(i, t)
      local w = s:obj("weapon", { typ = "AIM-9P", wcat = 1, mcat = 1, guid = 2, coal = BLUE, country = 2, x = x, y = 5000, z = z,
        vx = 0, vz = 600, t_ref = t, t0 = t, t1 = t + 20 })
      missiles[k] = w
      s:fire({ id = s.ME.world.event.S_EVENT_SHOT, initiator = ac[i].obj, weapon = w })
    end)
    if k <= 14 then
      local td = 620 + 60 * k
      sim:at(td, function(s)
        local ev = s.ME.world.event
        local i = (k % 5) + 1
        s:spec(mobile[k + 1]).life = 0                 -- v0.1.3 : le vehicule vise est a 0 de vie au coup au but
        s:fire({ id = ev.S_EVENT_HIT, initiator = ac[i].obj, target = mobile[k + 1], weapon = missiles[k] })
        s:fire({ id = ev.S_EVENT_KILL, initiator = ac[i].obj, target = mobile[k + 1], weapon = missiles[k] })
        s:fire({ id = ev.S_EVENT_DEAD, initiator = mobile[k + 1] })
      end)
    end
  end
  for k = 0, 9 do
    local t = 100 + 300 * k
    sim:at(t, function(s)
      local i = (k % 5) + 1
      local x, z = acpos(i, t)
      local w = s:obj("weapon", { typ = "M61 20mm", wcat = 0, coal = BLUE, country = 2, x = x, y = 5000, z = z,
        vx = 0, vz = 900, t_ref = t, t0 = t, t1 = t + 0.5 })
      s:fire({ id = s.ME.world.event.S_EVENT_SHOT, initiator = ac[i].obj, weapon = w })
    end)
  end

  -- ---------------------------------------------------------------- decollages, atterrissages
  for _, d in ipairs({ { 30, "S_EVENT_TAKEOFF", 1 }, { 40, "S_EVENT_TAKEOFF", 2 }, { 3000, "S_EVENT_LAND", 1 }, { 3100, "S_EVENT_LAND", 2 } }) do
    sim:at(d[1], function(s)
      s:fire({ id = s.ME.world.event[d[2]], initiator = ac[d[3]].obj, place = airbase })
    end)
  end

  -- ---------------------------------------------------------------- joueurs
  local P = sim.players
  sim:at(5, function() P[2] = { name = "Pilote1", ucid = "ucid-0001", side = 2, slot = "" }; cb.onPlayerConnect(2) end)
  sim:at(6, function() P[3] = { name = "Pilote2", ucid = "ucid-0002", side = 2, slot = "" }; cb.onPlayerConnect(3) end)
  sim:at(10, function() P[2].slot = "Eagle-1-1"; cb.onPlayerChangeSlot(2) end)
  sim:at(12, function() P[3].slot = "Eagle-1-2"; cb.onPlayerChangeSlot(3) end)
  sim:at(890, function() P[4] = { name = "Pilote3", ucid = "ucid-0003", side = 2, slot = "" }; cb.onPlayerConnect(4) end)
  sim:at(899, function() P[4].slot = "Eagle-3-1"; cb.onPlayerChangeSlot(4) end)

  -- v0.1.2 : Pilote2 s'en va a 3300 : sa fiche disparait, puis changement de slot, puis deconnexion
  sim:at(3300, function()
    P[3] = nil
    cb.onPlayerChangeSlot(3)
    cb.onPlayerDisconnect(3)
  end)

  -- addendum 1 : Pilote3 passe en spectateur (slot vide) a 2000, reprend Eagle-3-1 a 2010
  sim:at(2000, function() P[4].slot = ""; cb.onPlayerChangeSlot(4) end)
  sim:at(2010, function() P[4].slot = "Eagle-3-1"; cb.onPlayerChangeSlot(4) end)

  -- v0.1.2 : une marque de carte dont event.time est le temps absolu
  sim:at(1000, function(s)
    s:fire({ id = s.ME.world.event.S_EVENT_MARK_ADDED, time = s.mission.start_time + 1000 })
  end)

  -- ---------------------------------------------------------------- v0.1.1 : un client qui apparait a t = 900
  local EV = sim.ME.world.event
  do
    local spec = { typ = "F-5E-3", name = "F-5E-3 #11", coal = BLUE, country = 2, x = 11000, y = 5000, z = 2000,
      vx = 0, vz = 150, t_ref = 900, t0 = 900, player = "Pilote3", ucat = 0 }
    local o = sim:obj("unit", spec)
    ac[11] = { obj = o, x0 = 11000, z0 = 2000, vx = 0, vz = 150 }
    sim:at(900, function(s)
      s:group("Eagle-3", BLUE, 0, { o })        -- le groupe n'existe pour coalition.getGroups qu'a l'apparition
      s:fire({ id = EV.S_EVENT_BIRTH, initiator = o })
      s:fire({ id = EV.S_EVENT_PLAYER_ENTER_UNIT, initiator = o })
    end)
  end

  -- ---------------------------------------------------------------- v0.1.1 : trois rafales de Pilote1
  for _, t in ipairs({ 1200, 1800, 2400 }) do
    sim:at(t, function(s)
      s:fire({ id = EV.S_EVENT_SHOOTING_START, initiator = ac[1].obj, weapon_name = "M61 20mm" })
    end)
    sim:at(t + 2, function(s)
      local sp = s:spec(ac[1].obj)
      sp.shells = sp.shells - 60                 -- decompte a la fin de la rafale
      s:fire({ id = EV.S_EVENT_SHOOTING_END, initiator = ac[1].obj, weapon_name = "M61 20mm" })
    end)
  end

  -- ---------------------------------------------------------------- v0.1.3 : un Mi-24P a deux sieges (aeronef n° 15)
  -- cree en dernier : les objets de la base gardent leurs identifiants
  do
    local spec = { typ = "Mi-24P", name = "Mi-24P #15", coal = BLUE, country = 2, x = 0, y = 300, z = -10000,
      vx = 0, vz = 60, t_ref = 0, t1 = 2411, player = "Pilote4", ucat = 1, life0 = 30,
      ammo = { { "GSh-30-2K", 0, 750 }, { "S-8KOM", 2, 80 }, { "9M114 Shturm", 1, 8 } } }
    local o = sim:obj("unit", spec)
    ac[15] = { obj = o, x0 = 0, z0 = -10000, vx = 0, vz = 60 }
    sim:group("Hind-1", BLUE, 1, { o })
    -- l'equipage : le pilote (premier siege) et le second siege, slot "<slot du pilote>_2"
    sim:at(20, function() P[5] = { name = "Pilote4", ucid = "ucid-0004", side = 2, slot = "" }; cb.onPlayerConnect(5) end)
    sim:at(21, function() P[6] = { name = "Pilote5", ucid = "ucid-0005", side = 2, slot = "" }; cb.onPlayerConnect(6) end)
    sim:at(25, function() P[5].slot = "Hind-1-1"; cb.onPlayerChangeSlot(5) end)
      -- v0.2.0 : DCS appelle deux fois onPlayerChangeSlot pour une prise de slot dynamique
    sim:at(26, function() P[6].slot = "Hind-1-1_2"; cb.onPlayerChangeSlot(6); cb.onPlayerChangeSlot(6) end)
    -- le coup au but, puis la fin de l'appareil : la mort du pilote, puis le crash (une seule A fin)
    sim:at(2400, function(s)
      s:spec(o).life = 12
      s:fire({ id = EV.S_EVENT_HIT, initiator = ac[6].obj, target = o })
    end)
    sim:at(2410, function(s)
      s:fire({ id = EV.S_EVENT_PILOT_DEAD, initiator = o })
      s:fire({ id = EV.S_EVENT_CRASH, initiator = o })
    end)
    -- Pilote3 quitte son appareil (qui continue d'exister)
    sim:at(3500, function(s)
      s:fire({ id = EV.S_EVENT_PLAYER_LEAVE_UNIT, initiator = ac[11].obj })
    end)
  end

  return { ac = ac, mobile = mobile, still = still }
end
