"""Offline Windows v1.4 migration checks. Uses only a temporary profile."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Windows-tust-net"))
import tust_campus_login_windows as app


def must_fail(call):
    try:
        call()
    except (OSError, ValueError):
        return
    raise AssertionError("Expected a storage error")


with TemporaryDirectory() as folder:
    app.APP_DIR = Path(folder)
    f = app.CONFIG_PATH = app.APP_DIR / "config.json"
    user = "10000001"
    pwd = "test-only-测试%&123456"
    old = dict(account=user, password=pwd, operator="中国联通")
    for record in (old, dict(accounts=[old], current=user),
                   dict(accounts={user: old}, current_account=user, account_order=[user])):
        f.write_text(json.dumps(record), encoding="utf8")
        fake = Mock(saved_accounts={}, account_order=[])
        app.App._load_config(fake)
        fake._storage_warning.assert_not_called()
        fake.password_entry.set_value.assert_called_with(pwd)
        assert fake._stored_default == user
        assert app.read_accounts(f) == (record, False)
        first = f.read_bytes()
        assert user.encode() not in first and pwd.encode() not in first
        app.save_accounts(f, record)
        assert f.read_bytes() != first and app.read_accounts(f) == (record, False)
    for target, name in ((app.os, 'replace'), (app, '_dpapi')):
        before = f.read_bytes()
        with patch.object(target, name, side_effect=OSError("test")):
            must_fail(lambda: app.save_accounts(f, old))
        assert f.read_bytes() == before and list(f.parent.iterdir()) == [f]
    damaged = json.loads(f.read_text())
    damaged["ciphertext"] = damaged["ciphertext"][:-12] + "AAAAAAAAAAAA"
    f.write_text(json.dumps(damaged))
    before = f.read_bytes()
    fake = Mock()
    app.App._load_config(fake)
    assert fake._vault_unreadable is True
    fake._storage_warning.assert_called_once()
    must_fail(lambda: app.App._write_accounts(fake, {}, [], ""))
    assert f.read_bytes() == before
    print("PASS Windows DPAPI, three migrations, write failures and corrupted config protection")
