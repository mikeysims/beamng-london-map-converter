-- The Getaway: London, traffic extras (only while this map is loaded):
--  * black cabs: about 15% of the AI traffic, and the only taxis (BeamNG's own taxi cars and
--    any random-traffic taxi are swapped for a cab); cabs are always black on this map;
--  * London buses: red Routemasters and Metroline-liveried buses, one (two in heavier traffic);
--  * busier streets for the cost: with the amount on "auto", 2.5 times the usual number of AI
--    cars (up to 24), recycled sooner and closer to you, so the cars there are stay around you.
-- Uses whichever of the vehicle mods below you have installed; with none, that part does nothing.
local M = {}

local LEVEL = 'getaway_london'
local TAXI_SHARE = 0.15
local AUTO_BOOST = 2.5        -- multiplier for the "auto" traffic amount
local AUTO_MAX = 24
-- BeamNG's respawn eagerness (default 1): higher recycles cars that are out of sight sooner and
-- respawns them nearer you (about 75 m ahead instead of 100), so fewer cars feel as busy
local SPAWN_VALUE = 2

-- vehicle folder -> configs (none listed = the default config)
local TAXIS = {
  {model = 'www_thegy6place_london_taxi_1996'},
}
local BUSES = {
  {model = 'jonnycuba_aec_routemaster'},
  {model = 'JAero_NSB', configs = {'METROLINE/METROLINE'}},   -- TfL skin pack: current Metroline
}

local function onLevel()
  return getCurrentLevelIdentifier() == LEVEL
end

-- spawn entry for one config, with its own paints: traffic repaints vehicles at random, but
-- paint data given in the entry is kept (black cabs, red buses)
local function entryFor(model, configKey)
  local md = core_vehicles.getModel(model)
  if not md or not md.model then return nil end
  local key = configKey or md.model.default_pc
  local e = {model = model, config = key}
  local cfg = key and md.configs and md.configs[key]
  local pc = cfg and cfg.partConfigFilename and jsonReadFile(cfg.partConfigFilename)
  if pc and type(pc.paints) == 'table' and pc.paints[1] then
    e.paint, e.paint2, e.paint3 = pc.paints[1], pc.paints[2] or pc.paints[1], pc.paints[3] or pc.paints[1]
  else
    local paints = md.model.paints or {}
    e.paint = paints[md.model.defaultPaintName1 or '']
    e.paint2 = paints[md.model.defaultPaintName2 or ''] or e.paint
    e.paint3 = paints[md.model.defaultPaintName3 or ''] or e.paint
  end
  return e
end

local function installed(list)
  local out = {}
  for _, v in ipairs(list) do
    if FS:directoryExists('/vehicles/' .. v.model .. '/') then
      if v.configs then
        local md = core_vehicles.getModel(v.model)
        for _, key in ipairs(v.configs) do
          if md.configs and md.configs[key] then
            local e = entryFor(v.model, key)
            if e then table.insert(out, e) end
          end
        end
      else
        local e = entryFor(v.model, v.config)
        if e then table.insert(out, e) end
      end
    end
  end
  return out
end

local function pick(list, count)
  local group = {}
  for i = 1, count do table.insert(group, deepcopy(list[math.random(#list)])) end
  return group
end

local function isOtherTaxi(entry, cabs)
  if type(entry) ~= 'table' then return false end
  for _, c in ipairs(cabs) do
    if entry.model == c.model then return false end
  end
  return string.find(string.lower(tostring(entry.config or '')), 'taxi', 1, true) ~= nil
end

-- wrap three game functions (again if the traffic modules are reloaded); each wrapper changes
-- nothing unless this map is loaded
local wrappedTraffic, wrappedUtils
local function wrapGameFunctions()
  if not gameplay_traffic or not gameplay_traffic_trafficUtils then return end
  if wrappedTraffic == gameplay_traffic and wrappedUtils == gameplay_traffic_trafficUtils then return end
  wrappedTraffic, wrappedUtils = gameplay_traffic, gameplay_traffic_trafficUtils

  -- BeamNG's own taxi provider: London cabs instead of its American taxis
  local register = gameplay_traffic.registerSpecialVehicleProvider
  gameplay_traffic.registerSpecialVehicleProvider = function(p)
    if onLevel() and type(p) == 'table' and p.name == 'taxi' then
      local cabs = installed(TAXIS)
      if cabs[1] then
        p = shallowcopy(p)
        p.buildGroup = function(count) return pick(cabs, count) end
        p.buildReservedGroup = nil
      end
    end
    return register(p)
  end

  -- random traffic: any other taxi becomes a cab
  local createGroup = gameplay_traffic_trafficUtils.createTrafficGroup
  gameplay_traffic_trafficUtils.createTrafficGroup = function(...)
    local group = createGroup(...)
    if onLevel() and type(group) == 'table' then
      local cabs = installed(TAXIS)
      if cabs[1] then
        for i, e in ipairs(group) do
          if isOtherTaxi(e, cabs) then group[i] = pick(cabs, 1)[1] end
        end
      end
    end
    return group
  end

  -- "auto" traffic amount: more cars on this map
  local setup = gameplay_traffic.setupTraffic
  gameplay_traffic.setupTraffic = function(amount, options, ...)
    if onLevel() and (amount == nil or amount == -1) then
      local base = gameplay_traffic.getIdealSpawnAmount(nil, true)
      if base and base > 0 then
        amount = math.min(AUTO_MAX, math.max(base, math.floor(base * AUTO_BOOST + 0.5)))
        log('I', 'getawayLondon', string.format('Traffic amount: %d (auto would be %d)', amount, base))
      end
    end
    if onLevel() then gameplay_traffic.setTrafficVars({spawnValue = SPAWN_VALUE}) end   -- read as cars spawn
    return setup(amount, options, ...)
  end
end

local function provider(name, list, desired, priority)
  return {
    name = name,
    priority = priority,
    guaranteed = 1,
    getDesiredCount = desired,
    buildGroup = function(count) return pick(list, count) end,
  }
end

local function taxiCount(amount) return math.max(1, math.floor(amount * TAXI_SHARE + 0.5)) end
local function busCount(amount) return amount >= 20 and 2 or 1 end   -- buses are heavy to simulate

local function onTrafficSpecialVehiclesProviders()
  wrapGameFunctions()
  if not onLevel() then
    gameplay_traffic.unregisterSpecialVehicleProvider('getawayLondon_taxi')
    gameplay_traffic.unregisterSpecialVehicleProvider('getawayLondon_bus')
    return
  end
  local cabs, buses = installed(TAXIS), installed(BUSES)
  if cabs[1] then gameplay_traffic.registerSpecialVehicleProvider(provider('getawayLondon_taxi', cabs, taxiCount, 4)) end
  if buses[1] then gameplay_traffic.registerSpecialVehicleProvider(provider('getawayLondon_bus', buses, busCount, 3)) end
  log('I', 'getawayLondon', string.format('London traffic: %d cab config(s), %d bus config(s)', #cabs, #buses))
end

local function isOurs(model, list)
  for _, v in ipairs(list) do
    if v.model == model then return true end
  end
  return false
end

-- cabs are black: on spawn (traffic, parked cars, or your own) set the cab's default paints
local function blackCab(id)
  local obj = getObjectByID(id)
  if not obj or not isOurs(obj.jbeam, TAXIS) then return end
  local m = core_vehicles.getModel(obj.jbeam).model or {}
  core_vehicle_manager.setVehiclePaintsNames(id, {m.defaultPaintName1, m.defaultPaintName2 or m.defaultPaintName1,
                                                 m.defaultPaintName3 or m.defaultPaintName1})
end

local function onVehicleSpawned(id)
  if onLevel() then blackCab(id) end
end

-- traffic gives a recycled car a random paint each time it respawns (a cab with no .pc file
-- comes back white): not for our cabs and buses
local function onTrafficVehicleAdded(id)
  if not onLevel() then return end
  local obj = getObjectByID(id)
  local t = obj and gameplay_traffic.getTrafficData()[id]
  if t and (isOurs(obj.jbeam, TAXIS) or isOurs(obj.jbeam, BUSES)) then
    t.useRandomPaint = false
    blackCab(id)
  end
end

local function onExtensionLoaded()
  wrapGameFunctions()
end

-- freeroam spawns its traffic when the camera is ready, after this: wrap in time for it
local function onClientPostStartMission()
  if onLevel() and not gameplay_traffic then extensions.load('gameplay_traffic') end
  wrapGameFunctions()
end

-- once traffic is running, apply the respawn eagerness to every car (in case it was reset)
local function onTrafficStarted()
  if onLevel() then gameplay_traffic.setTrafficVars({spawnValue = SPAWN_VALUE}) end
end

M.onTrafficStarted = onTrafficStarted
M.onExtensionLoaded = onExtensionLoaded
M.onClientPostStartMission = onClientPostStartMission
M.onVehicleSpawned = onVehicleSpawned
M.onTrafficVehicleAdded = onTrafficVehicleAdded
M.onTrafficSpecialVehiclesProviders = onTrafficSpecialVehiclesProviders
return M
