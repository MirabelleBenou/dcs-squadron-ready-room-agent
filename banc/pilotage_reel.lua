-- Le hook en temps reel, pour le banc de l'agent (envoi/portes_pilotage.py) : le vrai noyau, un DCS de doublures, un cycle toutes les 0,2 s.
-- Usage : lua5.1 pilotage_reel.lua <readyroom_agent.lua> <dossier de l'instance>
-- Il lit <instance>/banc.txt (une commande par ligne : "joueurs N", "fin", "charge <chemin>" : DCS quitte la mission et charge ce fichier, sans le
-- demarrer ; "fige" : plus aucune image ; "sourd" : DCS.exitProcess ne ferme rien) et s'arrete seul apres 150 s. DCS.exitProcess termine ce programme.
local agent, dir = arg[1], arg[2]
local dir_banc = (arg[0] or ""):match("^(.*)/[^/]*$") or "."
package.path = dir_banc .. "/?.lua;" .. package.path
local M = require("pilotage_monde")((agent:match("^(.*)/[^/]*$") or ".") .. "/readyroom_agent_noyau.lua", dir)
local w = M.monde({ dir = dir, reel = true, mission = false })
-- <instance>/banc_liste.txt (facultatif) : des chemins en plus dans la liste de DCS ; "tete <chemin>" en fait la premiere, celle qui tourne
local plus = {}
for l in (M.lire(dir .. "/banc_liste.txt") or ""):gmatch("[^\r\n]+") do
  local t = l:match("^tete (.+)$")
  if t then table.insert(w.liste, 1, t) else w.liste[#w.liste + 1] = l end
  plus[#plus + 1] = t or l
end
-- comme dans DCS, ce que la liste porte au lancement vient de serverSettings.lua : ces chemins y sont aussi (a la fin : la mission de depart ne change pas)
if #plus > 0 then
  local i = 0
  for _ in w.reglages:gmatch("%[%d+%] =") do i = i + 1 end
  local r = {}
  for k, c in ipairs(plus) do r[k] = string.format("    [%d] = %q,\n", i + k, c) end
  w.reglages = w.reglages:gsub("  },\n}", function() return table.concat(r) .. "  },\n}" end, 1)
  M.ecrire(dir .. "/Config/serverSettings.lua", w.reglages)
end
w.demarrer(w.liste[1])
w.a_la_fermeture = function() if not (M.lire(dir .. "/banc.txt") or ""):find("sourd", 1, true) then os.exit(0) end end
local debut, charge = os.time(), false
while os.time() - debut < 150 do
  local c = M.lire(dir .. "/banc.txt") or ""
  local n = tonumber(c:match("joueurs (%d+)")) or 0
  w.joueurs = {}
  for i = 1, n do w.joueurs[i] = i + 1 end
  local p = c:match("^charge ([^\r\n]+)")
  if p and not charge then charge = true w.cb.onSimulationStop() w.cours = p end
  if not p and c:find("fin", 1, true) then break end
  if not c:find("fige", 1, true) then w.passer(0.2) end
  os.execute("sleep 0.2")
end
