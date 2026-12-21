import test from 'node:test'
import assert from 'node:assert/strict'
import type { EngineMission } from '../src/api/engineApi.ts'
import { canUseSpatialMission, findSpatialMission, filterSpatialGameMissions, spatialTarget } from '../src/utils/spatialMission.ts'

const now = 1800000000000
const mission = { id: 'one', status: 'in_progress', missionType: 'random', minigameType: 'cipher', startedAt: 'start', deadlineAt: new Date(now + 10000).toISOString(), attemptDeadlineAt: null, spawn: { latitude: 55, longitude: 82, zoneRadiusMeters: 50, generatedAt: 'spawn' } } as EngineMission
const position = { lat: 55, lng: 82, accuracy: 10, timestamp: now }

test('all existing minigames selected including random effective type', () => {
  for (const game of ['cipher', 'memory', 'impulse', 'commutation', 'laser']) assert.equal(spatialTarget({ ...mission, minigameType: game })?.game, game)
  assert.equal(spatialTarget({ ...mission, missionType: 'team' }), null)
})
test('fresh and precise GPS within original radius; reject smaller zone boundary, bad GPS and deadline', () => {
  assert.equal(canUseSpatialMission(mission, position, null, now), true)
  assert.equal(canUseSpatialMission(mission, { ...position, accuracy: 31 }, null, now), false)
  assert.equal(canUseSpatialMission(mission, { ...position, timestamp: now - 31000 }, null, now), false)
  assert.equal(canUseSpatialMission(mission, position, 'GPS unavailable', now), false)
  assert.equal(canUseSpatialMission(mission, { ...position, lat: 55.0005 }, null, now), false)
  assert.equal(canUseSpatialMission({ ...mission, spawn: { ...mission.spawn!, zoneRadiusMeters: 500 } }, { ...position, lat: 55.001 }, null, now), false)
  assert.equal(canUseSpatialMission(mission, position, null, now + 10000), false)
})
test('pin exact run and never fall back to another mission', () => {
  const target = spatialTarget(mission)!
  const other = { ...mission, id: 'two' }
  const newRun = { ...mission, spawn: { ...mission.spawn!, generatedAt: 'new' } }
  assert.equal(findSpatialMission(target, [other, newRun]), null)
  assert.deepEqual(filterSpatialGameMissions([other, newRun], target), [])
  assert.deepEqual(filterSpatialGameMissions([other, mission], target), [mission])
  const retry = { ...mission, attemptCount: 2 }
  assert.equal(findSpatialMission(target, [retry]), retry)
  assert.deepEqual(filterSpatialGameMissions([other, mission], null), [other, mission])
})
