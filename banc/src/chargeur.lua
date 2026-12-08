-- ============================================================================
-- readyroom_agent.lua  --  CHARGEUR de l'agent serveur Ready Room  --  chargeur 1  --  5 decembre 2026
-- A copier dans  <Saved Games>\DCS.xxx\Scripts\Hooks\  (DCS ne lit ce dossier qu'a son demarrage).
-- Il ne change presque jamais. L'agent lui-meme (le noyau) est dans  Scripts\ReadyRoom\readyroom_agent_noyau.lua
-- et ses reglages dans  Scripts\ReadyRoom\readyroom_agent_reglages.lua : ce chargeur les relit tous deux au debut
-- de CHAQUE mission, jamais pendant une mission. Mettre l'agent a jour = remplacer le noyau, sans redemarrer DCS.
-- Il n'enregistre rien lui-meme, n'a aucun acces reseau, et aucune erreur de sa part ne remonte a DCS.
-- Desinstaller : supprimer ce fichier (et le dossier Scripts\ReadyRoom\).
-- ============================================================================
local RR_CHARGEUR = "1"
local NOYAU_NOM = "readyroom_agent_noyau.lua"
local REGLAGES_NOM = "readyroom_agent_reglages.lua"
local SEP = (package and package.config and package.config:sub(1, 1)) or "\\"
local ROUTINES = { "onSimulationStart", "onSimulationFrame", "onSimulationStop", "onPlayerConnect", "onPlayerChangeSlot", "onPlayerDisconnect" }

local courant = nil      -- le noyau en service : { version = "...", callbacks = { ... } }
local reglages = nil     -- les derniers reglages lus sans erreur
local signales = {}      -- erreurs de rappel deja ecrites dans dcs.log pour la mission en cours

local function logw(msg, level)
  pcall(function() log.write("READYROOM", level or log.WARNING, "[READYROOM] " .. msg) end)
end

local function dossier()
  local ok, d = pcall(function() return lfs.writedir() .. "Scripts" .. SEP .. "ReadyRoom" .. SEP end)
  if ok and type(d) == "string" then return d end
  return nil
end

local function lire_reglages()
  local d = dossier()
  if not d then return nil, "lfs.writedir indisponible" end
  local t = io.open(d .. REGLAGES_NOM, "rb")
  if not t then return {}, nil end                       -- pas de fichier : tous les reglages par defaut
  t:close()
  local f, e = loadfile(d .. REGLAGES_NOM)
  if not f then return nil, tostring(e) end
  pcall(setfenv, f, {})                                  -- le fichier ne peut rien appeler : il rend une table
  local ok, r = pcall(f)
  if not ok then return nil, tostring(r) end
  if type(r) ~= "table" then return nil, "le fichier ne rend pas une table" end
  return r, nil
end

local function lire_noyau(r)
  local d = dossier()
  if not d then return nil, "lfs.writedir indisponible" end
  local f, e = loadfile(d .. NOYAU_NOM)
  if not f then return nil, "noyau illisible : " .. tostring(e) end
  local ok, n = pcall(f, r)
  if not ok then return nil, "noyau en erreur : " .. tostring(n) end
  if type(n) ~= "table" or type(n.version) ~= "string" or type(n.callbacks) ~= "table"
     or type(n.callbacks.onSimulationStart) ~= "function" then
    return nil, "le noyau ne rend pas { version, callbacks }"
  end
  return n, nil
end

local function charger()
  local r, er = lire_reglages()
  if r then reglages = r
  else
    logw("reglages illisibles (" .. er .. ") : " .. (reglages and "les precedents servent encore" or "valeurs par defaut"), log.ERROR)
    r = reglages or {}
  end
  local n, en = lire_noyau(r)
  if n then
    courant = n
  elseif courant then
    logw(en .. " : le noyau " .. courant.version .. " charge avant sert encore", log.ERROR)
  else
    logw(en .. " : l'agent ne fait rien pour cette mission", log.ERROR)
  end
end

local function deleguer(nom, ...)
  local n = courant
  if not n then return end
  local f = n.callbacks[nom]
  if type(f) ~= "function" then return end
  local ok, e = pcall(f, ...)
  if not ok and not signales[nom] then
    signales[nom] = true
    logw("erreur du noyau " .. n.version .. " (" .. nom .. ") : " .. tostring(e), log.ERROR)
  end
end

local cb = {}
for _, nom in ipairs(ROUTINES) do
  cb[nom] = function(...) deleguer(nom, ...) end
end

-- Seul rappel qui relit quoi que ce soit : le debut de mission.
cb.onSimulationStart = function(...)
  signales = {}
  if courant then pcall(courant.callbacks.onSimulationStop or function() end) end   -- une mission restee ouverte est fermee
  charger()
  logw("chargeur " .. RR_CHARGEUR .. ", noyau " .. (courant and courant.version or "absent"), log.INFO)
  deleguer("onSimulationStart", ...)
end

charger()
logw("chargeur " .. RR_CHARGEUR .. ", noyau " .. (courant and courant.version or "absent") .. " (lu au demarrage de DCS)", log.INFO)
local okCb, errCb = pcall(DCS.setUserCallbacks, cb)
if not okCb then logw("DCS.setUserCallbacks en echec : " .. tostring(errCb), log.ERROR) end
