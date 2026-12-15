from scripts.check_ownership import OWNERSHIP, owner_of, violations


def test_ownership_rejects_foreign_files():
    assert violations("lane-b", ["services/mcp_data/app.py", "compose/agents.yaml"]) == []
    assert violations("lane-b", ["compose.yaml", "scripts/cli.py"]) == ["compose.yaml", "scripts/cli.py"]
    assert violations("lane-c", ["data_gen/generate.py", "docs/superpowers/plans/x.md"]) == []
    assert owner_of("compose.gpu.yaml") == "lane-a"
    assert owner_of("infra/litellm/mcp_servers.py") == "lane-b"
    assert owner_of("infra/litellm/render_config.py") == "lane-a"
    assert owner_of("tests/checkpoints/cp4.py") == "lane-b"
    assert owner_of("tests/checkpoints/cp6.py") == "lane-c"
    assert set(OWNERSHIP) == {"lane-a", "lane-b", "lane-c"}
