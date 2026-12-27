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
  porte("vie.txt : reecrit toutes les 10 s, mission ou non", a[1] == "RRVIE" and a[4]:match("^1%.12%.%d+$") and a[5] == "fin" and b[3] > a[3] and c[3] >= iso(w.t - 10), c[3])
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

print(string.format("\n%d porte(s) OK, %d ecart(s).", nb_ok, nb_ko))
if muet then os.exit(nb_ko == 0 and 0 or 1) end
print("\nLa meme suite, ecritures, fermetures, renommages et retraits muets :")
io.stdout:flush()
local rc = os.execute(string.format("'%s' '%s' '%s' '%s' muet", arg[-1] or "lua5.1", arg[0], agent, racine .. "/muet"))
os.exit((nb_ko == 0 and rc == 0) and 0 or 1)
