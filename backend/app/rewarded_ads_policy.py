"""Dark-launch switches and contextual admission scope (no runtime side effects)."""
import os


def enabled(placement: str, pool=None) -> bool:
    # Admin-controlled placement switches live in the reward pool. NULL keeps
    # the old test-only env dark launch as the default; an explicit value works
    # in production without changing APP_ENV.
    if placement not in {'entry', 'mission'}:
        return False
    override = getattr(pool, f'{placement}_enabled', None) if pool is not None else None
    if override is not None:
        return bool(override)
    from app.config import settings

    return settings.app_env == 'test' and os.getenv(f'REWARDED_ADS_{placement.upper()}') == '1'


def allow_credits() -> bool:
    # Budget settings alone do not authorize funding production rewards.
    from app.config import settings

    if settings.app_env == 'test':
        return os.getenv('REWARDED_ADS_ALLOW_CREDITS') == '1'
    # Dedicated opt-in; test flags and a configured pool cannot enable live credits.
    # Contextual placements are independently restricted to test environments.
    return (settings.app_env == 'production'
            and os.getenv('REWARDED_ADS_PRODUCTION_CREDITS') == '1')


def earn_enabled(pool) -> bool:
    if pool is not None and pool.earn_enabled is not None:
        return pool.earn_enabled
    return os.getenv('REWARDED_ADS_EARN_ROOT') == '1'


def earn_credits_enabled(pool) -> bool:
    from app.config import settings

    if settings.app_env not in {'test', 'production'} or os.getenv('REWARDED_ADS_CREDITS_EMERGENCY_STOP') == '1':
        return False
    if pool is not None and pool.credits_enabled is not None:
        return pool.credits_enabled
    return allow_credits()


def mandatory_limit(db, placement: str) -> int:
    from app.models import SystemSetting

    if placement not in {'entry', 'mission'}:
        return 0
    row = db.get(SystemSetting, f'ads.{placement}_mandatory_limit')
    value = row.value_json if row and row.status == 'active' else None
    return value if type(value) is int and 0 <= value <= 20 else 1


def supports_mission(mission) -> bool:
    # Team and the legacy Code Repair path start through different executors.
    return mission.mission_layer in {'solo', 'story'} and mission.mission_type in {
        'cipher', 'memory', 'impulse', 'commutation', 'laser', 'random',
    }


def mission_action_key(mission_id: str, current_entry_count: int) -> str:
    return f'{mission_id}:{current_entry_count + 1}'
