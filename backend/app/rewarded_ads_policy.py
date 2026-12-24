"""Rewarded-ads credit policy and contextual placement helpers."""
import os


def enabled(placement: str) -> bool:
    """Placements are controlled by each campaign, not a global switch."""
    return placement in {'entry', 'mission'}


def allow_credits() -> bool:
    # Budget settings alone do not authorize funding production rewards.
    from app.config import settings

    if settings.app_env == 'test':
        return os.getenv('REWARDED_ADS_ALLOW_CREDITS') == '1'
    # Dedicated opt-in; test flags and campaign budgets cannot enable live credits.
    return (settings.app_env == 'production'
            and os.getenv('REWARDED_ADS_PRODUCTION_CREDITS') == '1')


def credits_enabled() -> bool:
    if os.getenv('REWARDED_ADS_CREDITS_EMERGENCY_STOP') == '1':
        return False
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
