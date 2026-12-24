-- ============================================================================
-- readyroom_agent_noyau.lua  --  agent 1.10.0  --  24 decembre 2026
-- Noyau de l'agent serveur Ready Room : enregistreur local (.rrlog v6), aucun envoi reseau.
-- NE PAS le mettre dans Scripts\Hooks\ : il se pose dans  <Saved Games>\DCS.xxx\Scripts\ReadyRoom\
-- et c'est le chargeur (Scripts\Hooks\readyroom_agent.lua) qui le relit au debut de chaque mission.
-- Les reglages ne sont plus ici : ils sont dans readyroom_agent_reglages.lua, a cote ; ce qui y manque prend
-- sa valeur par defaut, donnee ci-dessous.
-- Sorties : <Saved Games>\DCS.xxx\Logs\ReadyRoom\rr_<date UTC>_<mission>.rrlog
-- ============================================================================

-- Le chargeur appelle ce morceau avec la table des reglages (ou rien) et en attend { version, callbacks }.
local RR_REGLAGES = ...

local RR_DEFAUTS = {
  MODE         = "complet",  -- "complet" | "evenements" (aucune position) | "eteint"
  CADENCE_AIR  = 2,          -- s de mission entre deux relevés d'un aéronef
  CADENCE_ARME = 1,          -- s, missiles, roquettes et bombes en vol
  CADENCE_SOL  = 30,         -- s, véhicules au sol
  CADENCE_MER  = 30,         -- s, navires
  SEUIL_M      = 50,         -- sol et mer : on n'écrit un relevé que si l'objet a bougé de plus de SEUIL_M
  SEUIL_CAP    = 20,         --   ou tourné de plus de SEUIL_CAP degrés depuis le dernier relevé écrit
  SEUIL_AIR_M  = 2,          -- aéronefs : pas de relevé tant que l'aéronef n'a pas bougé de plus de SEUIL_AIR_M m (horizontale et altitude)
  SEUIL_AIR_CAP = 2,         --   ni tourné de plus de SEUIL_AIR_CAP degrés depuis le dernier relevé écrit ;
  GARDE_AIR_S  = 60,         --   un relevé de garde s'écrit tout de même toutes les GARDE_AIR_S s de mission
  ARMES_MAX    = 200,        -- armes suivies en même temps, au-delà on ignore les nouvelles
  RELEVE_S     = 10,         -- s réelles entre deux relèves du tampon par le hook
  TAMPON_MAX   = 50000,      -- lignes ; au-delà, on jette les plus vieux relevés P, jamais les E, O, D
  DECOR_MAX    = 2000,       -- objets du décor (arbres, bâtiments…) décrits par une ligne O par partie, au plus ; au-delà, plus de nouvelle O decor dans la partie
  VIDE_MIN     = 15,         -- minutes REELLES : l'enregistrement est coupe quand plus aucun joueur n'est connecte depuis VIDE_MIN minutes (apres au moins une connexion) ; 0 = jamais ; sinon >= 1
  DECOUPE_H    = 4,          -- heures de mission : au-delà, l'enregistrement est coupé en parties (fichiers successifs) ; 0 = jamais ; sinon >= 0,5
}

local RR_CONFIG = {}
local RR_INCONNUS = {}      -- reglages du fichier qui n'existent pas : ignores, signales dans dcs.log
for k, v in pairs(RR_DEFAUTS) do RR_CONFIG[k] = v end
if type(RR_REGLAGES) == "table" then
  for k, v in pairs(RR_REGLAGES) do
    if RR_DEFAUTS[k] == nil then RR_INCONNUS[#RR_INCONNUS + 1] = tostring(k) else RR_CONFIG[k] = v end
  end
  table.sort(RR_INCONNUS)
end

