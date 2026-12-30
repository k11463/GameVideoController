"""Per-user persistent preferences, independent of the installation directory."""
import json
import os
import tempfile
import time
from pathlib import Path


def settings_path():
    return Path(os.environ['LOCALAPPDATA']) / 'GameVideoControllerData' / 'settings.json'


def validate(data, validate_hotkeys):
    if not isinstance(data, dict):
        raise ValueError('Invalid preferences')
    result = {}
    if 'hotkeys' in data:
        result['hotkeys'] = validate_hotkeys(data['hotkeys'])
    if 'hotkeysEnabled' in data:
        if type(data['hotkeysEnabled']) is not bool:
            raise ValueError('Invalid hotkey switch')
        result['hotkeysEnabled'] = data['hotkeysEnabled']
    if 'hotkeyMode' in data:
        if data['hotkeyMode'] not in ('standard', 'compatibility'):
            raise ValueError('Invalid hotkey mode')
        result['hotkeyMode'] = data['hotkeyMode']
    if 'seekDuration' in data:
        s = data['seekDuration']
        if not isinstance(s, dict) or any(type(s.get(k)) is not int or not 1 <= s[k] <= 3600 for k in ('backward','forward')):
            raise ValueError('Invalid seek duration')
        result['seekDuration'] = {k:s[k] for k in ('backward','forward')}
    return result


def load(validate_hotkeys):
    p = settings_path()
    try:
        raw = json.loads(p.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (ValueError, UnicodeError):
        p.rename(p.with_name(f'settings.corrupt-{time.time_ns()}.json'))
        return None
    if isinstance(raw, dict) and raw.get('version') != 1:
        raise RuntimeError('Unsupported settings version')
    try:
        return validate(raw['settings'], validate_hotkeys)
    except (ValueError, TypeError, KeyError):
        p.rename(p.with_name(f'settings.corrupt-{time.time_ns()}.json'))
        return None


def save(patch, validate_hotkeys):
    patch = validate(patch, validate_hotkeys)
    previous = load(validate_hotkeys)
    data = {**(previous or {}), **patch}
    if previous == data:
        return data
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='settings-', suffix='.tmp', dir=p.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump({'version':1, 'settings':data}, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, p)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return data
