-- Usage : lua5.1 run_banc.lua <readyroom_agent.lua> <dossier_de_sortie> <profil> [muet]
-- Profils (v1.2.0 : decor | decor_evenements | decor_max | decor_sans_object | decor_parties | decor_parties_max | cfg_decor | land_ref | sans_land | land_erreur | renait | renait_parties) (v1.1.0 : decoupe_ref | decoupe | decoupe_zero | decoupe_evenements_ref | decoupe_evenements | vide | vide_retour | sans_joueur | cfg_decoupe | cfg_vide) : ref | pont_direct | pont_muet | evenements | eteint | panne_unite | panne_collecteur | deux_missions | tampon | paquets | cfg_air_m | cfg_air_cap | cfg_garde
--   ref               pont decale, comme DCS 2.9.30
--   pont_direct       a_do_script rend les valeurs du chunk telles quelles (DCS 2.9.13)
--   pont_muet         a_do_script ne rend rien (DCS 2.9.15)
--   decor             (v1.2.0) 200 s du scenario, plus trois objets du decor (voir scenario.lua)
--   decor_evenements  idem, mode evenements
--   decor_max         idem, DECOR_MAX = 1
--   decor_sans_object idem, l'environnement de la mission n'a pas Object
--   decor_parties     2 400 s, DECOUPE_H = 0,5 : le decor est cite dans les deux parties
--   decor_parties_max idem, DECOR_MAX = 1 (un par partie)
--   cfg_decor         DECOR_MAX invalide : agent inactif
--   land_ref          (v1.2.0) 300 s du scenario, avec `land` : la reference de sans_land et land_erreur
--   sans_land         300 s, pas de `land` dans l'environnement de la mission
--   land_erreur       300 s, land.getHeight leve une erreur
--   armes_agl         (v1.6.0) 300 s, plus une bombe, une roquette et un missile tires avant 300 s (agl des armes)
--   armes_agl_erreur  idem, land.getHeight leve une erreur
--   renait            2 400 s : un avion puis un autre sous le meme id_, un vehicule au sol qui renait deux fois, un seul fichier
--   renait_parties    idem, DECOUPE_H = 0,5 : l'avion neuf et le dernier vehicule traversent la coupe
--   paquets           (hors §7) le hook ne tourne pas pendant 500 s : la relève qui suit rend plus de 1 000 lignes
local dir = (arg[0] or ""):match("^(.*)/[^/]*$") or "."
package.path = dir .. "/?.lua;" .. package.path
local sim = require("sim")
local scenario = dofile(dir .. "/scenario.lua")

local agent, outdir, profil = arg[1], arg[2], arg[3] or "ref"
assert(agent and outdir, "usage : run_banc.lua <agent.lua> <sortie> <profil>")
sim.muet_tout = arg[4] == "muet"          -- v1.11.0 : write, close, os.rename et os.remove ne rendent rien

local cfg, missions = {}, {}
local avant_chargeur = nil
local function mission(o) missions[#missions + 1] = o end

if profil == "ref" then
  mission({ name = "Test Mission 1" })
elseif profil == "pont_direct" then
  mission({ name = "Test Mission 1", pont = "direct" })
elseif profil == "pont_muet" then
  mission({ name = "Test Mission 1", pont = "muet" })
elseif profil == "evenements" then
  cfg.MODE = "evenements"
  mission({ name = "Test Mission 1" })
elseif profil == "eteint" then
  cfg.MODE = "eteint"
  mission({ name = "Test Mission 1", duration = 120 })
elseif profil == "panne_unite" then
  mission({ name = "Test Mission 1", fail_unit = true })
elseif profil == "panne_collecteur" then
  mission({ name = "Test Mission 1", bridge_fail_from = 1000 })
elseif profil == "deux_missions" then
  mission({ name = "Meme Mission", duration = 200 })
  mission({ name = "Meme Mission", duration = 200 })
elseif profil == "tampon" then
  cfg.TAMPON_MAX = 300
  mission({ name = "Test Mission 1", stall = { 900, 1200 } })
elseif profil == "paquets" then
  mission({ name = "Test Mission 1", stall = { 900, 1400 } })
elseif profil == "cfg_air_m" then
  cfg.SEUIL_AIR_M = -1
  mission({ name = "Test Mission 1", duration = 60 })
elseif profil == "cfg_air_cap" then
  cfg.SEUIL_AIR_CAP = "deux"
  mission({ name = "Test Mission 1", duration = 60 })
elseif profil == "cfg_garde" then
  cfg.GARDE_AIR_S = 0
  mission({ name = "Test Mission 1", duration = 60 })
elseif profil == "decor" then
  mission({ name = "Test Mission 1", duration = 200, decor = true })
elseif profil == "decor_evenements" then
  cfg.MODE = "evenements"
  mission({ name = "Test Mission 1", duration = 200, decor = true })
elseif profil == "decor_max" then
  cfg.DECOR_MAX = 1
  mission({ name = "Test Mission 1", duration = 200, decor = true })
elseif profil == "decor_sans_object" then
  mission({ name = "Test Mission 1", duration = 200, decor = true, sans_object = true })
elseif profil == "decor_parties" then
  cfg.DECOUPE_H = 0.5
  mission({ name = "Test Mission 1", duration = 2400, decor = true, decor_parties = true })
elseif profil == "decor_parties_max" then
  cfg.DECOUPE_H = 0.5
  cfg.DECOR_MAX = 1
  mission({ name = "Test Mission 1", duration = 2400, decor = true, decor_parties = true })
elseif profil == "cfg_decor" then
  cfg.DECOR_MAX = "beaucoup"
  mission({ name = "Test Mission 1", duration = 60 })
elseif profil == "land_ref" then
  mission({ name = "Test Mission 1", duration = 300 })
elseif profil == "sans_land" then
  mission({ name = "Test Mission 1", duration = 300, sans_land = true })
elseif profil == "land_erreur" then
  mission({ name = "Test Mission 1", duration = 300, land_erreur = true })
elseif profil == "armes_agl" then              -- v1.6.0 : 300 s, plus une bombe, une roquette et un missile tires tot (agl des armes)
  mission({ name = "Test Mission 1", duration = 300, armes_agl = true })
elseif profil == "armes_agl_erreur" then       -- idem, land.getHeight leve une erreur
  mission({ name = "Test Mission 1", duration = 300, armes_agl = true, land_erreur = true })
elseif profil == "renait" then
  cfg.DECOUPE_H = 0
  mission({ name = "Test Mission 1", duration = 2400, renait = true })
elseif profil == "renait_parties" then
  cfg.DECOUPE_H = 0.5
  mission({ name = "Test Mission 1", duration = 2400, renait = true })
elseif profil == "decoupe_ref" then            -- v1.1.0 : la meme mission longue, sans coupe
  cfg.DECOUPE_H = 0
  mission({ name = "Test Mission 1", duration = 6000 })
elseif profil == "decoupe" then                -- DECOUPE_H seul (des joueurs restent connectes : pas de coupe « vide »)
  cfg.DECOUPE_H = 0.5
  mission({ name = "Test Mission 1", duration = 6000 })
elseif profil == "decoupe_zero" then           -- DECOUPE_H = 0 et VIDE_MIN = 0 : un seul fichier, comme ref
  cfg.DECOUPE_H = 0
  cfg.VIDE_MIN = 0
  mission({ name = "Test Mission 1" })
elseif profil == "decoupe_evenements_ref" then
  cfg.MODE = "evenements"
  cfg.DECOUPE_H = 0
  mission({ name = "Test Mission 1", duration = 6000 })
elseif profil == "decoupe_evenements" then
  cfg.MODE = "evenements"
  cfg.DECOUPE_H = 0.5
  mission({ name = "Test Mission 1", duration = 6000 })
elseif profil == "vide" then                   -- mission en pause (t fige a 200 s), un joueur part a 100 s reel : coupe a VIDE_MIN
  mission({ name = "Test Mission 1", vide = true, duration = 3000, pause = { 200, 3000 } })
elseif profil == "vide_retour" then            -- un joueur revient a VIDE_MIN - 1 minute apres le depart (940 s) : pas de coupe ; repart a 1500
  mission({ name = "Test Mission 1", vide = true, duration = 3000, pause = { 200, 3000 }, retour = 940 })
elseif profil == "sans_joueur" then            -- seul le serveur (id 1) se connecte : pas de coupe « vide »
  mission({ name = "Test Mission 1", vide = true, joueurs = "serveur", duration = 3000, pause = { 200, 3000 } })
elseif profil == "cfg_decoupe" then
  cfg.DECOUPE_H = 0.1
  mission({ name = "Test Mission 1", duration = 60 })
elseif profil == "cfg_vide" then
  cfg.VIDE_MIN = "x"
  mission({ name = "Test Mission 1", duration = 60 })
elseif profil == "chargeur_noyaux" then        -- addendum 2 : le noyau est remplace entre deux missions : la seconde H porte la version B
  mission({ name = "Test Mission 1", duration = 60 })
  mission({ name = "Test Mission 1", duration = 60, avant = function()
    sim.ecrire_noyau((sim.lire_noyau_source():gsub('local RR_VERSION = "(%d+)%.(%d+)%.(%d+)"', function(a, b, c)     -- le patch suivant de la version du noyau (jamais un litteral)
      return 'local RR_VERSION = "' .. a .. "." .. b .. "." .. (tonumber(c) + 1) .. '"'
    end, 1)))
  end })
elseif profil == "chargeur_casse" then         -- addendum 2 : noyau casse a la 2e, 3e et 4e mission : le noyau charge avant sert encore
  mission({ name = "Test Mission 1", duration = 60 })
  mission({ name = "Test Mission 1", duration = 60, avant = function() sim.ecrire_noyau("local x = = 1\n") end })
  mission({ name = "Test Mission 1", duration = 60, avant = function() sim.ecrire_noyau("error('noyau en panne')\n") end })
  mission({ name = "Test Mission 1", duration = 60, avant = function() sim.ecrire_noyau("return 5\n") end })
elseif profil == "chargeur_absent" then        -- addendum 2 : aucun noyau, ni au chargement de DCS ni plus tard : rien, une ligne d'erreur par mission
  avant_chargeur = function() sim.supprimer_noyau() end
  mission({ name = "Test Mission 1", duration = 60 })
  mission({ name = "Test Mission 1", duration = 60 })
elseif profil == "chargeur_remplace" then      -- addendum 2 : le noyau est remis apres une absence : repris a la mission suivante
  avant_chargeur = function() sim.supprimer_noyau() end
  mission({ name = "Test Mission 1", duration = 60 })
  mission({ name = "Test Mission 1", duration = 60, avant = function() sim.ecrire_noyau(sim.lire_noyau_source()) end })
elseif profil == "chargeur_reglages" then      -- addendum 2 : un reglage change entre deux missions, un fichier illisible, un reglage inconnu
  mission({ name = "Test Mission 1", duration = 60 })
  mission({ name = "Test Mission 1", duration = 60, avant = function() sim.ecrire_reglages({ MODE = "evenements" }) end })
  mission({ name = "Test Mission 1", duration = 60, avant = function() sim.ecrire_reglages(nil, "return {\n  MODE = \n") end })
  mission({ name = "Test Mission 1", duration = 60, avant = function() sim.ecrire_reglages({ MODE = "complet", PAS_UN_REGLAGE = 3 }) end })
elseif profil == "chargeur_rappel" then        -- addendum 2 : un rappel du noyau leve une erreur : les autres rappels continuent, une ligne par mission
  local stub = table.concat({
    "local n = { debut = 0, image = 0, stop = 0, slot = 0, deco = 0 }",
    "return { version = '9.0.0', callbacks = {",
    "  onSimulationStart = function() n.debut = n.debut + 1 end,",
    "  onSimulationFrame = function() n.image = n.image + 1 end,",
    "  onPlayerConnect = function() error('rappel en panne') end,",
    "  onPlayerChangeSlot = function() n.slot = n.slot + 1 end,",
    "  onPlayerDisconnect = function() n.deco = n.deco + 1 end,",
    "  onSimulationStop = function()",
    "    n.stop = n.stop + 1",
    "    local f = io.open(" .. string.format("%q", outdir .. "/stub.txt") .. ", 'wb')",
    "    f:write(string.format('debut=%d image=%d stop=%d slot=%d deco=%d', n.debut, n.image, n.stop, n.slot, n.deco))",
    "    f:close()",
    "  end } }",
  }, "\n")
  avant_chargeur = function() sim.ecrire_noyau(stub) end
  mission({ name = "Test Mission 1", duration = 60 })
elseif profil:sub(1, 4) == "etat" then       -- v1.8.0 : l'etat du serveur (le dossier etat est l'interrupteur) ; serveur, un joueur de 20 a 100 s reels, pause de 120 a 150 s
  local o = { name = "C:\\Missions/sous\\" .. string.rep("\195\169", 120), duration = 200, vide = true, pause = { 120, 150 }, etat_trace = true }
  if profil ~= "etat_sans_dossier" and profil ~= "etat_sans_dossier_err" and profil ~= "etat_sans_dossier_absent" and profil ~= "etat_tard" then
    avant_chargeur = function() os.execute("mkdir -p '" .. outdir .. "/Logs/ReadyRoom/etat'") end
  end
  if profil == "etat_eteint" then cfg.MODE = "eteint"
  elseif profil == "etat_invalide" then cfg.GARDE_AIR_S = 0
  elseif profil == "etat_sommeil" then o.bridge_fail_from = 5
  elseif profil == "etat_pause_err" then o.pause_erreur = 30
  elseif profil == "etat_liste_err" then o.liste_erreur = true
  elseif profil == "etat_sans_dossier_err" then o.pause_erreur, o.liste_erreur = 0, true
  elseif profil == "etat_debut_err" then o.pause_erreur = 0
  -- v1.10.0
  elseif profil == "etat_muet" then
    sim.muet = true
  elseif profil == "etat_pause_absent" then o.pause_absent = true
  elseif profil == "etat_sans_dossier_absent" then o.pause_absent = true
  elseif profil == "etat_sim_seul" then o.api = "sim_seul"
  elseif profil == "etat_sim_dcs" then o.api = "les_deux"
  elseif profil == "etat_sim_err" then o.api = "sim_err"
  elseif profil == "etat_sim_dcs_err" then o.api, o.pause_erreur = "sim_err", 0       -- addendum 2 : les deux getPause en erreur
  elseif profil == "etat_ouverture_err" then
    o.ouverture_erreur = { 30, 100 }
    o.message = "Permission\tdenied\nsur deux lignes " .. string.rep("x", 400)
  elseif profil == "etat_ecriture_err" then o.ecriture_erreur = { 30, 100 }
  elseif profil == "etat_fermeture_err" then o.fermeture_erreur = { 30, 100 }
  elseif profil == "etat_modele_err" then o.pause_absent, o.modele_erreur = true, { 30, 100 }
  elseif profil == "etat_dossier_err" then o.dossier_erreur = { 30, 100 }
  elseif profil == "etat_tout_refuse" then o.ouverture_erreur, o.erreur_refusee = { 30, 100 }, { 30, 100 }
  elseif profil == "etat_persistant" then o.ouverture_erreur = { 0, 1000 }
  end
  mission(o)
  if profil == "etat_pause_err" or profil == "etat_debut_err" or profil == "etat_persistant" then
    mission({ name = "Suite", duration = 40, etat_trace = true, vide = true })
  end
  if profil == "etat" then          -- un erreur.txt d'une session precedente : la premiere ecriture reussie le retire
    local avant = avant_chargeur
    avant_chargeur = function()
      avant()
      local f = assert(io.open(outdir .. "/Logs/ReadyRoom/etat/erreur.txt", "wb"))
      f:write("RRERREUR\t1\tvieux\n")
      f:close()
    end
  end
else
  error("profil inconnu : " .. tostring(profil))
end

sim.load_agent(agent, outdir, cfg, nil, avant_chargeur)

-- v1.8.0 : ce que dit etat.txt, releve a des instants choisis
local function tracer(quand)
  local function copie(nom, sortie)
    local f = io.open(outdir .. "/Logs/ReadyRoom/etat/" .. nom, "rb")
    local t = f and f:read("*a") or ""
    if f then f:close() end
    local g = assert(io.open(outdir .. "/" .. sortie, "ab"))
    g:write(quand, "|", (t:gsub("\n", "\\n")), "\n")
    g:close()
  end
  copie("etat.txt", "etat_trace.txt")
  copie("erreur.txt", "erreur_trace.txt")          -- v1.10.0
  copie("api.txt", "api_trace.txt")
end
local etat_profil = profil:sub(1, 4) == "etat"
if etat_profil then tracer("charge") end

local res = {}
local etat_pauses, etat_listes, etat_modele = 0, 0, 0
for i, o in ipairs(missions) do
  if o.avant then o.avant(i) end
  local s = sim.new_mission(o)
  -- v0.2.0 : le banc compte les appels de onPlayerChangeSlot par (id reseau, t) pour prouver que le doublon a bien ete joue
  local appels_slot = {}
  local cbw = setmetatable({
    onPlayerChangeSlot = function(id)
      local k = string.format("%d@%g", id, s.now)
      appels_slot[k] = (appels_slot[k] or 0) + 1
      return sim.cb.onPlayerChangeSlot(id)
    end,
  }, { __index = sim.cb })
  scenario(s, cbw, o)
  if o.etat_trace then
    for _, t in ipairs({ 1.5, 10.5, 19.5, 21.5, 35.5, 45.5, 49.5, 52.5, 60.5, 101.5, 119.5, 121.5, 123.5, 149.5, 151.5, 165.5, 199.5 }) do
      s:at_real(t, function() tracer(i .. ":" .. string.format("%g", t)) end)
    end
    if profil == "etat_tard" then
      s:at_real(50.5, function() os.execute("mkdir -p '" .. outdir .. "/Logs/ReadyRoom/etat'") end)
    end
  end
  sim.run_mission(s)
  etat_pauses, etat_listes = etat_pauses + s.pauses_lues, etat_listes + s.listes_lues
  etat_modele = etat_modele + s.modele_lues
  if etat_profil then tracer(i .. ":fin") end
  local function r(k, v) res[#res + 1] = string.format("m%d.%s=%s", i, k, tostring(v)) end
  r("max_tick_reads", s.max_tick_reads)
  r("max_event_reads", s.max_event_reads)
  r("max_buf", s.max_buf)
  r("duration", s.duration)
  r("collecteur_injecte", s.ME.RRAGENT and 1 or 0)
  r("last_read_t", s.last_read_t)               -- derniere lecture d'objet par le collecteur
  r("last_handler_t", s.last_handler_t)         -- dernier evenement livre a un gestionnaire
  r("last_bridge_ok_t", s.last_bridge_ok_t)     -- dernier appel de net.dostring_in qui a atteint la mission
  r("releve_calls", s.releve_calls)
  r("releve_max_lines", s.releve_max_lines)     -- lignes de donnees du plus gros appel de relève
  r("releve_full", s.releve_full)               -- appels de relève rendus pleins (1 000 lignes)
  r("appels_slot_6_t26", appels_slot["6@26"] or 0)    -- v0.2.0 : appels de onPlayerChangeSlot(6) a t = 26 (Pilote5)
  r("getheight_calls", s.getheight_calls)             -- v1.2.0 : appels de land.getHeight
  r("parties_reel", table.concat(s.parties_reel, ","))   -- v1.1.0 : temps reel (s) de chaque ouverture de partie
  r("life0_nil_sol", s.life0_nil_sol)                 -- v0.2.0 : getLife0() a rendu nil sur un vehicule au sol
  r("desc_life_sol", s.desc_life_sol)                 -- v0.2.0 : getDesc() lu sur un vehicule au sol
  -- noms globaux dans l'environnement de script de la mission
  r("globals", string.format("RRAGENT=%d,RRAGENT_CFG=%d,RR=%d,RR_CFG=%d",
    s.ME.RRAGENT and 1 or 0, s.ME.RRAGENT_CFG and 1 or 0, s.ME.RR and 1 or 0, s.ME.RR_CFG and 1 or 0))
end
res[#res + 1] = "etat_ecritures=" .. table.concat(sim.etat_ecritures, ",")
res[#res + 1] = "etat_tentatives=" .. table.concat(sim.etat_tentatives, ",")
res[#res + 1] = "erreur_ecritures=" .. table.concat(sim.erreur_ecritures, ",")
res[#res + 1] = "etat_lectures=" .. etat_pauses .. "," .. etat_listes
res[#res + 1] = "modele_lues=" .. etat_modele
res[#res + 1] = "sim_lues=" .. sim.sim_lues
res[#res + 1] = "appels_interdits=" .. sim.appels_interdits
res[#res + 1] = "pauses_lues_dcs=" .. etat_pauses
res[#res + 1] = "profil=" .. profil
res[#res + 1] = "tampon_max=" .. tostring(cfg.TAMPON_MAX or 50000)
local f = assert(io.open(outdir .. "/banc_resultats.txt", "wb"))
f:write(table.concat(res, "\n"), "\n")
f:close()
print("banc " .. profil .. " : termine")
