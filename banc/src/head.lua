-- ============================================================================
-- readyroom_agent.lua  --  version 1.0.0  --  2 decembre 2026
-- Agent serveur Ready Room : enregistreur local (.rrlog v4), aucun envoi reseau.
-- A copier dans  <Saved Games>\DCS.xxx\Scripts\Hooks\  puis redemarrer DCS en entier.
-- Sorties : <Saved Games>\DCS.xxx\Logs\ReadyRoom\rr_<date UTC>_<mission>.rrlog
-- Desinstaller : supprimer ce fichier.
-- ============================================================================

RR_CONFIG = {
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
}

