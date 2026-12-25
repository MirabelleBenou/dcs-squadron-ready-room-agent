-- Le hook en temps reel, pour le banc de l'agent (envoi/portes_pilotage.py) : le vrai noyau, un DCS de doublures, un cycle toutes les 0,2 s.
-- Usage : lua5.1 pilotage_reel.lua <readyroom_agent.lua> <dossier de l'instance>
-- Il lit <instance>/banc.txt (une commande par ligne : "joueurs N", "fin") et s'arrete seul apres 150 s.
local agent, dir = arg[1], arg[2]
local dir_banc = (arg[0] or ""):match("^(.*)/[^/]*$") or "."
package.path = dir_banc .. "/?.lua;" .. package.path
local M = require("pilotage_monde")((agent:match("^(.*)/[^/]*$") or ".") .. "/readyroom_agent_noyau.lua", dir)
local w = M.monde({ dir = dir, reel = true, mission = false })
w.demarrer(w.liste[1])
local debut = os.time()
while os.time() - debut < 150 do
  local c = M.lire(dir .. "/banc.txt") or ""
  local n = tonumber(c:match("joueurs (%d+)")) or 0
  w.joueurs = {}
  for i = 1, n do w.joueurs[i] = i + 1 end
  if c:find("fin", 1, true) then break end
  w.passer(0.2)
  os.execute("sleep 0.2")
end
