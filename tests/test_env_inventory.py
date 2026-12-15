"""T08: .env.example must inventory every env var read in src/ + scripts/."""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
GETENV_RE = re.compile(r"""os\.getenv\(["']([A-Z0-9_]+)["']""")
ENVIRON_RE = re.compile(r"""os\.environ(?:\.get)?\(?\[?["']([A-Z0-9_]+)["']""")


def _code_vars() -> set[str]:
    names: set[str] = set()
    files = list((ROOT / "src").rglob("*.py")) + list((ROOT / "scripts").glob("*.py"))
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore").replace("\n", " ")
        names.update(GETENV_RE.findall(text))
        names.update(ENVIRON_RE.findall(text))
    return names


def _example_keys() -> tuple[set[str], list[str]]:
    keys: set[str] = set()
    duplicates: list[str] = []
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        match = re.match(r"^#?\s*([A-Z0-9_]+)=", line)
        if match:
            key = match.group(1)
            if key in keys and not line.startswith("#"):
                duplicates.append(key)
            keys.add(key)
    return keys, duplicates


def test_env_example_has_no_duplicate_active_keys():
    _keys, duplicates = _example_keys()
    assert duplicates == []


def test_every_code_env_var_is_in_env_example():
    keys, _dups = _example_keys()
    missing = sorted(_code_vars() - keys)
    assert missing == [], f"undocumented env vars: {missing}"


def test_api_port_default_matches_compose_port():
    main_text = (ROOT / "src" / "main.py").read_text(encoding="utf-8")
    assert 'os.getenv("API_PORT", "8002")' in main_text
