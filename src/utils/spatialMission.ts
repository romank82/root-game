import type { EngineMission } from '../api/engineApi'

export type SpatialGame = 'cipher' | 'memory' | 'impulse' | 'commutation' | 'laser'
export type SpatialTarget = { missionId: string; generatedAt: string; startedAt: string | null; game: SpatialGame }
export type SpatialPosition = { lat: number; lng: number; accuracy: number; timestamp: number } | null

export function spatialGame(mission: EngineMission): SpatialGame | null {
  const type = mission.minigameType ?? mission.missionType
  return type === 'cipher' || type === 'memory' || type === 'impulse' || type === 'commutation' || type === 'laser' ? type : null
}

export function spatialTarget(mission: EngineMission | null): SpatialTarget | null {
  if (!mission?.spawn || mission.status !== 'in_progress' || mission.missionType === 'team') return null
  const game = spatialGame(mission)
  return game ? { missionId: mission.id, generatedAt: mission.spawn.generatedAt, startedAt: mission.startedAt, game } : null
}

export function findSpatialMission(target: SpatialTarget | null, missions: EngineMission[]): EngineMission | null {
  if (!target) return null
  const mission = missions.find(m => m.id === target.missionId)
  if (!mission || mission.status !== 'in_progress' || mission.spawn?.generatedAt !== target.generatedAt || mission.startedAt !== target.startedAt || spatialGame(mission) !== target.game || mission.missionType === 'team') return null
  return mission
}

export function canUseSpatialMission(mission: EngineMission | null, position: SpatialPosition, geoError: string | null, now = Date.now()): boolean {
  if (!mission || !spatialTarget(mission) || !mission.spawn || !position || geoError) return false
  if (!Number.isFinite(position.timestamp) || now - position.timestamp > 30000 || position.timestamp > now + 1000) return false
  if (!Number.isFinite(position.accuracy) || position.accuracy <= 0 || position.accuracy > 30) return false
  for (const deadline of [mission.deadlineAt, mission.attemptDeadlineAt]) {
    if (deadline && (!Number.isFinite(Date.parse(deadline)) || Date.parse(deadline) <= now)) return false
  }
  const { latitude, longitude } = mission.spawn
  if (![latitude, longitude, position.lat, position.lng].every(Number.isFinite)) return false
  const rad = Math.PI / 180
  const a = Math.sin((latitude - position.lat) * rad / 2) ** 2 + Math.cos(latitude * rad) * Math.cos(position.lat * rad) * Math.sin((longitude - position.lng) * rad / 2) ** 2
  const distance = 6371000 * 2 * Math.asin(Math.sqrt(Math.min(1, Math.max(0, a))))
  // Never broaden the legacy 70m interaction radius. Respect smaller CMS zones too.
  const zone = mission.spawn.zoneRadiusMeters ?? 70
  return Number.isFinite(zone) && zone > 0 && distance <= Math.min(70, zone)
}

export function filterSpatialGameMissions(missions: EngineMission[], target: SpatialTarget | null): EngineMission[] {
  if (!target) return missions
  // Keep the exact run even after completion so the mini-game can show its result.
  return missions.filter(m => m.id === target.missionId && m.startedAt === target.startedAt && m.spawn?.generatedAt === target.generatedAt)
}
