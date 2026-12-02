-- Usage : lua5.1 run_banc.lua <readyroom_agent.lua> <dossier_de_sortie> <profil>
-- Profils : ref | pont_direct | pont_muet | evenements | eteint | panne_unite | panne_collecteur | deux_missions | tampon | paquets | cfg_air_m | cfg_air_cap | cfg_garde
--   ref               pont decale, comme DCS 2.9.30
--   pont_direct       a_do_script rend les valeurs du chunk telles quelles (DCS 2.9.13)
--   pont_muet         a_do_script ne rend rien (DCS 2.9.15)
--   paquets           (hors §7) le hook ne tourne pas pendant 500 s : la relève qui suit rend plus de 1 000 lignes
local dir = (arg[0] or ""):match("^(.*)/[^/]*$") or "."
package.path = dir .. "/?.lua;" .. package.path
local sim = require("sim")
local scenario = dofile(dir .. "/scenario.lua")

local agent, outdir, profil = arg[1], arg[2], arg[3] or "ref"
assert(agent and outdir, "usage : run_banc.lua <agent.lua> <sortie> <profil>")

local cfg, missions = {}, {}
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
else
  error("profil inconnu : " .. tostring(profil))
end

sim.load_agent(agent, outdir, cfg)

local res = {}
for i, o in ipairs(missions) do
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
  sim.run_mission(s)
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
  r("life0_nil_sol", s.life0_nil_sol)                 -- v0.2.0 : getLife0() a rendu nil sur un vehicule au sol
  r("desc_life_sol", s.desc_life_sol)                 -- v0.2.0 : getDesc() lu sur un vehicule au sol
  -- noms globaux dans l'environnement de script de la mission
  r("globals", string.format("RRAGENT=%d,RRAGENT_CFG=%d,RR=%d,RR_CFG=%d",
    s.ME.RRAGENT and 1 or 0, s.ME.RRAGENT_CFG and 1 or 0, s.ME.RR and 1 or 0, s.ME.RR_CFG and 1 or 0))
end
res[#res + 1] = "profil=" .. profil
res[#res + 1] = "tampon_max=" .. tostring(sim.HE.RR_CONFIG.TAMPON_MAX)
local f = assert(io.open(outdir .. "/banc_resultats.txt", "wb"))
f:write(table.concat(res, "\n"), "\n")
f:close()
print("banc " .. profil .. " : termine")
