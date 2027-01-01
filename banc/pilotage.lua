-- Banc du pilotage des missions (1.11.0) et de la pause automatique (1.12.0), cote hook : le vrai chargeur et le noyau assemble, avec des doublures de Sim, DCS et net.
-- Usage : lua5.1 pilotage.lua <readyroom_agent.lua> <dossier_de_sortie>
-- Toute la suite est rejouee une seconde fois (troisieme argument "muet") avec write, close, os.rename et os.remove qui ne rendent rien.
-- Code de sortie : 1 s'il reste au moins un ecart. Le temps est simule (10 images par seconde) : os.date et os.time du hook suivent lui.
local agent, racine, muet = arg[1], arg[2], arg[3] == "muet"
assert(agent and racine, "usage : pilotage.lua <agent.lua> <sortie>")
local noyau_src = (agent:match("^(.*)/[^/]*$") or ".") .. "/readyroom_agent_noyau.lua"

local dir_banc = (arg[0] or ""):match("^(.*)/[^/]*$") or "."
package.path = dir_banc .. "/?.lua;" .. package.path
local M = require("pilotage_monde")(noyau_src, racine, muet)
local BASE, TAB, lire, ecrire, champs, iso, monde = M.BASE, M.TAB, M.lire, M.ecrire, M.champs, M.iso, M.monde
local M1, M2, M3 = "Alpha.miz", "Bravo Été.miz", "Charlie.miz"
local nb_ok, nb_ko = 0, 0

local function porte(nom, ok, mesure)
  if ok then nb_ok = nb_ok + 1 else nb_ko = nb_ko + 1 end
  if muet then nom = "[muet] " .. nom end
  print(string.format("| %s | %s | %s |", nom, ok and "OK" or "ECART", tostring(mesure or "")))
end

-- ------------------------------------------------------------------ chaque ordre
do
  local w = monde()
  w.ordre({ id = "c1", type = "mission-charger", mission = w.id(w.liste[2]) })
  w.passer(3)
  porte("charger une autre mission", w.dit() == "c1 fait mission chargée" and w.appels.missionlist_run == 1 and w.cours == w.liste[2] and w.gestes() == 1 and not w.existe("pris.txt") and not w.existe("ordre.txt"), w.dit())
end
do
  local w = monde()
  w.ordre({ id = "c2", type = "mission-charger", mission = w.id(w.liste[1]) })
  w.passer(3)
  porte("charger la mission en cours : load_mission", w.dit() == "c2 fait mission chargée" and w.appels.load_mission == 1 and w.gestes() == 1, w.dit())
end
do
  local w = monde()
  w.arreter()
  w.passer(3)
  w.ordre({ id = "c3", type = "mission-charger", mission = w.id(w.liste[3]) })
  w.passer(3)
  porte("charger, mission arretee : start_server", w.dit() == "c3 fait mission chargée" and w.appels.start_server == 1 and w.demarrage_cfg.listStartIndex == 3
    and w.cours == w.liste[3] and w.gestes() == 1, w.dit())
  porte("serverSettings.lua jamais ecrit", lire(w.dir .. "/Config/serverSettings.lua") == w.reglages)
end
do
  local w = monde()
  w.ordre({ id = "r1", type = "mission-relancer" })
  w.passer(3)
  porte("relancer", w.dit() == "r1 fait mission relancée" and w.appels.load_mission == 1 and w.cours == w.liste[1], w.dit())
end
do
  local w = monde()
  w.ordre({ id = "p1", type = "mission-pause" })
  w.passer(1.05)
  local avant = w.dit()
  w.passer(2)
  local a = w.dit()
  w.ordre({ id = "p2", type = "mission-reprendre" })
  w.passer(3)
  porte("pause puis reprise, relue 1 s plus tard", avant == "" and a == "p1 fait en pause" and w.dit() == "p1 fait en pause ; p2 fait reprise" and w.pause == false, w.dit())
end
do
  local w = monde()
  w.ordre({ id = "s1", type = "mission-arreter" })
  w.passer(3)
  porte("arreter", w.dit() == "s1 fait mission arrêtée" and w.appels.stop_game == 1 and w.cours == nil and not w.existe("pris.txt"), w.dit())
end

-- ------------------------------------------------------------------ chaque refus
local function refus(nom, preparer, ordre, attendu)
  local w = monde()
  preparer(w)
  local avant = w.gestes()
  ordre.id = "x"
  w.ordre(ordre)
  w.passer(3)
  porte(nom, w.dit() == "x " .. attendu and w.gestes() == avant and not w.existe("pris.txt") and not w.existe("ordre.txt") and not w.existe("prise.txt"), w.dit())
end
local rien = function() end
refus("refus : autre mission que celle attendue", rien, { type = "mission-relancer", attendue = "Une autre" }, "refuse la mission a changé")
refus("refus : meme nom, depuis different", rien, { type = "mission-relancer", depuis = iso(-100) }, "refuse la mission a changé")
refus("refus : aucune mission attendue et une tourne", rien, { type = "mission-pause", attendue = "", depuis = "" }, "refuse la mission a changé")
refus("refus : relancer sans mission", function(w) w.arreter() w.passer(2) end, { type = "mission-relancer" }, "refuse la mission a changé")
refus("refus : mission inconnue de la liste", rien, { type = "mission-charger", mission = "0123456789abcdef" }, "refuse mission introuvable")
do
  local w = monde()
  os.remove(w.liste[2])
  w.ordre({ id = "x", type = "mission-charger", mission = w.id(w.liste[2]) })
  w.passer(3)
  porte("refus : fichier absent du disque", w.dit() == "x refuse mission introuvable" and w.gestes() == 0, w.dit())
end
do
  local w = monde()
  w.ordre({ id = "d", type = "mission-pause", depuis = iso(2) })          -- a 2 s pres
  w.passer(3)
  porte("depuis a 2 s pres : accepte", w.dit() == "d fait en pause", w.dit())
end

-- ------------------------------------------------------------------ chaque echec
for _, c in ipairs({ { "mission-pause", "DCS", "setPause" }, { "mission-reprendre", "DCS", "setPause" }, { "mission-relancer", "net", "load_mission" },
                     { "mission-arreter", "net", "stop_game" }, { "mission-charger", "net", "missionlist_run" }, { "mission-charger", "net", "missionlist_get" } }) do
  local w = monde()
  w.HE[c[2]][c[3]] = nil
  w.ordre({ id = "a", type = c[1], mission = w.id(w.liste[2]) })
  w.passer(3)
  porte("echec : " .. c[3] .. " absente (" .. c[1] .. ")", w.dit() == "a echec commande absente de cette version de DCS" and w.gestes() == 0, w.dit())
end
do
  local w = monde()
  w.arreter() w.passer(2)
  w.HE.net.start_server = nil
  w.ordre({ id = "a", type = "mission-charger", mission = w.id(w.liste[2]) })
  w.passer(3)
  porte("echec : start_server absente", w.dit() == "a echec commande absente de cette version de DCS", w.dit())
end
do
  local w = monde()
  w.autre = w.liste[3]
  w.ordre({ id = "e", type = "mission-charger", mission = w.id(w.liste[2]) })
  w.passer(3)
  porte("echec : une autre mission demarre", w.dit() == "e echec chargement refusé par DCS", w.dit())
end
do
  local w = monde()
  w.load_faux = true
  w.ordre({ id = "e", type = "mission-relancer" })
  w.passer(3)
  porte("echec : load_mission rend false", w.dit() == "e echec chargement refusé par DCS" and not w.existe("pris.txt"), w.dit())
end
do
  local w = monde()
  w.pause_tetue = true
  w.ordre({ id = "e", type = "mission-pause" })
  w.passer(3)
  porte("echec : la pause ne tient pas", w.dit() == "e echec DCS n'a pas répondu", w.dit())
end
do
  local w = monde()
  w.stop_sourd = true
  w.ordre({ id = "e", type = "mission-arreter" })
  w.passer(58)
  local avant = w.dit()
  w.passer(5)
  porte("echec : stop_game sans fin de mission, 60 s", avant == "" and w.dit() == "e echec DCS n'a pas répondu" and w.appels.stop_game == 1, w.dit())
end
do
  local w = monde()
  w.HE.DCS.setPause = function() error("en panne") end
  w.ordre({ id = "e", type = "mission-pause" })
  w.passer(3)
  local l = w.erreurs()
  porte("echec : une fonction leve une erreur, une ligne a dcs.log", w.dit() == "e echec DCS n'a pas répondu" and l == 1 and not w.existe("pris.txt"), w.dit() .. " ; lignes " .. l)
end
do
  local w = monde()
  w.HE.net.missionlist_get = function() error("liste en panne") end
  w.ordre({ id = "e", type = "mission-charger", mission = "0123456789abcdef" })
  w.passer(45)
  local l = w.erreurs()
  porte("echec : erreur pendant la prise (K1), une ligne a dcs.log (et une pour missions.txt, qui lit la meme liste), rien de plus", w.dit() == "e echec DCS n'a pas répondu" and l == 2 and not w.existe("prise.txt") and not w.existe("pris.txt"), w.dit() .. " ; lignes " .. l)
end
do
  local w = monde()
  w.chargement_perdu = true
  w.ordre({ id = "e", type = "mission-relancer" })
  w.passer(330)
  porte("chargement sans demarrage : le hook ne conclut ni ne rejoue", w.dit() == "" and w.appels.load_mission == 1 and w.existe("pris.txt"), w.dit())
end

-- ------------------------------------------------------------------ le preavis
local function temps(l)
  local r = {}
  for _, e in ipairs(l) do r[#r + 1] = e.m end
  return table.concat(r, " / ")
end
do
  local w = monde()
  w.joueurs = { 2 }
  local t0 = w.t
  w.ordre({ id = "v", type = "mission-relancer", preavis = 300, texte = "Relance" })
  w.passer(295)
  local avant = w.gestes()
  w.passer(10)
  local e = w.ecran
  porte("preavis de 5 min : au depart, a 1 min, a 10 s, chat et ecran", avant == 0 and w.dit() == "v fait mission relancée" and temps(e) == "Relance 5:00 / Relance 1:00 / Relance 0:10"
    and temps(w.chat) == temps(e) and e[2].t - t0 >= 239 and e[2].t - t0 <= 242 and e[3].t - t0 >= 289 and e[3].t - t0 <= 292 and w.appels.load_mission == 1, temps(e))
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-pause", preavis = 60, texte = "Pause" })
  w.passer(30)
  local pris = w.existe("pris.txt") and w.gestes() == 0
  w.passer(35)
  porte("preavis de 1 min : 1:00 une seule fois puis 0:10", pris and temps(w.ecran) == "Pause 1:00 / Pause 0:10" and w.dit() == "v fait en pause", temps(w.ecran))
end
do
  local w = monde()
  w.ordre({ id = "v", type = "mission-relancer", preavis = 300, texte = "Relance" })
  w.passer(3)
  porte("aucun joueur : on agit tout de suite, rien d'affiche", w.dit() == "v fait mission relancée" and #w.chat == 0, w.dit())
end
do
  local w = monde()
  w.joueurs = { 2, 3 }
  w.ordre({ id = "v", type = "mission-relancer", preavis = 300 })
  w.passer(20)
  local avant = w.gestes()
  w.joueurs = {}
  w.passer(4)
  porte("preavis vide de ses joueurs : on agit", avant == 0 and w.dit() == "v fait mission relancée", w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-relancer", preavis = 60 })
  w.passer(20)
  w.annuler("z", "v")
  w.passer(90)
  porte("preavis annule : les deux resultats, rien de joue", w.dit() == "v refuse annulé ; z fait annulé" and w.gestes() == 0 and not w.existe("pris.txt") and not w.existe("annule.txt"), w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-relancer", preavis = 60 })
  w.passer(20)
  w.annuler("z", "un-autre")
  w.passer(3)
  local a = w.dit()
  w.passer(45)
  porte("annuler un autre ordre : rien a annuler, le preavis continue", a == "z refuse rien à annuler" and w.dit() == "z refuse rien à annuler ; v fait mission relancée", w.dit())
end
do
  local w = monde()
  w.annuler("z", "v")
  w.passer(3)
  porte("annuler hors preavis", w.dit() == "z refuse rien à annuler", w.dit())
  w.chargement_perdu = true
  w.ordre({ id = "v", type = "mission-relancer" })
  w.passer(3)
  w.annuler("y", "v")
  w.passer(3)
  porte("annuler pendant le chargement : rien a annuler", w.dit() == "z refuse rien à annuler ; y refuse rien à annuler" and w.existe("pris.txt"), w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-relancer", preavis = 60 })
  w.passer(20)
  w.cb.onSimulationStop()
  w.demarrer(w.liste[3])
  w.passer(90)
  porte("preavis interrompu par un changement de mission", w.dit() == "v refuse la mission a changé" and w.gestes() == 0, w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-pause", preavis = 60 })
  w.passer(20)
  w.arreter()
  w.passer(90)
  porte("preavis interrompu par un arret de mission", w.dit() == "v refuse la mission a changé" and w.gestes() == 0, w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-pause", preavis = 60 })
  w.passer(20)
  w.pause = true                                -- une mission en pause : le preavis court (temps reel)
  w.passer(45)
  porte("le preavis court pendant une pause", w.dit() == "v fait en pause", w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.pont_refuse = true
  w.ordre({ id = "v", type = "mission-pause", preavis = 60, texte = "Pont" })
  w.passer(65)
  porte("pont refuse : le chat suffit, l'ordre continue", w.dit() == "v fait en pause" and #w.ecran == 0 and temps(w.chat) == "Pont 1:00 / Pont 0:10", temps(w.chat))
end
do
  local w = monde()
  w.joueurs = { 2 }
  local piege = "\"guillemets\" ]====] \\ \\065 été \"..os.exit()..\" ]] [["
  w.ordre({ id = "v", type = "mission-pause", preavis = 60, texte = piege })
  w.passer(3)
  porte("texte hostile : affiche tel quel, rien d'execute", w.ecran[1] and w.ecran[1].m == piege .. " 1:00" and w.chat[1].m == piege .. " 1:00" and w.execute == 0, w.ecran[1] and w.ecran[1].m)
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-pause", preavis = 60, texte = string.rep("é", 300) })
  w.passer(3)
  porte("texte coupe a 200 caracteres", w.ecran[1] and w.ecran[1].m == string.rep("é", 200) .. " 1:00", w.ecran[1] and #w.ecran[1].m)
end

-- ------------------------------------------------------------------ jamais deux fois, jamais apres un refus
do
  local w = monde()
  w.passer(30)
  local depuis = w.depuis
  w.ordre({ id = "r1", type = "mission-relancer" })
  w.passer(6)
  w.ordre({ id = "r2", type = "mission-relancer", depuis = depuis })
  w.passer(3)
  porte("deux « Relancer » : le second refuse", w.dit() == "r1 fait mission relancée ; r2 refuse la mission a changé" and w.appels.load_mission == 1, w.dit())
end
do
  local w = monde()
  w.ordre({ id = "o", type = "mission-relancer", emis = iso(w.t - 16) })
  w.passer(3)
  porte("ordre de plus de 15 s : efface, jamais joue", w.dit() == "" and w.gestes() == 0 and not w.existe("ordre.txt"), w.dit())
  w.ordre({ id = "p", type = "mission-pause", emis = iso(w.t - 13) })
  w.passer(3)
  porte("ordre de 14 s au plus : joue", w.dit() == "p fait en pause", w.dit())
end
do
  local w = monde({ mission = false, avant = function(x)
    ecrire(x.cmd .. "/ordre.txt", table.concat({ "RRORDRE", "1", "o", "mission-relancer", iso(0), "", "", "", "0", "", "", "fin" }, TAB) .. "\n")
    ecrire(x.cmd .. "/pris.txt", "RRPRIS" .. TAB .. "reste d'une session\n")
  end })
  local efface = not w.existe("ordre.txt") and not w.existe("pris.txt")
  w.demarrer(w.liste[1])
  w.passer(3)
  porte("ordre trouve au demarrage de DCS : efface, jamais joue", efface and w.dit() == "" and w.gestes() == 0, w.dit())
end
do
  local w = monde()
  w.retenir = true                                -- le chargement n'arrive pas encore
  w.ordre({ id = "n", type = "mission-charger", mission = w.id(w.liste[2]) })
  w.passer(3)
  local pris = w.existe("pris.txt") and w.dit() == ""
  local neuf = assert(lire(noyau_src)):gsub('local RR_VERSION = "[%d%.]+"', 'local RR_VERSION = "9.9.9"', 1)
  ecrire(w.dir .. "/Scripts/ReadyRoom/readyroom_agent_noyau.lua", neuf)          -- le noyau relu est un autre : tout vient de pris.txt
  w.retenir = false
  w.passer(12)
  local v = champs((lire(w.cmd .. "/vie.txt") or ""):gsub("\n$", ""))
  porte("noyau relu pendant un chargement : conclu par pris.txt", pris and w.dit() == "n fait mission chargée" and v[4] == "9.9.9" and w.appels.missionlist_run == 1, w.dit())
end
do
  local w = monde()
  w.ordre({ id = "a", type = "mission-pause" })
  os.rename(w.cmd .. "/ordre.txt", w.cmd .. "/ordre.retire")          -- la tache le retire avant le hook
  w.passer(3)
  porte("ordre retire avant la prise : jamais joue", w.dit() == "" and w.gestes() == 0, w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "a", type = "mission-pause", preavis = 60 })
  w.passer(20)
  os.rename(w.cmd .. "/pris.txt", w.cmd .. "/pris.retire")            -- la tache le retire pendant le preavis
  w.passer(60)
  porte("pris.txt retire pendant le preavis : jamais joue", w.dit() == "" and w.gestes() == 0, w.dit())
end
do
  local w = monde()
  w.chargement_perdu = true
  w.ordre({ id = "a", type = "mission-relancer" })
  w.passer(3)
  w.ordre({ id = "b", type = "mission-pause" })
  w.passer(3)
  porte("un ordre en cours : le suivant n'est pas pris", w.existe("ordre.txt") and w.gestes() == 1, w.dit())
  w.passer(15)
  porte("puis efface a 15 s", not w.existe("ordre.txt") and w.gestes() == 1, w.dit())
end

-- ------------------------------------------------------------------ vie, liste, interrupteur
do
  local w = monde()
  local function vie() return champs((lire(w.cmd .. "/vie.txt") or ""):gsub("\n$", "")) end
  local a = vie()
  w.passer(11)
  local b = vie()
  w.arreter()
  w.passer(25)
  local c = vie()
  porte("vie.txt : reecrit toutes les 10 s, mission ou non", a[1] == "RRVIE" and a[4]:match("^1%.14%.%d+$") and a[5] == "fin" and b[3] > a[3] and c[3] >= iso(w.t - 10), c[3])
end
do
  local w = monde()
  local t = lire(w.cmd .. "/missions.txt")
  local l = {}
  for x in t:gmatch("[^\n]+") do l[#l + 1] = champs(x) end
  porte("missions.txt : en cours, puis id et nom, sans chemin", l[1][1] == "RRMISSIONS" and l[1][3] == w.id(w.liste[1]) and l[1][4] == "0" and #l == 4 and l[3][1] == w.id(w.liste[2])
    and l[3][1]:match("^%x+$") and #l[3][1] == 16 and l[3][2] == "Bravo Été" and not t:find("/", 1, true), t:gsub("\n", " | "))
  w.liste[#w.liste] = nil
  w.passer(11)
  local n = select(2, lire(w.cmd .. "/missions.txt"):gsub("\n", ""))
  w.arreter()
  w.passer(2)
  porte("missions.txt : suit la liste ; sans mission, en cours vide", n == 3 and champs(lire(w.cmd .. "/missions.txt"):match("[^\n]+"))[3] == "", n)
end
do
  local noms = {}
  for i = 1, 105 do noms[i] = string.format("m%03d.miz", i) end
  local w = monde({ missions = noms })
  local t = lire(w.cmd .. "/missions.txt")
  porte("missions.txt : 100 au plus, tronquee", select(2, t:gsub("\n", "")) == 101 and champs(t:match("[^\n]+"))[4] == "1")
end
do
  local w = monde({ dossier = false })
  w.joueurs = { 2 }
  w.passer(30)
  w.arreter()
  w.passer(5)
  w.demarrer(w.liste[2])
  w.passer(5)
  local n = 0
  for _, k in ipairs({ "missionlist_get", "missionlist_run", "load_mission", "stop_game", "start_server", "setPause", "getMissionFilename", "send_chat", "dostring_in" }) do n = n + (w.appels[k] or 0) end
  porte("dossier absent : aucun appel de pilotage, aucun fichier", n == 0 and lire(w.cmd .. "/vie.txt") == nil and w.HE.lfs.attributes(w.cmd) == nil and w.erreurs() == 0, "appels " .. n)
end
do
  local sim_appels = 0
  local w = monde({ avant = function(x)
    x.HE.Sim = { setPause = function(v) sim_appels = sim_appels + 1 x.pause = v end }
  end })
  w.ordre({ id = "a", type = "mission-pause" })
  w.passer(3)
  porte("Sim d'abord, DCS a defaut (K2)", w.dit() == "a fait en pause" and sim_appels == 1 and not w.appels.setPause, w.dit())
end
do
  local w = monde({ avant = function(x) x.HE.os.rename = false end })
  w.passer(20)
  porte("os.rename absent : rien, pilotage inerte, une ligne a dcs.log", lire(w.cmd .. "/vie.txt") == nil and w.gestes() == 0 and w.erreurs() == 1, "lignes " .. w.erreurs())
end

-- ------------------------------------------------------------------ vie.txt et missions.txt echouent seuls
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-relancer", preavis = 60 })
  w.passer(5)
  local liste = w.HE.net.missionlist_get
  w.HE.net.missionlist_get = function() error("liste en panne") end
  w.passer(40)
  local pendant = w.dit() == "" and w.existe("pris.txt")
  w.HE.net.missionlist_get = liste
  w.passer(20)
  porte("missions.txt en erreur pendant un preavis : l'ordre continue, une ligne a dcs.log", pendant and w.dit() == "v fait mission relancée" and w.erreurs() == 1, w.dit() .. " ; lignes " .. w.erreurs())
end
do
  local w = monde()
  os.execute("rm -f '" .. w.cmd .. "/vie.txt'; mkdir '" .. w.cmd .. "/vie.txt.tmp'")
  w.joueurs = { 2 }
  w.ordre({ id = "v", type = "mission-pause", preavis = 60 })
  w.passer(65)
  porte("vie.txt impossible a ecrire : l'ordre passe, une ligne a dcs.log", w.dit() == "v fait en pause" and w.erreurs() == 1, w.dit() .. " ; lignes " .. w.erreurs())
end

-- ------------------------------------------------------------------ un chargement de noyau sans mission visible (K6, K7)
local function pris(id, genre, etape, age, visee, statut, detail)
  return table.concat({ "RRPRIS", "1", id, genre, etape, iso(-age), "", "", "0", visee or "", "Alpha", "Alpha", "", "0", "", "", statut or "", detail or "", "", "", "fin" }, TAB) .. "\n"
end
local function au_chargement(contenu)
  local w = monde({ mission = false, avant = function(x) ecrire(x.cmd .. "/pris.txt", contenu(x)) end })
  local garde = w.existe("pris.txt")
  w.demarrer(w.liste[1])
  w.passer(3)
  return w, garde
end
do
  local w, garde = au_chargement(function(x) return pris("g", "mission-charger", "chargement", 200, x.id(x.liste[1])) end)
  porte("noyau relu sans nom ni fichier de mission : un chargement de moins de 5 min reste et se conclut", garde and w.dit() == "g fait mission chargée" and w.gestes() == 0, w.dit())
  w, garde = au_chargement(function() return pris("h", "mission-pause", "rendre", 200, "", "refuse", "annulé") end)
  porte("de meme un resultat a rendre de moins de 5 min", garde and w.dit() == "h refuse annulé" and w.gestes() == 0, w.dit())
  w, garde = au_chargement(function(x) return pris("i", "mission-charger", "chargement", 301, x.id(x.liste[1])) end)
  porte("au-dela de 5 min : efface", not garde and w.dit() == "" and w.gestes() == 0, w.dit())
  w, garde = au_chargement(function() return pris("j", "mission-pause", "preavis", 5) end)
  porte("un preavis, meme recent, est efface", not garde and w.dit() == "" and w.gestes() == 0, w.dit())
end

-- ------------------------------------------------------------------ le dossier ferme (ferme.txt : case decochee)
local function fermer(w) ecrire(w.cmd .. "/ferme.txt", "RRFERME" .. TAB .. "1" .. TAB .. iso(w.t) .. TAB .. "fin\n") end
do
  local w = monde()
  fermer(w)
  w.ordre({ id = "f", type = "mission-pause" })
  w.annuler("z", "f")
  w.passer(5)
  porte("dossier ferme : un ordre n'est ni pris ni joue, une annulation n'est pas traitee", w.dit() == "" and w.gestes() == 0 and w.existe("ordre.txt") and w.existe("annule.txt"), w.dit())
  os.remove(w.cmd .. "/ferme.txt")
  os.remove(w.cmd .. "/annule.txt")
  w.passer(3)
  porte("dossier rouvert : les ordres repassent", w.dit() == "f fait en pause", w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "f", type = "mission-relancer", preavis = 60 })
  w.passer(20)
  fermer(w)
  w.passer(90)
  porte("dossier ferme pendant un preavis : refuse, rien de joue", w.dit() == "f refuse refusé sur le serveur" and w.gestes() == 0 and not w.existe("pris.txt"), w.dit())
end
do
  local w = monde()
  w.retenir = true
  w.ordre({ id = "f", type = "mission-charger", mission = w.id(w.liste[2]) })
  w.passer(3)
  fermer(w)
  w.passer(3)
  w.retenir = false
  w.passer(3)
  porte("dossier ferme pendant un chargement : il va au bout et se rend", w.dit() == "f fait mission chargée" and w.gestes() == 1, w.dit())
end

-- ------------------------------------------------------------------ le renommage se juge a son effet : un geste perdu n'est jamais lu gagne
-- avant(a, b) : juste avant le renommage du hook ; apres(a, b) : juste apres. La tache passe par os.rename, hors du monde du hook.
local function course(w, avant, apres)
  local vrai = w.HE.os.rename
  w.HE.os.rename = function(a, b)
    if avant then avant(a, b) end
    local r, e = vrai(a, b)
    if apres then apres(a, b) end
    return r, e
  end
end
local function fin(p, n) return p:sub(-#n - 1) == "/" .. n end
do
  local w = monde()
  course(w, function(a) if fin(a, "ordre.txt") then os.rename(a, a .. ".retire") end end)
  w.ordre({ id = "k", type = "mission-pause" })
  w.passer(3)
  porte("la tache retire ordre.txt entre la lecture et la prise : jamais joue", w.dit() == "" and w.gestes() == 0, w.dit())
end
do
  local w = monde()
  ecrire(w.cmd .. "/prise.txt", table.concat({ "RRORDRE", "1", "vieux", "mission-pause", iso(w.t), "", "Alpha", "", "0", "", "", "fin" }, TAB) .. "\n")
  local retire = w.HE.os.remove
  w.HE.os.remove = function(p) if fin(p, "prise.txt") then return nil, "refuse" end return retire(p) end
  w.ordre({ id = "k", type = "mission-pause" })
  w.passer(3)
  porte("prise.txt qui ne se vide pas : rien n'est pris, le vieux n'est pas joue", w.dit() == "" and w.gestes() == 0 and w.existe("ordre.txt"), w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "k", type = "mission-pause", preavis = 120 })
  w.passer(20)
  course(w, nil, function(a, b) if fin(b, "pris.txt") then os.rename(b, b .. ".retire") end end)
  w.passer(130)
  porte("la tache reprend pris.txt aussitot reecrit (rappel du preavis) : l'ancien n'est pas remis, rien de joue", w.dit() == "" and w.gestes() == 0 and not w.existe("pris.txt") and not w.existe("pris.tenu"), w.dit())
end
do
  local w = monde()
  w.joueurs = { 2 }
  w.ordre({ id = "k", type = "mission-pause", preavis = 30 })
  w.passer(10)
  course(w, nil, function(a, b) if fin(b, "pris.tenu") then os.rename(b, b .. ".retire") end end)
  w.passer(40)
  porte("la tache retire pris.tenu pendant le changement d'etape : rien de joue", w.dit() == "" and w.gestes() == 0 and not w.existe("pris.txt"), w.dit())
end
do
  local w = monde()
  course(w, nil, function(a, b) if fin(b, "pris.txt") then os.rename(b, b .. ".retire") end end)
  w.ordre({ id = "k", type = "mission-pause" })
  w.passer(3)
  porte("la tache retire pris.txt des sa pose : rien de joue, aucun resultat du hook", w.dit() == "" and w.gestes() == 0 and not w.existe("prise.txt"), w.dit())
end

-- ================================================================== la pause automatique (1.12.0) : commande\regle.txt
local function etat(w) return w.pause == true and "pause" or "cours" end
local function appels(w) return (w.appels.getPause or 0) + (w.appels.setPause or 0) + (w.appels.get_player_list or 0) end
local function lignes_auto(w)
  local n = 0
  for _, l in ipairs(w.lignes) do if l:find("pause automatique", 1, true) then n = n + 1 end end
  return n
end
-- une mission en cours sous une regle, la tenue de ses debuts passee ; joueurs : les ids connectes
local function sous(regle, joueurs)
  local w = monde()
  w.joueurs = joueurs or {}
  w.regle(regle)
  w.passer(13)
  return w
end

-- les seize cases du tableau du contrat, une a une (dcs, jamais, sans-joueur, chargement ; ordre, mission chargee, premier, dernier)
do
  -- a l'ordre (la regle change pendant la mission)
  local function ordre(regle, joueurs, pause)
    local w = monde()
    w.joueurs = joueurs
    w.passer(2)
    w.pause = pause
    local n = w.appels.setPause or 0
    w.regle(regle)
    w.passer(2)
    return w, (w.appels.setPause or 0) - n
  end
  local w = sous("jamais")
  w.pause = true
  w.regle("dcs")
  w.passer(3)
  local u = ordre("dcs", {}, false)
  porte("case dcs, a l'ordre : rien", etat(w) == "pause" and etat(u) == "cours" and (u.appels.setPause or 0) == 0, etat(w) .. " / " .. etat(u))
  w = ordre("jamais", {}, true)
  u = ordre("jamais", { 2 }, true)
  porte("case jamais, a l'ordre : en cours", etat(w) == "cours" and etat(u) == "cours", etat(w) .. " / " .. etat(u))
  w = ordre("sans-joueur", {}, false)
  u = ordre("sans-joueur", { 2 }, true)
  porte("case sans-joueur, a l'ordre : en pause a 0 joueur, sinon en cours", etat(w) == "pause" and etat(u) == "cours", etat(w) .. " / " .. etat(u))
  local n1, n2
  w, n1 = ordre("chargement", {}, true)
  u, n2 = ordre("chargement", { 2 }, false)
  porte("case chargement, a l'ordre : rien", etat(w) == "pause" and etat(u) == "cours" and n1 == 0 and n2 == 0, etat(w) .. " / " .. etat(u))
end
do
  -- mission chargee : la regle est la avant le demarrage
  local function charge(regle, joueurs, pause)
    local w = monde({ mission = false, avant = function(x) x.regle(regle) end })
    w.joueurs = joueurs
    w.demarrer(w.liste[1])
    w.pause = pause
    w.passer(2)
    return w
  end
  local w, u = charge("dcs", {}, false), charge("dcs", { 2 }, true)
  porte("case dcs, mission chargee : rien", etat(w) == "cours" and etat(u) == "pause" and appels(w) == 0 and appels(u) == 0, etat(w) .. " / " .. etat(u))
  w, u = charge("jamais", {}, true), charge("jamais", { 2 }, true)
  porte("case jamais, mission chargee : en cours", etat(w) == "cours" and etat(u) == "cours", etat(w) .. " / " .. etat(u))
  w, u = charge("sans-joueur", {}, false), charge("sans-joueur", { 2 }, true)
  porte("case sans-joueur, mission chargee : en pause a 0 joueur, sinon en cours", etat(w) == "pause" and etat(u) == "cours", etat(w) .. " / " .. etat(u))
  w, u = charge("chargement", {}, false), charge("chargement", { 2 }, false)
  porte("case chargement, mission chargee : en pause", etat(w) == "pause" and etat(u) == "pause", etat(w) .. " / " .. etat(u))
end
-- premier joueur, dernier parti : DCS peut changer la pause au meme instant (pendant : ce que DCS pose avec le joueur)
local function bouge(regle, avant_j, pause, apres_j, pendant)
  local w = sous(regle, avant_j)
  w.pause = pause
  w.passer(2)
  w.joueurs = apres_j
  if pendant ~= nil then w.pause = pendant end
  w.passer(3)
  return w
end
do
  local w, u = bouge("dcs", {}, true, { 2 }), bouge("dcs", {}, false, { 2 })
  porte("case dcs, premier joueur : rien", etat(w) == "pause" and etat(u) == "cours" and appels(w) == 0, etat(w) .. " / " .. etat(u))
  w = bouge("jamais", {}, true, { 2 })
  porte("case jamais, premier joueur : en cours", etat(w) == "cours", etat(w))
  w = bouge("sans-joueur", {}, true, { 2 })
  porte("case sans-joueur, premier joueur : en cours", etat(w) == "cours", etat(w))
  w, u = bouge("chargement", {}, true, { 2 }, false), bouge("chargement", {}, false, { 2 }, true)
  porte("case chargement, premier joueur : garde l'etat d'avant (DCS reprend ou met en pause a son arrivee)", etat(w) == "pause" and etat(u) == "cours", etat(w) .. " / " .. etat(u))
  w, u = bouge("dcs", { 2 }, true, {}), bouge("dcs", { 2 }, false, {})
  porte("case dcs, dernier parti : rien", etat(w) == "pause" and etat(u) == "cours" and appels(w) == 0, etat(w) .. " / " .. etat(u))
  w = bouge("jamais", { 2 }, false, {}, true)
  porte("case jamais, dernier parti : en cours", etat(w) == "cours", etat(w))
  w = bouge("sans-joueur", { 2 }, false, {})
  porte("case sans-joueur, dernier parti : en pause", etat(w) == "pause", etat(w))
  w, u = bouge("chargement", { 2 }, false, {}, true), bouge("chargement", { 2 }, true, {}, false)
  porte("case chargement, dernier parti : garde l'etat d'avant", etat(w) == "cours" and etat(u) == "pause", etat(w) .. " / " .. etat(u))
end

-- ------------------------------------------------------------------ la tenue (N4)
do
  local w = monde()
  w.regle("sans-joueur")
  w.passer(3)
  local a = etat(w)
  w.pause = false                 -- DCS remet le temps 3 s apres
  w.passer(1.5)
  local b = etat(w)
  w.passer(10.5)                  -- 15 s apres le moment
  w.pause = false
  w.passer(5)
  porte("DCS defait la pause 3 s apres : retablie ; a 15 s : laissee", a == "pause" and b == "pause" and etat(w) == "cours", a .. " / " .. b .. " / " .. etat(w))
  local n = w.appels.setPause
  local g = w.appels.getPause
  w.passer(30)
  porte("hors tenue, sans-joueur : ni setPause ni getPause", w.appels.setPause == n and w.appels.getPause == g, w.appels.setPause - n)
end
do
  local w = sous("chargement")
  local n, g = w.appels.setPause or 0, w.appels.getPause or 0
  w.passer(30)
  porte("hors tenue, chargement : la pause est lue (l'etat d'avant), jamais posee", (w.appels.setPause or 0) == n and w.appels.getPause > g, w.appels.getPause - g)
end
do
  local w = monde({ mission = false, avant = function(x) x.regle("sans-joueur") end })
  w.demarrer(w.liste[1])
  w.passer(3)
  local a = etat(w)
  w.joueurs = { 2 }
  w.passer(2)
  porte("premier joueur pendant la tenue du chargement (sans-joueur) : en cours", a == "pause" and etat(w) == "cours", a .. " / " .. etat(w))
  w = monde({ mission = false, avant = function(x) x.regle("chargement") end })
  w.demarrer(w.liste[1])
  w.passer(3)
  w.joueurs = { 2 }
  w.pause = false
  w.passer(9)
  local b = etat(w)
  w.passer(3)
  w.pause = false
  w.passer(4)
  porte("premier joueur pendant la tenue du chargement (chargement) : reste en pause, tenue relancee puis finie", b == "pause" and etat(w) == "cours", b .. " / " .. etat(w))
end
do
  local w = sous("sans-joueur", { 2 })
  w.joueurs = {}
  w.passer(2)
  local a = etat(w)
  w.passer(3)
  w.joueurs = { 2 }
  w.passer(3)
  local b = etat(w)
  w.passer(10)
  porte("un joueur part et revient en 5 s (sans-joueur) : en pause puis en cours", a == "pause" and b == "cours" and etat(w) == "cours", a .. " / " .. b)
  w = sous("chargement", { 2 })
  w.pause = false
  w.joueurs = {}
  w.passer(5)
  w.joueurs = { 2 }
  w.pause = true                  -- DCS met en pause a son retour
  w.passer(3)
  porte("un joueur part et revient en 5 s (chargement) : en cours d'un bout a l'autre", etat(w) == "cours", etat(w))
end
do
  local w = sous("sans-joueur", { 2 })
  w.liste_erreur = true
  w.joueurs = {}
  w.passer(5)
  local a, n = etat(w), w.appels.setPause or 0
  w.liste_erreur = nil
  w.passer(3)
  porte("compte illisible : rien, le dernier compte connu reste, puis le depart est vu", a == "cours" and etat(w) == "pause" and lignes_auto(w) == 0, a .. " / " .. etat(w))
  w = sous("sans-joueur")
  w.pause = false
  w.liste_erreur = true
  w.passer(5)
  w.liste_erreur = nil
  w.passer(3)
  porte("compte illisible puis le meme : aucun moment", etat(w) == "cours", etat(w))
  w = monde({ mission = false, avant = function(x) x.regle("sans-joueur") x.liste_erreur = true end })
  w.demarrer(w.liste[1])
  w.passer(3)
  porte("mission chargee, compte jamais lu (sans-joueur) : rien", etat(w) == "cours" and (w.appels.setPause or 0) == 0, etat(w))
end

-- ------------------------------------------------------------------ regle.txt (N1)
do
  local cas = { { "absent", nil }, { "vide", "" }, { "tronque", "RRREGLE\t1\tjamais" }, { "inconnu", "RRREGLE\t1\ttoujours\tfin\n" }, { "autre forme", "jamais\n" },
                { "autre version", "RRREGLE\t2\tjamais\tfin\n" }, { "casse", "RRREGLE\t1\tJamais\tfin\n" } }
  local ko = {}
  for _, c in ipairs(cas) do
    local w = monde({ mission = false, avant = function(x) if c[2] then ecrire(x.cmd .. "/regle.txt", c[2]) end end })
    w.demarrer(w.liste[1])
    w.pause = true
    w.passer(2)
    w.joueurs = { 2 }
    w.passer(3)
    w.joueurs = {}
    w.passer(3)
    if etat(w) ~= "pause" or appels(w) ~= 0 or w.erreurs() ~= 0 or lire(w.cmd .. "/regle.txt") ~= c[2] then ko[#ko + 1] = c[1] end
  end
  porte("regle.txt absent, vide, tronque, inconnu, hors forme : dcs, aucun appel, fichier intact", #ko == 0, table.concat(ko, ", "))
  local w = monde()
  w.regle("sans-joueur")
  w.passer(3)
  ecrire(w.cmd .. "/regle.txt", "RRREGLE\t1\tsans")
  w.passer(3)
  w.pause = false
  w.passer(3)
  porte("regle.txt tronque en cours de tenue : dcs au second tour, la tenue s'arrete", etat(w) == "cours", etat(w))
end
do
  -- regle dcs : aucun appel a getPause, setPause, get_player_list (1.11.0 n'en fait aucun sans dossier etat ni ordre), la mission vivant sa vie
  for _, r in ipairs({ "absent", "dcs" }) do
    local w = monde({ mission = false, avant = function(x) if r == "dcs" then x.regle("dcs") end end })
    w.demarrer(w.liste[1])
    w.passer(3)
    w.joueurs = { 2 }
    w.passer(20)
    w.joueurs = {}
    w.passer(5)
    w.arreter()
    w.passer(3)
    w.demarrer(w.liste[2])
    w.passer(15)
    porte("regle " .. r .. " : aucun getPause, setPause ni get_player_list", appels(w) == 0 and lignes_auto(w) == 0, "appels " .. appels(w))
  end
end

-- ------------------------------------------------------------------ une personne passe avant la regle (N5)
do
  local w = monde()
  w.regle("jamais")
  w.passer(3)
  w.ordre({ id = "h1", type = "mission-pause" })
  w.passer(3)
  local a = w.dit()
  w.passer(20)
  porte("pause a la main pendant la tenue : elle tient", a == "h1 fait en pause" and w.dit() == a and etat(w) == "pause", w.dit() .. " / " .. etat(w))
  w.ordre({ id = "h2", type = "mission-reprendre" })
  w.passer(3)
  w.ordre({ id = "h3", type = "mission-pause" })
  w.passer(20)
  porte("pause a la main apres la tenue : elle tient", w.dit():match("h3 fait en pause$") ~= nil and etat(w) == "pause", w.dit())
end
do
  local w = sous("sans-joueur")
  w.ordre({ id = "h", type = "mission-reprendre" })
  w.passer(20)
  porte("reprise a la main, sans joueur (sans-joueur) : elle tient", w.dit() == "h fait reprise" and etat(w) == "cours", w.dit() .. " / " .. etat(w))
  w = monde({ mission = false, avant = function(x) x.regle("chargement") end })
  w.demarrer(w.liste[1])
  w.passer(3)
  w.ordre({ id = "h", type = "mission-reprendre" })
  w.passer(3)
  w.joueurs = { 2 }
  w.passer(15)
  porte("reprise a la main pendant la tenue du chargement, puis un joueur : la reprise reste", w.dit() == "h fait reprise" and etat(w) == "cours", w.dit() .. " / " .. etat(w))
end
do
  -- un moment pendant la seconde qui separe l'ordre de sa relecture : la relecture reussit, puis le moment joue
  local w = sous("sans-joueur", { 2 })
  w.ordre({ id = "h", type = "mission-reprendre" })
  for _ = 1, 20 do
    w.passer(0.1)
    if w.existe("pris.txt") then break end
  end
  local pris = w.existe("pris.txt") and w.dit() == ""
  w.joueurs = {}
  w.passer(5)
  porte("le dernier joueur part avant la relecture d'une reprise : « reprise », puis la regle met en pause", pris and w.dit() == "h fait reprise" and etat(w) == "pause", w.dit() .. " / " .. etat(w))
end
do
  local w = sous("sans-joueur", { 2 })
  w.ordre({ id = "h", type = "mission-reprendre", preavis = 60 })
  w.passer(10)
  w.joueurs = {}                  -- le dernier part : l'ordre s'execute tout de suite, et il a le dernier mot
  w.passer(15)
  porte("reprise avec preavis vide de ses joueurs : l'ordre a le dernier mot", w.dit() == "h fait reprise" and etat(w) == "cours", w.dit() .. " / " .. etat(w))
end
do
  local ko = {}
  for _, genre in ipairs({ "mission-relancer", "mission-charger", "mission-arreter" }) do
    local w = monde()
    w.regle("sans-joueur")
    w.passer(3)
    w.retenir = true              -- le geste est fait, son effet n'est pas encore la
    w.ordre({ id = "h", type = genre, mission = w.id(w.liste[2]) })
    w.passer(3)
    local n = w.appels.setPause
    w.pause = false
    w.passer(3)
    if w.appels.setPause ~= n or etat(w) ~= "cours" then ko[#ko + 1] = genre end
    w.retenir = false
    w.passer(3)
    local fini = genre == "mission-arreter" and w.dit() == "h fait mission arrêtée" or (genre ~= "mission-arreter" and w.dit():match("^h fait mission ") ~= nil and etat(w) == "pause")
    if not fini then ko[#ko + 1] = genre .. " (" .. w.dit() .. ", " .. etat(w) .. ")" end
  end
  porte("charger, relancer, arreter ferment la tenue ; « mission chargee » en ouvre une autre", #ko == 0, table.concat(ko, " ; "))
end

-- ------------------------------------------------------------------ d'une mission a l'autre, et le dossier
do
  local w = sous("chargement")
  local neuf = assert(lire(noyau_src)):gsub('local RR_VERSION = "[%d%.]+"', 'local RR_VERSION = "9.9.9"', 1)
  ecrire(w.dir .. "/Scripts/ReadyRoom/readyroom_agent_noyau.lua", neuf)
  w.pause = false
  w.arreter()
  w.demarrer(w.liste[2])
  w.passer(3)
  local v = champs((lire(w.cmd .. "/vie.txt") or ""):gsub("\n$", ""))
  porte("noyau relu a la mission suivante : la regle joue « mission chargee »", v[4] == "9.9.9" and etat(w) == "pause", v[4] .. " " .. etat(w))
  w = monde({ mission = false, avant = function(x) x.regle("jamais") end })
  porte("au chargement du noyau, regle.txt n'est pas efface", lire(w.cmd .. "/regle.txt") == "RRREGLE\t1\tjamais\tfin\n" and appels(w) == 0)
  w.passer(5)
  porte("sans mission : la regle ne joue rien", appels(w) == 0, appels(w))
end
do
  local w = sous("sans-joueur")
  ecrire(w.cmd .. "/ferme.txt", "RRFERME" .. TAB .. "1" .. TAB .. iso(w.t) .. TAB .. "fin\n")
  local n = appels(w)
  w.arreter()
  w.demarrer(w.liste[2])
  w.joueurs = { 2 }
  w.passer(3)
  w.joueurs = {}
  w.passer(3)
  porte("dossier ferme (case decochee) : dcs, aucun appel", appels(w) == n and etat(w) == "cours", appels(w) - n)
end
do
  local w = monde({ dossier = false })
  w.joueurs = { 2 }
  w.passer(20)
  w.joueurs = {}
  w.passer(5)
  porte("dossier absent : ni getPause, ni setPause, ni get_player_list", appels(w) == 0, appels(w))
  os.execute("mkdir -p '" .. w.cmd .. "'")
  w.regle("jamais")
  w.pause = true
  w.passer(3)
  porte("dossier cree en cours de mission : la premiere lecture n'est pas un changement", etat(w) == "pause" and (w.appels.setPause or 0) == 0, etat(w))
end

-- ------------------------------------------------------------------ apres relecture (addendum 1)
-- un ordre, puis le geste attendu : le joueur arrive ou part a moins d'une seconde de lui, sous « chargement » (A1)
local function jusqu_au_geste(w)
  for _ = 1, 30 do
    w.passer(0.1)
    if w.existe("pris.txt") then return true end
  end
  return false
end
do
  local ko = {}
  for d = 0, 20 do
    local w = monde({ mission = false, avant = function(x) x.regle("chargement") end })
    w.demarrer(w.liste[1])
    w.passer(20)
    local avant = etat(w)
    w.ordre({ id = "h", type = "mission-reprendre" })
    local pris = jusqu_au_geste(w)
    w.passer(d / 10)
    w.joueurs = { 2 }
    w.passer(5)
    if not (avant == "pause" and pris and w.dit() == "h fait reprise" and etat(w) == "cours") then ko[#ko + 1] = (d / 10) .. " s : " .. etat(w) end
  end
  porte("chargement : « Reprendre » puis un premier joueur aussitot (0 a 2 s) : la mission reste en cours", #ko == 0, table.concat(ko, ", "))
  ko = {}
  for d = 0, 20 do
    local w = sous("chargement", { 2 })
    w.pause = false
    w.passer(3)
    w.ordre({ id = "h", type = "mission-pause" })
    local pris = jusqu_au_geste(w)
    w.passer(d / 10)
    w.joueurs = {}
    w.passer(5)
    if not (pris and w.dit() == "h fait en pause" and etat(w) == "pause") then ko[#ko + 1] = (d / 10) .. " s : " .. etat(w) end
  end
  porte("chargement : « Pause » puis le dernier depart aussitot (0 a 2 s) : la mission reste en pause", #ko == 0, table.concat(ko, ", "))
end
do
  -- « mission chargee » attend le premier compte lisible (A3)
  local function charge(regle, joueurs)
    local w = monde({ mission = false, avant = function(x) x.regle(regle) x.liste_erreur = true end })
    w.joueurs = joueurs
    w.demarrer(w.liste[1])
    return w
  end
  local w = charge("sans-joueur", {})
  w.passer(3)
  local a = etat(w)
  w.liste_erreur = nil
  w.passer(3)
  local u = charge("sans-joueur", { 2 })
  u.pause = true
  u.passer(3)
  local b = etat(u)
  u.liste_erreur = nil
  u.passer(3)
  porte("sans-joueur, compte illisible au chargement : « mission chargee » joue au premier compte lu", a == "cours" and etat(w) == "pause" and b == "pause" and etat(u) == "cours",
    a .. " / " .. etat(w) .. " / " .. b .. " / " .. etat(u))
  w = charge("jamais", {})
  w.pause = true
  w.passer(2)
  u = charge("chargement", {})
  u.passer(2)
  porte("jamais et chargement, compte illisible : « mission chargee » joue tout de suite", etat(w) == "cours" and etat(u) == "pause", etat(w) .. " / " .. etat(u))
  w = charge("sans-joueur", {})
  w.passer(3)
  w.ordre({ id = "h", type = "mission-reprendre" })
  w.passer(3)
  w.liste_erreur = nil
  w.passer(5)
  porte("sans-joueur, un ordre avant le premier compte lu : « mission chargee » ne le defait pas", w.dit() == "h fait reprise" and etat(w) == "cours", w.dit() .. " / " .. etat(w))
end
do
  -- regle.txt manque ou ne se lit pas : dcs seulement au second tour de suite (A4)
  local function manque(secondes, contenu)
    local w = sous("jamais", { 2 })
    w.ordre({ id = "h", type = "mission-pause" })
    w.passer(20)
    local bon = lire(w.cmd .. "/regle.txt")
    if contenu then ecrire(w.cmd .. "/regle.txt", contenu) else os.remove(w.cmd .. "/regle.txt") end
    w.passer(secondes)
    ecrire(w.cmd .. "/regle.txt", bon)
    w.passer(3)
    return w
  end
  local w, u = manque(1.1), manque(1.1, "RRREGLE\t1\tjam")
  porte("jamais, une pause a la main puis une lecture ratee (absente, tronquee) : rien ne change", etat(w) == "pause" and etat(u) == "pause", etat(w) .. " / " .. etat(u))
  w = manque(3)
  porte("deux tours sans regle.txt : dcs ; la regle revenue est un changement", etat(w) == "cours", etat(w))
  w = sous("sans-joueur")
  w.passer(1)
  os.remove(w.cmd .. "/regle.txt")
  w.passer(1.1)
  w.joueurs = { 2 }
  w.pause = true
  w.passer(3)
  local a = etat(w)
  w = sous("jamais")
  local n = appels(w)
  os.remove(w.cmd .. "/regle.txt")
  w.passer(3)
  local m = appels(w)
  w.passer(10)
  porte("deux tours sans regle.txt : plus aucun appel ni moment", a == "pause" and appels(w) == m and m - n <= 3, a .. " / " .. (m - n) .. " / " .. (appels(w) - m))
  w = sous("jamais", { 2 })
  w.regle("dcs")
  w.passer(1.1)
  w.pause = true
  w.joueurs = {}
  w.passer(3)
  porte("une ligne qui dit dcs vaut tout de suite", etat(w) == "pause", etat(w))
end

-- ------------------------------------------------------------------ en panne (N6)
for _, c in ipairs({ { "setPause en panne", function(w) w.HE.DCS.setPause = function() error("en panne") end end },
                     { "setPause absente", function(w) w.HE.DCS.setPause = nil end },
                     { "getPause absente", function(w) w.HE.DCS.getPause = nil end } }) do
  local w = monde()
  c[2](w)
  w.regle("sans-joueur")
  w.passer(20)
  local une = lignes_auto(w)
  w.joueurs = { 2 }
  w.passer(3)
  w.joueurs = {}
  w.passer(3)
  w.ordre({ id = "a", type = "mission-relancer" })
  w.passer(3)
  porte(c[1] .. " : une ligne a dcs.log par mission, le pilotage continue", une == 1 and w.dit() == "a fait mission relancée" and lire(w.cmd .. "/vie.txt") ~= nil,
    "lignes " .. une .. " puis " .. lignes_auto(w) .. " ; " .. w.dit())
end

-- ================================================================== le depot et le retrait (1.13.0) : la liste de DCS
local function pose(w, nom)          -- un fichier dans le dossier Missions de l'instance
  local p = w.dir .. "/Missions/" .. nom
  ecrire(p, "miz")
  return p
end
local function depart(w, i)          -- serverSettings.lua : la mission de depart (la premiere a defaut), relu par le hook a l'instant
  w.reglages = w.reglages:gsub("listStartIndex = %-?%d+", "listStartIndex = " .. i)
  ecrire(w.dir .. "/Config/serverSettings.lua", w.reglages)
end
local function ajouter(w, id, nom) w.ordre({ id = id, type = "mission-ajouter", mission = nom, attendue = "", depuis = "" }) end
local function retirer(w, id, p) w.ordre({ id = id, type = "mission-retirer", mission = w.id(p), attendue = "", depuis = "" }) end
local function liste(w)
  local r = {}
  for i, p in ipairs(w.liste) do r[i] = p:match("[^/]*$") end
  return table.concat(r, ",")
end
local function chemins(w)          -- chemins.txt : l'en-tete, puis les lignes
  local l = {}
  for x in (lire(w.cmd .. "/chemins.txt") or ""):gmatch("[^\n]+") do l[#l + 1] = champs(x) end
  return l
end
local function gestes_liste(w) return (w.appels.missionlist_append or 0) + (w.appels.missionlist_delete or 0) end
local function rien_charge(w) return w.gestes() == 0 and w.cours == w.liste[1] end
local function sans_reste(w) return not w.existe("pris.txt") and not w.existe("ordre.txt") and not w.existe("prise.txt") end

do
  local w = monde()
  local n = pose(w, "Neuve Été.miz")
  ajouter(w, "a1", "Neuve Été.miz")
  w.passer(1.05)
  local c = chemins(w)
  porte("ajouter : un fichier neuf, a la fin de la liste, rien ne se charge ; chemins.txt et missions.txt a jour avant le resultat", w.dit() == "a1 fait mission ajoutée"
    and w.liste[4] == n and w.appels.missionlist_append == 1 and rien_charge(w) and sans_reste(w) and #c == 5 and c[5][1] == w.id(n) and c[5][2] == n
    and lire(w.cmd .. "/missions.txt"):find(w.id(n) .. TAB .. "Neuve Été", 1, true) ~= nil, w.dit() .. " ; " .. liste(w))
  ajouter(w, "a2", "Neuve Été.miz")
  w.passer(3)
  porte("ajouter : deja dans la liste, « fait » sans rien faire", w.dit() == "a1 fait mission ajoutée ; a2 fait mission ajoutée" and w.appels.missionlist_append == 1 and #w.liste == 4, w.dit())
end
do
  local w = monde()
  ajouter(w, "a", "Absente.miz")
  w.passer(3)
  porte("ajouter : fichier absent du disque", w.dit() == "a refuse mission introuvable" and gestes_liste(w) == 0 and sans_reste(w), w.dit())
  os.execute("mkdir -p '" .. w.dir .. "/Missions/Dossier.miz'")
  ajouter(w, "b", "Dossier.miz")
  w.passer(3)
  porte("ajouter : un dossier a la place du fichier", w.dit() == "a refuse mission introuvable ; b refuse mission introuvable" and gestes_liste(w) == 0, w.dit())
end
do
  local w = monde()
  ecrire(w.dir .. "/Ailleurs.miz", "miz")
  os.execute("mkdir -p '" .. w.dir .. "/Missions/sous'")
  pose(w, "sous/x.miz")
  local noms, dit = { "../Ailleurs.miz", "..\\Ailleurs.miz", "sous/x.miz", "sous\\x.miz", "C:x.miz", "..", "" }, {}
  for i, n in ipairs(noms) do
    ajouter(w, "s" .. i, n)
    w.passer(2.1)
    local r = w.resultats()
    dit[#dit + 1] = r[#r][2] .. " " .. r[#r][3]
  end
  porte("ajouter : un nom a separateur (ou « .. », vide) est refuse, rien n'est appele", table.concat(dit, ";") == ("refuse nom refusé;"):rep(#noms):sub(1, -2) and gestes_liste(w) == 0, table.concat(dit, ";"))
end
do
  local w = monde()
  pose(w, "Neuve.miz")
  w.ajout_sourd = true
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  porte("ajouter : la liste relue sans le chemin, « echec »", w.dit() == "a echec DCS n'a pas répondu" and w.appels.missionlist_append == 1 and #w.liste == 3 and sans_reste(w), w.dit())
end
for _, c in ipairs({ { "premiere", 1, "Bravo Été.miz,Charlie.miz" }, { "du milieu", 2, "Alpha.miz,Charlie.miz" }, { "derniere", 3, "Alpha.miz,Bravo Été.miz" } }) do
  local w = monde()
  w.arreter()
  w.passer(2)
  depart(w, c[2] == 1 and 3 or 1)
  local vise = w.liste[c[2]]
  retirer(w, "r", vise)
  w.passer(3)
  porte("retirer : la " .. c[1] .. ", a son index", w.dit() == "r fait retirée de la liste" and w.retires[1] == c[2] and #w.retires == 1 and liste(w) == c[3]
    and lire(vise) ~= nil and w.gestes() == 0 and sans_reste(w) and #chemins(w) == 3 and select(2, lire(w.cmd .. "/missions.txt"):gsub("\n", "")) == 3,
    w.dit() .. " ; index " .. tostring(w.retires[1]) .. " ; " .. liste(w))
end
do
  local w = monde()
  retirer(w, "r", w.liste[1])
  w.passer(3)
  porte("retirer : la mission en cours est refusee", w.dit() == "r refuse mission en cours" and gestes_liste(w) == 0 and #w.liste == 3 and sans_reste(w), w.dit())
  w.HE.DCS.getMissionFilename = nil
  retirer(w, "s", w.liste[1])
  w.passer(3)
  porte("retirer : la mission en cours, DCS ne disant pas son fichier : par son nom", w.dit() == "r refuse mission en cours ; s refuse mission en cours" and gestes_liste(w) == 0, w.dit())
end
do
  local w = monde()
  w.passer(12)
  w.arreter()
  w.passer(3)
  w.cours = w.liste[2]          -- DCS charge une autre mission de lui-meme : il l'annonce, aucune ne tourne
  retirer(w, "r", w.liste[2])
  w.passer(3)
  porte("retirer : la mission qui se charge est refusee", w.dit() == "r refuse mission en cours" and gestes_liste(w) == 0 and #w.liste == 3, w.dit())
  w.cours = w.liste[1]          -- mission arretee, DCS annonce encore la derniere jouee : il peut la recharger
  depart(w, 3)
  retirer(w, "s", w.liste[1])
  w.passer(3)
  porte("mission arretee, la derniere jouee, que DCS annonce, ne se retire pas", w.dit() == "r refuse mission en cours ; s refuse mission en cours" and gestes_liste(w) == 0 and #w.liste == 3, w.dit())
end
do
  local w = monde()
  w.retenir = true
  w.ordre({ id = "c", type = "mission-charger", mission = w.id(w.liste[2]) })
  w.passer(3)
  retirer(w, "r", w.liste[2])
  w.passer(20)
  porte("retirer pendant un chargement de la Ready Room : pas pris, efface a 15 s, rien n'est retire", w.dit() == "" and gestes_liste(w) == 0 and not w.existe("ordre.txt"), w.dit())
end
do
  local w = monde()
  retirer(w, "r", w.dir .. "/miz/Inconnue.miz")
  w.passer(3)
  porte("retirer : introuvable", w.dit() == "r refuse mission introuvable" and gestes_liste(w) == 0, w.dit())
end
do
  local w = monde()
  os.execute("mkdir -p '" .. w.dir .. "/miz/autre'")
  local b = w.dir .. "/miz/autre/Bravo Été.miz"
  ecrire(b, "miz")
  w.liste[4] = b
  retirer(w, "r", b)
  w.passer(3)
  porte("retirer : deux missions de meme nom dans deux dossiers, une seule s'en va", w.dit() == "r fait retirée de la liste" and w.retires[1] == 4 and #w.liste == 3
    and w.liste[2] == w.dir .. "/miz/Bravo Été.miz", w.dit() .. " ; " .. liste(w))
  w.liste[4] = w.liste[2]
  retirer(w, "s", w.liste[2])
  w.passer(3)
  porte("retirer : un chemin en double dans la liste, les deux s'en vont, du dernier au premier", w.resultats()[2][2] == "fait" and w.retires[2] == 4 and w.retires[3] == 2
    and liste(w) == "Alpha.miz,Charlie.miz", w.dit() .. " ; " .. liste(w))
end
for _, c in ipairs({ { "la liste relue porte encore le chemin", function(w) w.retrait_sourd = true end }, { "la liste relue a perdu une autre mission", function(w) w.retrait_de_trop = true end } }) do
  local w = monde()
  c[2](w)
  retirer(w, "r", w.liste[2])
  w.passer(3)
  porte("retirer : " .. c[1] .. ", « echec »", w.dit() == "r echec DCS n'a pas répondu" and sans_reste(w), w.dit() .. " ; " .. liste(w))
end
for _, c in ipairs({ { "missionlist_append", "mission-ajouter" }, { "missionlist_get", "mission-ajouter" }, { "missionlist_delete", "mission-retirer" }, { "missionlist_get", "mission-retirer" } }) do
  local w = monde()
  pose(w, "Neuve.miz")
  w.HE.net[c[1]] = nil
  if c[2] == "mission-ajouter" then ajouter(w, "a", "Neuve.miz") else retirer(w, "a", w.liste[2]) end
  w.passer(3)
  porte("echec : " .. c[1] .. " absente (" .. c[2] .. ")", w.dit() == "a echec commande absente de cette version de DCS" and w.gestes() == 0 and sans_reste(w), w.dit())
end
do
  local w = monde()
  pose(w, "Neuve.miz")
  w.HE.net.missionlist_append = function() error("en panne") end
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  porte("echec : missionlist_append leve une erreur, une ligne a dcs.log", w.dit() == "a echec DCS n'a pas répondu" and w.erreurs() == 1 and sans_reste(w), w.dit())
end
do
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  w.arreter()
  w.passer(3)
  w.ordre({ id = "c", type = "mission-charger", mission = w.id(n) })
  w.passer(3)
  local cfg = w.demarrage_cfg or {}
  porte("« Charger » mission arretee, sur une mission ajoutee : la liste de DCS, le reste du fichier, rien d'ecrit", w.resultats()[2][2] == "fait" and w.cours == n
    and cfg.listStartIndex == 4 and #cfg.missionList == 4 and cfg.missionList[4] == n and cfg.name == "Serveur" and cfg.password == "secret"
    and lire(w.dir .. "/Config/serverSettings.lua") == w.reglages, w.dit())
end
do
  local w = monde()
  ecrire(w.cmd .. "/ferme.txt", "RRFERME" .. TAB .. "1" .. TAB .. iso(w.t) .. TAB .. "fin\n")
  pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  porte("dossier ferme : ni ajout ni retrait", w.dit() == "" and gestes_liste(w) == 0 and w.existe("ordre.txt"), w.dit())
end
do
  -- un geste sur la liste ne ferme pas la tenue de la pause automatique
  local w = sous("jamais", { 2 })
  w.regle("sans-joueur")
  w.joueurs = {}
  w.passer(2)
  pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(1.05)
  w.pause = false
  w.passer(2)
  porte("un ajout ne ferme pas la tenue de la pause automatique", w.dit() == "a fait mission ajoutée" and w.pause == true, w.dit() .. " / " .. etat(w))
end
do
  -- sans ordre, les appels a DCS sont ceux d'avant : ni ajout ni retrait, chemins.txt tient dans la lecture de la liste
  local w = monde()
  local g0, f0 = w.appels.missionlist_get, w.appels.getMissionFilename          -- le premier releve, hors mission, lit le fichier annonce
  w.passer(60)
  local t = lire(w.cmd .. "/chemins.txt")
  local c = chemins(w)
  porte("chemins.txt : en cours et son chemin, puis id et chemin ; jamais a dcs.log", c[1][1] == "RRCHEMINS" and c[1][3] == w.id(w.liste[1]) and c[1][4] == w.liste[1] and #c == 4
    and c[3][1] == w.id(w.liste[2]) and c[3][2] == w.liste[2] and not table.concat(w.lignes, "\n"):find("/miz/", 1, true), (t or ""):gsub("\n", " | "))
  porte("sans ordre de depot ni de retrait : aucun appel de plus en mission", gestes_liste(w) == 0 and w.gestes() == 0 and w.appels.missionlist_get - g0 == w.appels.getMissionFilename - f0,
    "missionlist_get +" .. (w.appels.missionlist_get - g0) .. ", getMissionFilename +" .. (w.appels.getMissionFilename - f0))
  w.arreter()
  w.passer(12)
  porte("chemins.txt : sans mission, en cours vide", chemins(w)[1][3] == "" and chemins(w)[1][4] == "")
end
do
  local noms = {}
  for i = 1, 105 do noms[i] = string.format("m%03d.miz", i) end
  local w = monde({ missions = noms })
  porte("chemins.txt : toute la liste, au-dela des 100 de missions.txt", #chemins(w) == 106, #chemins(w))
end

-- ================================================================== ce que DCS ne garde pas : commande\liste.txt
local function notes(w)          -- "etat nom [ou]" de chaque ligne de liste.txt
  local r = {}
  for l in (lire(w.cmd .. "/liste.txt") or ""):gmatch("[^\n]+") do
    local c = champs(l)
    if c[1] == "RRLISTE" and c[6] == "fin" then r[#r + 1] = (c[3] .. " " .. c[4]:match("[^/]*$") .. " " .. c[5]):gsub(" $", "") end
  end
  return table.concat(r, " ; ")
end
local function ligne_note(etat, cible, ou) return table.concat({ "RRLISTE", "1", etat, cible, ou or "", "fin" }, TAB) .. "\n" end
-- DCS relance : la liste revient celle des reglages (DCS n'a rien ecrit), le dossier commande et les fichiers restent
local function relance(w, o)
  o = o or {}
  o.dir = w.dir
  o.depart = o.depart or math.floor(w.t) + 100          -- un autre lancement
  return monde(o)
end
local function parti(w, p) ecrire(w.cmd .. "/parti.txt", "RRPARTI" .. TAB .. "1" .. TAB .. p .. TAB .. "fin\n") end
local function appels_liste(w) return (w.appels.missionlist_append or 0) .. "/" .. (w.appels.missionlist_delete or 0) end

do
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  local apres_ajout = notes(w)
  local b = w.liste[2]
  retirer(w, "r", b)
  w.passer(3)
  porte("liste.txt, une ligne par changement ; rien a dcs.log", apres_ajout == "ajoutee Neuve.miz" and notes(w) == "ajoutee Neuve.miz ; retiree Bravo Été.miz reste"
    and not w.existe("liste.avant") and not w.existe("liste.txt.tmp") and not table.concat(w.lignes, "\n"):find("Neuve", 1, true), notes(w))
  local x = relance(w)
  porte("apres une relance de DCS : un ajout et un retrait, les deux refaits au premier tour", liste(x) == "Alpha.miz,Charlie.miz,Neuve.miz" and appels_liste(x) == "1/1" and x.gestes() == 0
    and lire(x.cmd .. "/missions.txt"):find("Neuve", 1, true) ~= nil and not lire(x.cmd .. "/missions.txt"):find("Bravo", 1, true) and lire(x.dir .. "/Config/serverSettings.lua") == x.reglages, liste(x) .. " ; " .. appels_liste(x))
  x.relire_noyau()
  x.passer(3)
  porte("la mission suivante, sans relancer DCS : rien ne se refait", appels_liste(x) == "1/1" and liste(x) == "Alpha.miz,Charlie.miz,Neuve.miz"
    and lire(x.cmd .. "/lancement.txt"):match("^RRLANCEMENT\t1\tinstant\t%d+\tfin\n$") ~= nil, appels_liste(x))
  local y = relance(w, { avant = function(m) m.liste = { m.liste[1], m.liste[3], n } end })
  porte("la liste deja ecrite par un autre (DCSServerBot) : rien a refaire, pas de doublon", appels_liste(y) == "0/0" and liste(y) == "Alpha.miz,Charlie.miz,Neuve.miz", appels_liste(y))
  local z = relance(w, { missions = { M2, M1, M3 } })
  porte("la mission en cours est une « retiree » : jamais retiree pendant qu'elle tourne", appels_liste(z) == "1/0" and liste(z) == "Bravo Été.miz,Alpha.miz,Charlie.miz,Neuve.miz"
    and notes(z) == "ajoutee Neuve.miz ; retiree Bravo Été.miz reste", liste(z) .. " ; " .. notes(z))
  z.demarrer(z.liste[2])
  z.passer(3)
  porte("elle se retire au debut de la suivante (ce qui restait a finir)", appels_liste(z) == "1/1" and liste(z) == "Alpha.miz,Charlie.miz,Neuve.miz", liste(z))
  z.relire_noyau()
  z.passer(3)
  porte("fini, la mission d'apres ne refait rien", appels_liste(z) == "1/1", appels_liste(z))
  os.remove(n)
  local v = relance(w)
  porte("un fichier ajoute disparu du disque : la ligne s'oublie", appels_liste(v) == "0/1" and notes(v) == "retiree Bravo Été.miz reste", notes(v) .. " ; " .. appels_liste(v))
end
for _, c in ipairs({ { "retrait seul", function(w) retirer(w, "r", w.liste[3]) end, "Alpha.miz,Bravo Été.miz", "0/1" },
                     { "ajout seul", function(w) pose(w, "Neuve.miz") ajouter(w, "a", "Neuve.miz") end, "Alpha.miz,Bravo Été.miz,Charlie.miz,Neuve.miz", "1/0" } }) do
  local w = monde()
  c[2](w)
  w.passer(3)
  local x = relance(w)
  porte("apres une relance de DCS, un " .. c[1], liste(x) == c[3] and appels_liste(x) == c[4], liste(x))
end
do
  local w = monde()
  local b = w.liste[2]
  retirer(w, "r", b)
  w.passer(3)
  parti(w, b)          -- la tache a mis le fichier a la corbeille
  os.remove(b)
  w.passer(2)
  porte("la tache dit ou le fichier a fini", notes(w) == "retiree Bravo Été.miz corbeille" and not w.existe("parti.txt") and not w.existe("parti.pris"), notes(w))
  local x = relance(w, { avant = function() os.remove(b) end })
  porte("a la corbeille, fichier absent : le retrait tient", liste(x) == "Alpha.miz,Charlie.miz" and appels_liste(x) == "0/1" and notes(x) == "retiree Bravo Été.miz corbeille", liste(x))
  ecrire(b, "miz")          -- l'administrateur le remet a sa place
  local y = relance(w)
  porte("un fichier sorti de la corbeille : on ne le contredit pas, la ligne s'oublie", liste(y) == "Alpha.miz,Bravo Été.miz,Charlie.miz" and appels_liste(y) == "0/0" and notes(y) == "", notes(y) .. " ; " .. liste(y))
end
do
  local w = monde()
  local b = w.liste[2]
  retirer(w, "r", b)
  w.passer(3)
  local x = relance(w)
  porte("« retiree, fichier reste en place » tient, fichier present", liste(x) == "Alpha.miz,Charlie.miz" and notes(x) == "retiree Bravo Été.miz reste", liste(x))
  w.arreter()
  w.passer(2)
  parti(w, w.dir .. "/miz/Autre.miz")
  w.passer(2)
  porte("un autre fichier parti ne change rien a la ligne", notes(w) == "retiree Bravo Été.miz reste" and not w.existe("parti.txt"), notes(w))
end
do
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  retirer(w, "r", n)
  w.passer(3)
  local une = notes(w)
  local x = relance(w)
  porte("ajoutee puis supprimee : une seule ligne, rien ne revient", une == "retiree Neuve.miz reste" and appels_liste(x) == "0/0" and liste(x) == "Alpha.miz,Bravo Été.miz,Charlie.miz", une)
  ajouter(x, "b", "Neuve.miz")
  x.passer(3)
  local y = relance(w)
  porte("supprimee puis deposee : le dernier geste l'emporte", notes(x) == "ajoutee Neuve.miz" and appels_liste(y) == "1/0" and liste(y):find("Neuve", 1, true) ~= nil, notes(x) .. " ; " .. liste(y))
end
for _, c in ipairs({ { "designee par listStartIndex", "listStartIndex = 2", 2 }, { "listStartIndex absent : la premiere", "", 1 }, { "listStartIndex hors de la liste : la premiere", "listStartIndex = 99", 1 } }) do
  local w = monde()
  w.arreter()
  w.passer(2)
  ecrire(w.dir .. "/Config/serverSettings.lua", (w.reglages:gsub("listStartIndex = 1,", c[2] == "" and "" or (c[2] .. ","))))
  retirer(w, "r", w.liste[c[3]])
  w.passer(3)
  porte("la mission de depart, " .. c[1], w.dit() == "r refuse mission de départ du serveur" and gestes_liste(w) == 0 and #w.liste == 3 and not w.existe("liste.txt"), w.dit())
end
for _, c in ipairs({ { "illisible", "cfg = {" }, { "sans table cfg", "autre = 1\n" }, { "absent", false } }) do
  local w = monde()
  if c[2] then ecrire(w.dir .. "/Config/serverSettings.lua", c[2]) else os.remove(w.dir .. "/Config/serverSettings.lua") end
  retirer(w, "r", w.liste[2])
  w.passer(3)
  porte("reglages du serveur, fichier " .. c[1], w.dit() == "r echec réglages du serveur illisibles" and gestes_liste(w) == 0 and not w.existe("liste.txt"), w.dit())
end
do
  local w = monde()
  w.passer(12)
  local avant = appels_liste(w) .. " " .. w.appels.missionlist_get
  local function compte(contenu)
    local x = relance(w, { avant = function(m)
      os.remove(m.cmd .. "/liste.txt")
      if contenu then ecrire(m.cmd .. "/liste.txt", contenu) end
    end })
    return appels_liste(x) .. " " .. x.appels.missionlist_get .. "/" .. x.appels.getMissionFilename
  end
  local absent, vide, tronque = compte(nil), compte(""), compte("RRLISTE" .. TAB .. "1" .. TAB .. "retiree" .. TAB .. w.liste[2] .. TAB .. "re")
  porte("liste.txt absent, vide ou tronque : aucun appel a DCS de plus", absent == vide and vide == tronque and absent:match("^0/0 ") ~= nil, absent .. " | " .. vide .. " | " .. tronque)
  local juste = compte(ligne_note("retiree", w.dir .. "/miz/Ailleurs.miz", "reste"))
  porte("un etat deja juste ne coute qu'une lecture de la liste", tonumber(juste:match("^0/0 (%d+)/")) == tonumber(absent:match("^0/0 (%d+)/")) + 1, juste .. " contre " .. absent)
end
for _, c in ipairs({ { "liste.avant", "a echec fichier non écrit" }, { "liste.txt", "a echec fichier non écrit" } }) do
  local w = monde()
  pose(w, "Neuve.miz")
  os.execute("mkdir -p '" .. w.cmd .. "/" .. c[1] .. ".tmp'")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  porte("" .. c[1] .. " ne s'ecrit pas : « echec », aucun geste", w.dit() == c[2] and gestes_liste(w) == 0 and #w.liste == 3 and notes(w) == "", w.dit())
end
for _, c in ipairs({ { "l'ajout sans effet", function(w) w.ajout_sourd = true end, "ajouter" }, { "l'ajout leve une erreur", function(w) w.HE.net.missionlist_append = function() error("panne") end end, "ajouter" },
                     { "le retrait sans effet", function(w) w.retrait_sourd = true end, "retirer" } }) do
  local w = monde()
  retirer(w, "r0", w.liste[3])
  w.passer(3)
  c[2](w)
  if c[3] == "ajouter" then pose(w, "Neuve.miz") ajouter(w, "a", "Neuve.miz") else retirer(w, "a", w.liste[2]) end
  w.passer(3)
  porte("geste en echec, " .. c[1] .. " : l'inscription est defaite", w.resultats()[2][2] == "echec" and notes(w) == "retiree Charlie.miz reste" and not w.existe("liste.avant"), w.dit() .. " ; " .. notes(w))
end
do
  -- DCS tue entre l'inscription et le geste : liste.avant est la, pris.txt a l'etape "liste"
  local w = monde()
  retirer(w, "r0", w.liste[3])
  w.passer(3)
  local avant = lire(w.cmd .. "/liste.txt")
  local n = pose(w, "Neuve.miz")
  ecrire(w.cmd .. "/liste.avant", avant)
  ecrire(w.cmd .. "/liste.txt", avant .. ligne_note("ajoutee", "Neuve.miz"))
  local p = { "RRPRIS", "1", "a9", "mission-ajouter", "liste", iso(w.t), "", "", "1", "Neuve.miz", "", "", "", "0", "", "", "", "", "", "", "fin" }
  ecrire(w.cmd .. "/pris.txt", table.concat(p, TAB) .. "\n")
  local x = relance(w)
  porte("DCS tue entre l'inscription et le geste : defaite au demarrage, rien n'est rejoue", notes(x) == "retiree Charlie.miz reste" and (x.appels.missionlist_append or 0) == 0
    and not x.existe("liste.avant") and not x.existe("pris.txt") and liste(x) == "Alpha.miz,Bravo Été.miz", notes(x) .. " ; " .. liste(x))
end
do
  local w = monde()
  local b = w.liste[2]
  retirer(w, "r", b)
  w.passer(3)
  local x = relance(w, { avant = function(m) m.liste = { m.liste[1], b, m.liste[3], b } end })
  porte("un chemin en double dans la liste se retire partout", liste(x) == "Alpha.miz,Charlie.miz" and appels_liste(x) == "0/2", liste(x) .. " ; " .. appels_liste(x))
end
do
  local w = monde()
  retirer(w, "r", w.liste[2])
  w.passer(3)
  local x = relance(w, { avant = function(m) ecrire(m.cmd .. "/ferme.txt", "RRFERME" .. TAB .. "1" .. TAB .. iso(0) .. TAB .. "fin\n") end })
  porte("dossier ferme : rien n'est refait, liste.txt reste", appels_liste(x) == "0/0" and #x.liste == 3 and notes(x) == "retiree Bravo Été.miz reste", appels_liste(x))
  os.remove(x.cmd .. "/ferme.txt")
  x.relire_noyau()
  x.passer(3)
  porte("rouvert avant d'avoir ete refait : le changement se refait a la mission suivante", liste(x) == "Alpha.miz,Charlie.miz", liste(x))
end
do
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  local x = relance(w, { mission = false })
  x.passer(5)
  local sans = appels_liste(x)
  x.demarrer(x.liste[1])
  x.passer(3)
  porte("sans mission rien n'est refait ; au debut de la mission, au premier tour", sans == "0/0" and appels_liste(x) == "1/0", sans .. " puis " .. appels_liste(x))
  local y = relance(w, { mission = false })
  y.demarrer(y.liste[1])
  retirer(y, "r", n)
  y.passer(3)
  porte("avant tout ordre : un retrait depose avant le premier tour trouve la mission refaite", y.resultats()[#y.resultats()][2] == "fait" and appels_liste(y) == "1/1", y.dit())
end


-- ================================================================== vivre avec DCSServerBot
local function bot(w)
  os.execute("mkdir -p '" .. w.dir .. "/Scripts/Hooks'")
  ecrire(w.dir .. "/Scripts/Hooks/DCSServerBotGameGui.lua", "-- bot\n")
end
do
  -- rien ne se retire la ou DCSServerBot est pose
  local w = monde()
  bot(w)
  retirer(w, "r", w.liste[2])
  w.passer(3)
  porte("DCSServerBot pose : retirer est refuse avant tout geste", w.dit() == "r refuse liste gérée par DCSServerBot" and gestes_liste(w) == 0 and #w.liste == 3
    and not w.existe("liste.txt") and lire(w.liste[2]) ~= nil and sans_reste(w), w.dit())
  retirer(w, "s", w.liste[1])
  w.passer(3)
  porte("meme la mission en cours : le meme refus", w.resultats()[2][3] == "liste gérée par DCSServerBot" and gestes_liste(w) == 0, w.dit())
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  porte("deposer reste permis", w.resultats()[3][2] == "fait" and w.liste[4] == n and notes(w) == "ajoutee Neuve.miz", w.dit())
  local x = relance(w)
  porte("l'ajoutee se refait au lancement suivant", appels_liste(x) == "1/0" and liste(x):find("Neuve", 1, true) ~= nil, liste(x))
end
do
  local w = monde()
  retirer(w, "r", w.liste[2])
  w.passer(3)
  bot(w)
  local x = relance(w)
  porte("une « retiree » en attente, DCSServerBot pose : oubliee au lancement, jamais rejouee", appels_liste(x) == "0/0" and #x.liste == 3 and notes(x) == "", notes(x) .. " ; " .. liste(x))
end
do
  local w = monde()
  retirer(w, "r", w.liste[2])
  w.passer(3)
  bot(w)
  w.passer(12)
  porte("DCSServerBot pose en cours de session : la « retiree » s'oublie a la lecture de la liste", notes(w) == "" and #w.liste == 2, notes(w))
end
do
  -- le dernier geste l'emporte, de qui qu'il vienne
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  local b = w.liste[2]
  retirer(w, "r", b)
  w.passer(3)
  local x = relance(w)
  local nx = x.liste[#x.liste]
  table.remove(x.liste)          -- un tiers ote l'ajoutee
  x.passer(12)
  porte("une « ajoutee » otee par un tiers s'oublie, rien n'est rejoue", nx == n and notes(x) == "retiree Bravo Été.miz reste" and appels_liste(x) == "1/1", notes(x))
  table.insert(x.liste, 2, b)          -- un tiers remet la retiree
  x.passer(12)
  porte("une « retiree » remise par un tiers s'oublie, rien n'est retire", notes(x) == "" and not x.existe("liste.txt") and appels_liste(x) == "1/1" and #x.liste == 3, notes(x))
  local y = relance(w)
  porte("DCS relance ensuite : ni l'une ne revient ni l'autre ne s'en va", appels_liste(y) == "0/0" and liste(y) == "Alpha.miz,Bravo Été.miz,Charlie.miz", liste(y))
end
do
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  w.liste[#w.liste] = w.dir .. "/miz/Tiers.miz"          -- un tiers la remplace : la liste n'est pas celle du fichier
  w.relire_noyau()
  w.passer(12)
  porte("mission suivante sans relance, une « ajoutee » otee entre elles : rien ne se refait, elle ne revient pas", appels_liste(w) == "1/0" and notes(w) == "", appels_liste(w) .. " ; " .. notes(w))
end
do
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  local x = relance(w, { avant = function(m)
    local f = m.dir .. "/Scripts/ReadyRoom/readyroom_agent_noyau.lua"
    ecrire(f, (lire(f):gsub('RR_VERSION = "1%.14%.0"', 'RR_VERSION = "1.14.0-a"')))
  end })
  local avant = appels_liste(x)
  x.liste[#x.liste] = x.dir .. "/miz/Tiers.miz"
  ecrire(x.dir .. "/Scripts/ReadyRoom/readyroom_agent_noyau.lua", assert(lire(noyau_src)))          -- mise a jour de l'agent en cours de session
  x.relire_noyau()
  x.passer(3)
  porte("une mise a jour de l'agent en cours de session ne refait rien", avant == "1/0" and appels_liste(x) == "1/0" and x.erreurs() == 0, avant .. " puis " .. appels_liste(x))
end
do
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  local x = relance(w, { avant = function(m) m.ajout_au_refus = true end, mission = false })
  x.ajout_sourd = true
  x.demarrer(x.liste[1])
  x.passer(3)
  local reste = notes(x)
  x.ajout_sourd = false
  x.relire_noyau()
  x.passer(3)
  porte("un ajout qui n'a pas pu se faire ne s'oublie pas et se finit au debut de la suivante", reste == "ajoutee Neuve.miz" and liste(x):find("Neuve", 1, true) ~= nil
    and appels_liste(x) == "2/0", reste .. " ; " .. appels_liste(x))
end
-- ce que serverSettings.lua porte deja
local function reglages_de(m, chemins_)
  local t = { "cfg = {", "  listStartIndex = 1,", "  missionList = {" }
  for i, p in ipairs(chemins_) do t[#t + 1] = string.format("    [%d] = %q,", i, p) end
  t[#t + 1] = "  },"
  t[#t + 1] = "}"
  ecrire(m.dir .. "/Config/serverSettings.lua", table.concat(t, "\n") .. "\n")
end
for _, c in ipairs({ { "lisible", false }, { "illisible", true } }) do
  local w = monde()
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  local b = w.liste[2]
  retirer(w, "r", b)
  w.passer(3)
  local x = relance(w, { avant = function(m)
    if c[2] then ecrire(m.dir .. "/Config/serverSettings.lua", "cfg = {")
    else reglages_de(m, { m.liste[1], m.liste[3], n }) end
    -- la liste en memoire ne dit pas ce que le fichier dit : seul le fichier est juge ici
  end })
  if c[2] then
    porte("serverSettings.lua illisible : rien ne s'oublie a ce titre", appels_liste(x) == "1/1" and notes(x) == "ajoutee Neuve.miz ; retiree Bravo Été.miz reste", notes(x) .. " ; " .. appels_liste(x))
  else
    porte("serverSettings.lua porte deja l'« ajoutee » et plus la « retiree » : les deux s'oublient, aucun geste", appels_liste(x) == "0/0" and notes(x) == "", notes(x) .. " ; " .. appels_liste(x))
  end
end
do
  -- une mission n'est dite qu'une fois
  local w = monde()
  w.liste[4] = w.liste[2]
  w.passer(12)
  local c = chemins(w)
  local m = select(2, lire(w.cmd .. "/missions.txt"):gsub("\n", ""))
  porte("un doublon dans la liste de DCS : une ligne dans missions.txt et dans chemins.txt", #c == 4 and m == 4 and #w.liste == 4, "chemins " .. #c .. ", missions " .. m)
end


-- ================================================================== la relecture
-- un ajout (Neuve) et un retrait (Bravo) en vigueur ; rend le monde, les chemins, et la liste du fichier (celle d'avant ces gestes)
local function deux_changements()
  local w = monde()
  local fichier = { w.liste[1], w.liste[2], w.liste[3] }
  local n = pose(w, "Neuve.miz")
  ajouter(w, "a", "Neuve.miz")
  w.passer(3)
  retirer(w, "r", w.liste[2])
  w.passer(3)
  return w, n, fichier
end
local NOTES = "ajoutee Neuve.miz ; retiree Bravo Été.miz reste"
do
  local w, n, f = deux_changements()
  local x = relance(w, { avant = function(m) m.liste[#m.liste + 1] = m.dir .. "/miz/Tiers.miz" end })          -- sa liste n'est pas le fichier : seul l'instant
  porte("DCS relance, reconnu a l'instant de lancement", liste(x) == "Alpha.miz,Charlie.miz,Tiers.miz,Neuve.miz" and appels_liste(x) == "1/1", liste(x))
end
for _, c in ipairs({ { "liste relue du fichier", false }, { "la meme, une mission du fichier absente du disque", true } }) do
  local w, n, f = deux_changements()
  w.passer(12)
  w.arreter()                                                  -- le serveur s'arrete
  w.liste = { f[1], f[2], f[3] }                               -- DCS relit serverSettings.lua, sans etre relance
  if c[2] then os.remove(f[3]) w.liste[3] = nil end
  w.passer(25)                                                 -- des lectures de la liste hors mission : rien ne s'oublie
  local entre = notes(w)
  w.demarrer(w.liste[1])
  w.passer(12)
  porte("serveur arrete puis redemarre, " .. c[1] .. " : tout se refait", entre == NOTES and notes(w) == NOTES
    and liste(w) == (c[2] and "Alpha.miz,Neuve.miz" or "Alpha.miz,Charlie.miz,Neuve.miz"), liste(w) .. " ; " .. notes(w))
end
do
  local w, n, f = deux_changements()
  local avant = lire(w.cmd .. "/lancement.txt")
  w.decale = 600                                               -- l'horloge du PC avance de 10 min en cours de session
  w.relire_noyau()
  w.passer(12)
  local apres = lire(w.cmd .. "/lancement.txt")
  local a1 = appels_liste(w)
  w.relire_noyau()
  w.passer(12)
  porte("horloge du PC decalee de 10 min : au pire tout se refait une fois, rien ne change dans la liste", apres ~= avant and lire(w.cmd .. "/lancement.txt") == apres
    and appels_liste(w) == a1 and a1 == "1/1" and liste(w) == "Alpha.miz,Charlie.miz,Neuve.miz" and notes(w) == NOTES, appels_liste(w) .. " ; " .. notes(w))
end
do
  local w, n, f = deux_changements()
  local source
  local x = relance(w, { mission = false, avant = function(m)
    local p = m.dir .. "/Scripts/ReadyRoom/readyroom_agent_noyau.lua"
    source = lire(p)
    os.remove(p)
  end })
  ecrire(x.dir .. "/Scripts/ReadyRoom/readyroom_agent_noyau.lua", source)
  x.demarrer(x.liste[1])
  x.passer(12)
  porte("noyau absent au lancement de DCS : tout se refait a la premiere mission, rien ne s'oublie", liste(x) == "Alpha.miz,Charlie.miz,Neuve.miz" and notes(x) == NOTES, liste(x) .. " ; " .. notes(x))
end
for _, cas in ipairs({ { "rechargement de la meme", 2 }, { "chargement d'une autre", 3 } }) do
  local w = monde()
  w.arreter()
  w.demarrer(w.liste[2])
  w.passer(3)
  w.cb.onSimulationStop()                                      -- DCS quitte la mission
  w.cours = w.liste[cas[2]]                                    -- et annonce le fichier qu'il charge
  depart(w, 1)
  retirer(w, "r", w.cours)
  w.passer(2)
  porte("retirer pendant le " .. cas[1] .. " : refuse", w.dit() == "r refuse mission en cours" and gestes_liste(w) == 0, w.dit())
end
do
  local w = monde()
  w.passer(3)
  w.arreter()
  w.passer(3)
  w.cours = w.liste[3]                                         -- DCS charge une mission : aucune ne tourne
  w.passer(2)
  local c = chemins(w)
  local m = champs(lire(w.cmd .. "/missions.txt"):match("^[^\n]*"))
  porte("hors mission, chemins.txt dit en cours le fichier que DCS annonce ; missions.txt non", c[1][3] == w.id(w.liste[3]) and c[1][4] == w.liste[3] and m[3] == "", tostring(c[1][4]) .. " ; en_cours « " .. tostring(m[3]) .. " »")
  w.cours = nil
  w.passer(2)
  porte("DCS n'annonce plus rien : plus rien en cours", chemins(w)[1][3] == "" and chemins(w)[1][4] == "")
end
do
  local w = monde()
  retirer(w, "r", w.liste[2])
  w.passer(3)
  porte("le detail du hook pour un retrait est neutre", w.dit() == "r fait retirée de la liste", w.dit())
end

-- ------------------------------------------------------------------ l'arret de la machine (1.14.0), cote hook : machine.txt
do
local TEXTE = "Arrêt de la machine"
local function maintenant(w) return math.floor(w.t + 1e-6) end
local function machine(w, etape, o)          -- machine.txt comme la tache la pose
  o = o or {}
  local instant = maintenant(w) - (o.age or 0)
  local l = table.concat({ "RRMACHINE", "1", etape, iso(instant), iso(instant + (o.dans or 0)), o.texte or TEXTE, "fin" }, TAB) .. "\n"
  ecrire(w.cmd .. "/machine.tmp", l)
  os.remove(w.cmd .. "/machine.txt")
  os.rename(w.cmd .. "/machine.tmp", w.cmd .. "/machine.txt")
  return l
end
local function dits(w)          -- les temps restants annonces, dans l'ordre, chat et ecran d'accord
  local c, e = {}, {}
  for _, m in ipairs(w.chat) do c[#c + 1] = m.m:match("(%d+:%d%d)$") end
  for _, m in ipairs(w.ecran) do e[#e + 1] = m.m:match("(%d+:%d%d)$") end
  local a, b = table.concat(c, " "), table.concat(e, " ")
  if a ~= b then return "chat " .. a .. " / ecran " .. b end
  return a
end
local function fermetures(w) return (w.appels.stop_game or 0) .. "/" .. (w.appels.exitProcess or 0) end
local function journal(w, motif)
  local n = 0
  for _, l in ipairs(w.lignes) do if l:find(motif, 1, true) then n = n + 1 end end
  return n
end
local function avec_joueur(o)
  local w = monde(o)
  w.joueurs = { 2 }
  return w
end

do
  local w = avec_joueur()
  machine(w, "preavis", { dans = 300 })
  w.passer(1.2)
  local a = dits(w)
  local texte = w.chat[1] and w.chat[1].m or ""
  w.passer(310)
  porte("preavis de 5 min : annonce a la lecture, a 1:00 et a 0:10, rien d'autre ne bouge", a:match("^[45]:%d%d$") and dits(w) == a .. " 1:00 0:10"
    and texte:sub(1, #TEXTE) == TEXTE and fermetures(w) == "0/0" and w.gestes() == 0 and w.existe("machine.txt"), dits(w) .. " ; " .. fermetures(w))
end
do
  local w = avec_joueur()
  machine(w, "preavis", { dans = 60 })
  w.passer(70)
  porte("preavis de 60 s : la lecture puis 0:10, sans second 1:00", dits(w) == "1:00 0:10", dits(w))
end
do
  local w = monde()
  machine(w, "preavis", { dans = 300 })
  w.passer(100)
  local vide = #w.chat
  w.joueurs = { 2 }
  w.passer(2)
  local arrive = dits(w)
  w.joueurs = { 2, 3 }
  w.passer(5)
  local second = dits(w)
  w.joueurs = {}
  w.passer(3)
  w.joueurs = { 4 }
  w.passer(2)
  porte("preavis, instance vide : rien ; un joueur arrive : annonce ; un second : rien ; revenu vide puis habite : annonce", vide == 0 and arrive:match("^3:%d%d$")
    and second == arrive and dits(w):match("^3:%d%d 3:%d%d$"), vide .. " ; " .. dits(w))
  w.passer(200)
  porte("apres une arrivee, 1:00 et 0:10 suivent", dits(w):match("^3:%d%d 3:%d%d 1:00 0:10$"), dits(w))
end
do
  local w = monde()
  machine(w, "preavis", { dans = 120 })
  w.passer(130)
  porte("preavis sans personne : aucune annonce aux seuils non plus", dits(w) == "", dits(w))
end
do
  local w = avec_joueur()
  machine(w, "preavis", { dans = 300 })
  w.passer(100)
  w.arreter()
  w.demarrer(w.liste[2])          -- le noyau est relu
  w.passer(2)
  local a = dits(w)
  w.passer(210)
  porte("changement de mission pendant le preavis : le noyau relu reprend (annonce, puis 1:00 et 0:10)", a:match("^[45]:%d%d 3:%d%d$")
    and dits(w) == a .. " 1:00 0:10" and fermetures(w) == "0/0", dits(w))
end
do
  local w = avec_joueur()
  w.ordre({ id = "c1", type = "mission-charger", mission = w.id(w.liste[2]), preavis = 30, texte = "Changement" })
  w.passer(2)
  local avant = lire(w.cmd .. "/pris.txt")
  machine(w, "preavis", { dans = 300 })
  w.passer(3)
  local pendant = lire(w.cmd .. "/pris.txt")
  w.passer(32)
  porte("un ordre de mission en preavis ne bouge pas", avant ~= nil and pendant == avant and w.dit() == "c1 fait mission chargée", w.dit())
end
do
  local w = avec_joueur()
  machine(w, "preavis", { dans = 300 })
  w.passer(3)
  os.remove(w.cmd .. "/machine.txt")          -- annule : la tache efface
  w.passer(300)
  porte("machine.txt efface : plus aucune annonce", #w.chat == 1 and fermetures(w) == "0/0", dits(w))
end

local function rrlog(w)
  local p = io.popen("cat '" .. w.dir .. "'/Logs/ReadyRoom/*.rrlog 2>/dev/null")
  local t = p:read("*a")
  p:close()
  return t
end
local function lignes_F(t) return select(2, ("\n" .. t):gsub("\nF\t[^\n]*\tfin\t", "")) end
local function enregistre()          -- un monde dont l'enregistreur ecrit ; a la fermeture, le .rrlog est releve
  local w = monde({ mission = false, avant = function(m)
    ecrire(m.dir .. "/Scripts/ReadyRoom/readyroom_agent_reglages.lua", "return { MODE = \"complet\" }\n")
  end })
  w.a_la_fermeture = function() w.F_a_la_fermeture = lignes_F(rrlog(w)) end
  w.demarrer(w.liste[1])
  w.passer(3)
  return w
end

do
  local w = enregistre()
  machine(w, "fermer")
  w.passer(5)
  porte("fermer, mission en cours : stop_game, puis exitProcess a la fin de mission, ligne F ecrite avant", fermetures(w) == "1/1" and w.F_a_la_fermeture == 1
    and lignes_F(rrlog(w)) == 1 and w.cours == nil and not w.existe("machine.txt") and not w.existe("machine.vu"), fermetures(w) .. " ; F " .. tostring(w.F_a_la_fermeture))
  w.passer(30)
  porte("fermer : une seule fois, meme 30 s apres", fermetures(w) == "1/1", fermetures(w))
end
do
  local w = enregistre()
  w.stop_sourd = true
  machine(w, "fermer")
  w.passer(14.5)
  local tot = fermetures(w)
  w.passer(3)
  porte("fermer, sans onSimulationStop : exitProcess 15 s apres, ligne F ecrite avant", tot == "1/0" and fermetures(w) == "1/1" and w.F_a_la_fermeture == 1,
    tot .. " puis " .. fermetures(w) .. " ; F " .. tostring(w.F_a_la_fermeture))
  w.passer(30)
  porte("fermer sans fin de mission : une seule fois", fermetures(w) == "1/1", fermetures(w))
end
do
  local w = enregistre()
  w.stop_sourd = true
  machine(w, "fermer")
  w.passer(3)
  fermer(w)          -- la case se decoche : ce qui est lance va au bout
  w.passer(15)
  porte("case decochee apres le geste : la fermeture va au bout", fermetures(w) == "1/1", fermetures(w))
end
do
  local w = monde()
  w.arreter()
  w.passer(3)
  machine(w, "fermer")
  w.passer(1.2)
  local a = fermetures(w)
  w.passer(30)
  porte("fermer, sans mission : exitProcess aussitot, une seule fois", a == "0/1" and fermetures(w) == "0/1" and not w.existe("machine.txt"), a .. " puis " .. fermetures(w))
end
do
  local w = monde()
  w.arreter()
  w.passer(3)
  local l = machine(w, "fermer")
  w.passer(3)
  ecrire(w.cmd .. "/machine.txt", l)
  w.passer(3)
  porte("le meme fermer reecrit : pas rejoue", fermetures(w) == "0/1", fermetures(w))
end
for _, c in ipairs({ { 91, "0/0" }, { 89, "1/1" }, { 3600, "0/0" }, { -60, "0/0" } }) do
  local w = monde()
  machine(w, "fermer", { age = c[1] })
  w.passer(3)
  porte("fermer vieux de " .. c[1] .. " s : " .. (c[2] == "0/0" and "rien" or "joue"), fermetures(w) == c[2] and w.erreurs() == 0, fermetures(w))
end
do
  local w = monde({ mission = false, avant = function(m) ecrire(m.cmd .. "/machine.txt", table.concat({ "RRMACHINE", "1", "fermer", iso(-91), iso(-91), "", "fin" }, TAB) .. "\n") end })
  w.passer(5)
  local x = monde({ mission = false })
  porte("au demarrage de DCS, un fermer de plus de 90 s ne fait rien", fermetures(w) == "0/0" and fermetures(x) == "0/0" and w.existe("machine.txt"), fermetures(w))
end
for _, l in ipairs({ "RRMACHINE\t1\tfermer\tfin\n", "RRMACHINE\t2\tfermer\t" .. iso(2) .. "\t" .. iso(2) .. "\t\tfin\n", "RRMACHINE\t1\teteindre\t" .. iso(2) .. "\t" .. iso(2) .. "\t\tfin\n",
                     "RRMACHINE\t1\tfermer\thier\t\t\tfin\n", "RRMACHINE\t1\tpreavis\t" .. iso(2) .. "\tdemain\tx\tfin\n", "" }) do
  local w = avec_joueur()
  ecrire(w.cmd .. "/machine.txt", l)
  w.passer(3)
  porte("machine.txt hors forme : ignore (" .. l:gsub("[\t\n]+", " "):sub(1, 40) .. ")", fermetures(w) == "0/0" and #w.chat == 0 and journal(w, "arret de la machine") == 0, fermetures(w))
end
for _, c in ipairs({ { "preavis", { dans = 120 } }, { "fermer", {} } }) do
  local w = avec_joueur()
  fermer(w)
  machine(w, c[1], c[2])
  w.passer(5)
  porte("case decochee (ferme.txt) : " .. c[1] .. " ignore", fermetures(w) == "0/0" and #w.chat == 0 and w.existe("machine.txt"), fermetures(w) .. " ; " .. #w.chat)
end
do
  local w = enregistre()
  w.HE.DCS.exitProcess = nil
  machine(w, "fermer")
  w.passer(30)
  porte("exitProcess absent, mission en cours : mission arretee (ligne F), une ligne a dcs.log, DCS reste", fermetures(w) == "1/0" and lignes_F(rrlog(w)) == 1
    and journal(w, "exitProcess absent") == 1, fermetures(w) .. " ; " .. journal(w, "exitProcess absent"))
end
do
  local w = monde()
  w.arreter()
  w.HE.DCS.exitProcess = nil
  machine(w, "fermer")
  w.passer(30)
  porte("exitProcess absent, sans mission : une ligne a dcs.log", fermetures(w) == "0/0" and journal(w, "exitProcess absent") == 1, journal(w, "exitProcess absent"))
end
do
  local w = enregistre()
  w.HE.net.stop_game = nil
  machine(w, "fermer")
  w.passer(30)
  porte("stop_game absent, mission en cours : une ligne a dcs.log, rien d'autre", fermetures(w) == "0/0" and journal(w, "net.stop_game absent") == 1 and w.cours == w.liste[1],
    fermetures(w) .. " ; " .. journal(w, "net.stop_game absent"))
end
do
  local w = monde()
  w.arreter()
  w.HE.DCS.exitProcess = function() error("refus (doublure)") end
  machine(w, "fermer")
  w.passer(30)
  porte("exitProcess en erreur : une ligne a dcs.log, le pilotage continue", journal(w, "arret de la machine en erreur") == 1 and w.existe("vie.txt"), journal(w, "arret de la machine en erreur"))
end
do
  local w = monde()
  machine(w, "preavis", { dans = 120 })
  w.passer(3)
  local avec = w.appels.get_player_list or 0
  os.remove(w.cmd .. "/machine.txt")
  w.passer(1)
  local a = w.appels.get_player_list or 0
  local x = monde()
  x.passer(4)
  local b = w.appels.get_player_list or 0
  w.passer(10)
  local y = x.appels.get_player_list or 0
  x.passer(10)
  porte("sans machine.txt : pas un appel a DCS de plus qu'un monde qui n'en a jamais eu", avec > 0 and (w.appels.get_player_list or 0) - b == (x.appels.get_player_list or 0) - y
    and fermetures(w) == "0/0" and (w.appels.dostring_in or 0) <= (x.appels.dostring_in or 0) + 1, (w.appels.get_player_list or 0) - b .. " = " .. (x.appels.get_player_list or 0) - y)
end
end

print(string.format("\n%d porte(s) OK, %d ecart(s).", nb_ok, nb_ko))
if muet then os.exit(nb_ko == 0 and 0 or 1) end
print("\nLa meme suite, ecritures, fermetures, renommages et retraits muets :")
io.stdout:flush()
local rc = os.execute(string.format("'%s' '%s' '%s' '%s' muet", arg[-1] or "lua5.1", arg[0], agent, racine .. "/muet"))
os.exit((nb_ko == 0 and rc == 0) and 0 or 1)
