import pytest
from scripts.stack_lock import acquire, holder, release, require_holder


def test_stack_lock_is_exclusive(tmp_path):
    p = tmp_path / "lock"
    acquire("lane-a", p)
    acquire("lane-a", p)  # re-entrant
    with pytest.raises(RuntimeError, match="lane-a"):
        acquire("lane-b", p)
    with pytest.raises(RuntimeError):
        release("lane-b", p)
    acquire("lane-b", p, stale_after_seconds=0)  # stale takeover
    assert holder(p) == "lane-b"
    release("lane-b", p)
    assert holder(p) is None


def test_docker_commands_require_lock_holder(tmp_path):
    p = tmp_path / "lock"
    require_holder(None, p)  # human/solo: no check
    with pytest.raises(RuntimeError):
        require_holder("lane-a", p)  # unheld
    acquire("lane-b", p)
    with pytest.raises(RuntimeError, match="lane-b"):
        require_holder("lane-a", p)
    require_holder("lane-b", p)
