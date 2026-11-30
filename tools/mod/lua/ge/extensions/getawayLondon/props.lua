-- The Getaway: London, moveable street props (only with the builder's "Real physics" prop levels).
-- The map has a static stand-in for every lamp post, bollard, railing run and cone that can move
-- (named gwp_<n>, listed in getaway_props.json). Close to the player, a pooled moveable prop from
-- the Getaway London props mod takes the stand-in's place, so it can be hit, bent and knocked over.
-- Props further away go back to the pool (switched off and parked under the map, so they cost
-- nothing) and the stand-in reappears. Props you knock over stay down until you're 50 yards away.
-- Spawning a prop stalls the game for a moment, so each design gets a small pool, spawned once
-- (partly just after the map loads) and reused, never deleted.
local M = {}

local LEVEL = 'getaway_london'
local FILE = '/levels/getaway_london/getaway_props.json'
local NEAR = 18          -- props this close (m) become moveable...
local LOOKAHEAD = 1.0    -- ...and those up to this many seconds ahead of you at your speed
local REACH_MAX = 40     -- (but never further ahead than this)
local FAR = 32           -- props further than this go back to the pool
local FORGET = 46        -- knocked props come back when you're this far away (50 yards)
local MAX_ACTIVE = 10    -- moveable props at once
local POOL_PER_KIND = 4  -- spawned props per design, at most
local PREWARM = 2        -- of those, spawned straight after the map loads
local PARK_DEPTH = 300   -- parked props wait this far under their last place
local TICK = 0.2
local KEEP_OFF = 2.0     -- how often parked props are switched off again (s)
local CELL = 50

local copies, grid
local pool, active, byVeh, knocked = {}, {}, {}, {}
local nActive, timer, offTimer, spawning, warm = 0, 0, 0, {}, {}
local yawFix, checked = 0, false

local function cellKey(cx, cy) return cx .. ',' .. cy end

local function reset()
  pool, active, byVeh, knocked, spawning, warm = {}, {}, {}, {}, {}, {}
  nActive, yawFix, checked, offTimer = 0, 0, false, 0
end

local function load()
  copies, grid = nil, nil
  reset()
  if getCurrentLevelIdentifier() ~= LEVEL or not FS:fileExists(FILE) then return end
  local d = jsonReadFile(FILE)
  if not d or not d.copies then return end
  copies, grid = {}, {}
  local first = {}
  for i, c in ipairs(d.copies) do   -- [design, x, y, z, yaw]
    local p = {kind = c[1], pos = vec3(c[2], c[3], c[4]), yaw = c[5]}
    copies[i] = p
    if not first[p.kind] then
      first[p.kind] = true
      for _ = 1, PREWARM do table.insert(warm, i) end
    end
    local k = cellKey(math.floor(p.pos.x / CELL), math.floor(p.pos.y / CELL))
    grid[k] = grid[k] or {}
    table.insert(grid[k], i)
  end
  log('I', 'getawayLondon', string.format('Moveable street props: %d places', #copies))
end

-- the props' jbeams put their reference nodes on their own origin, back along +y: facing -y
local function fwd(yaw) return vec3(math.sin(yaw), -math.cos(yaw), 0) end
local function rotFor(yaw)
  local y = yaw + yawFix
  return quatFromDir(vec3(-math.sin(y), math.cos(y), 0), vec3(0, 0, 1))
end

local function setStatic(i, hidden)
  local o = scenetree.findObject('gwp_' .. i)
  if o then o:setHidden(hidden) end
end

local function moveTo(obj, i)
  local c, q = copies[i], rotFor(copies[i].yaw)
  obj:setPosRot(c.pos.x, c.pos.y, c.pos.z, q.x, q.y, q.z, q.w)
end

local function park(obj, at)
  local q = rotFor(0)
  obj:setPosRot(at.x, at.y, at.z - PARK_DEPTH, q.x, q.y, q.z, q.w)
  obj:setActive(0)
end

local function place(vid, i)
  local obj = getObjectByID(vid)
  if not obj then return false end
  obj:setActive(1)
  moveTo(obj, i)
  obj:resetBrokenFlexMesh()
  obj:queueLuaCommand('obj:requestReset(RESET_PHYSICS)')
  active[i] = {vid = vid, t = os.clock()}
  byVeh[vid] = i
  nActive = nActive + 1
  setStatic(i, true)
  return true
end

local function release(i)
  local a = active[i]
  if not a then return end
  local obj = getObjectByID(a.vid)
  if obj then
    -- knocked over or pushed aside: it stays where it lies (switched off) until the prop is needed
    -- elsewhere, and the place stays empty until you're 50 yards away
    if obj:getPosition():distance(copies[i].pos) > 0.4 then
      knocked[i] = true
      obj:setActive(0)
    else
      park(obj, copies[i].pos)
    end
    table.insert(pool[copies[i].kind].free, a.vid)
  end
  byVeh[a.vid] = nil
  active[i] = nil
  nActive = nActive - 1
  if not knocked[i] then setStatic(i, false) end
end

-- spawn one more prop of the design at place i: in place, or parked under it
local function spawnProp(i, parked)
  local kind = copies[i].kind
  local p = pool[kind]
  if not p then p = {free = {}, count = 0}; pool[kind] = p end
  if p.count >= POOL_PER_KIND or not FS:directoryExists('/vehicles/' .. kind .. '/') then return nil end
  local c, q = copies[i], rotFor(copies[i].yaw)
  local pos = parked and vec3(c.pos.x, c.pos.y, c.pos.z - PARK_DEPTH) or c.pos
  local obj = core_vehicles.spawnNewVehicle(kind, {config = 'vehicles/' .. kind .. '/default.pc', pos = pos, rot = q,
                                                    autoEnterVehicle = false, cling = false})
  if not obj then p.count = POOL_PER_KIND; return nil end    -- don't keep trying a design that fails
  p.count = p.count + 1
  local vid = obj:getId()
  spawning[vid] = parked and 'park' or 'place'
  if parked then
    obj:setActive(0)
    table.insert(p.free, vid)
  end
  return vid
end

local function acquire(i, budget)
  local p = pool[copies[i].kind]
  local vid = p and table.remove(p.free)
  if vid then return place(vid, i), budget end
  if budget <= 0 then return false, budget end
  vid = spawnProp(i, false)
  if not vid then return false, budget end
  return place(vid, i), budget - 1
end

-- once per map load: check a placed prop faces the way its stand-in does, and correct all of them if not
local function checkFacing()
  for i, a in pairs(active) do
    if os.clock() - a.t > 0.5 then
      local obj = getObjectByID(a.vid)
      if obj and obj.getDirectionVector then
        local d, w = obj:getDirectionVector(), fwd(copies[i].yaw)
        local err = math.atan2(w.x * d.y - w.y * d.x, w.x * d.x + w.y * d.y)
        local off = obj:getPosition():distance(copies[i].pos)
        log('I', 'getawayLondon', string.format('Props check (%s): facing off by %.1f deg, position off by %.2f m',
          copies[i].kind, math.deg(err), off))
        if math.abs(err) > 0.1 and off < 0.5 then
          yawFix = yawFix - err
          for j, b in pairs(active) do
            local o = getObjectByID(b.vid)
            if o then moveTo(o, j); o:queueLuaCommand('obj:requestReset(RESET_PHYSICS)') end
          end
        end
        checked = true
      end
      return
    end
  end
end

local function update()
  -- parked props stay off (some mods switch every vehicle back on)
  offTimer = offTimer + TICK
  if offTimer >= KEEP_OFF then
    offTimer = 0
    for _, p in pairs(pool) do
      for _, vid in ipairs(p.free) do
        local obj = getObjectByID(vid)
        if obj then obj:setActive(0) end
      end
    end
  end

  local veh = be:getPlayerVehicle(0)
  local pos = veh and veh:getPosition() or core_camera.getPosition()
  if not pos then return end
  local vel = veh and veh:getVelocity() or vec3(0, 0, 0)
  local lead = vel * LOOKAHEAD
  if lead:length() > REACH_MAX then lead = lead:normalized() * REACH_MAX end
  local ahead = pos + lead

  if not checked then checkFacing() end

  for i in pairs(active) do
    if copies[i].pos:distance(pos) > FAR and copies[i].pos:distance(ahead) > FAR then release(i) end
  end
  for i in pairs(knocked) do
    if not active[i] and copies[i].pos:distance(pos) > FORGET then
      knocked[i] = nil
      setStatic(i, false)
    end
  end

  -- wanted: the nearest places around you and ahead of you
  local want = {}
  local function gather(centre)
    for cx = math.floor((centre.x - NEAR) / CELL), math.floor((centre.x + NEAR) / CELL) do
      for cy = math.floor((centre.y - NEAR) / CELL), math.floor((centre.y + NEAR) / CELL) do
        for _, i in ipairs(grid[cellKey(cx, cy)] or {}) do
          if not active[i] and not knocked[i] and not want[i] then
            local d = math.min(copies[i].pos:distance(pos), copies[i].pos:distance(ahead))
            if d < NEAR then want[i] = d end
          end
        end
      end
    end
  end
  gather(pos)
  gather(ahead)
  local list = {}
  for i, d in pairs(want) do table.insert(list, {i, d}) end
  table.sort(list, function(a, b) return a[2] < b[2] end)

  local budget = 1               -- one spawn per tick at most
  for _, e in ipairs(list) do
    if nActive >= MAX_ACTIVE then
      -- swap out the furthest active prop if this one is clearly nearer
      local far, fd = nil, -1
      for j in pairs(active) do
        local dj = math.min(copies[j].pos:distance(pos), copies[j].pos:distance(ahead))
        if dj > fd then far, fd = j, dj end
      end
      if not far or fd < e[2] + 8 then break end
      release(far)
    end
    local ok
    ok, budget = acquire(e[1], budget)
  end
  -- straight after loading: spawn the first few of each design, parked, while nothing's happening
  if budget > 0 and #warm > 0 then spawnProp(table.remove(warm), true) end
end

local function onUpdate(dtReal)
  if not copies then return end
  timer = timer + dtReal
  if timer < TICK then return end
  timer = 0
  update()
end

local function onVehicleDestroyed(vid)
  local i = byVeh[vid]
  if i then
    byVeh[vid] = nil
    active[i] = nil
    nActive = nActive - 1
    setStatic(i, false)
    local p = pool[copies[i].kind]
    if p then p.count = p.count - 1 end
  end
  for _, p in pairs(pool) do
    for k = #p.free, 1, -1 do
      if p.free[k] == vid then table.remove(p.free, k); p.count = p.count - 1 end
    end
  end
end

-- a freshly spawned prop keeps its place (spawning can nudge it to a free spot); a parked one stays off
local function onVehicleSpawned(vid)
  local s = spawning[vid]
  if not s then return end
  spawning[vid] = nil
  local obj = getObjectByID(vid)
  if not obj then return end
  local i = byVeh[vid]
  if i then moveTo(obj, i) elseif s == 'park' then obj:setActive(0) end
end

local function onClientPostStartMission() load() end
local function onClientEndMission()
  copies = nil
  reset()
end

M.onUpdate = onUpdate
M.onVehicleDestroyed = onVehicleDestroyed
M.onVehicleSpawned = onVehicleSpawned
M.onClientPostStartMission = onClientPostStartMission
M.onClientEndMission = onClientEndMission
M.onExtensionLoaded = function() if getCurrentLevelIdentifier and getCurrentLevelIdentifier() == LEVEL then load() end end
return M
