import importlib.util
import uuid

import pytest

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import ALL_PROVIDERS, CredentialDecryptionError, RuntimeProviderOverlay
from tlmc.config import repo_root
from tlmc.db.models import Account, AgentRun, Round, Task


def test_master_keyring_decrypts_legacy_provider_aad_aliases():
    ring = MasterKeyRing.from_sources(None, generate_master_key())
    aid = uuid.uuid4()

    for old_prov, new_prov in (
        ("zcode", "zai"),
        ("mcode", "minimax"),
        ("codex", "codex_sub"),
        ("claudecode", "claude_sub"),
        ("opencode", "openai_compat"),
    ):
        env, _ = ring.encrypt_json(aid, old_prov, {"token": f"secret-{old_prov}"})
        decrypted = ring.decrypt_json(aid, new_prov, env)
        assert decrypted == {"token": f"secret-{old_prov}"}

    # Unrelated provider still fails authentication tag verification
    env_agy, _ = ring.encrypt_json(aid, "agy", {"token": "s"})
    with pytest.raises(CredentialDecryptionError):
        ring.decrypt_json(aid, "zai", env_agy)


def test_account_models_and_orm_columns_include_decoupled_fields():
    assert set(ALL_PROVIDERS) == {
        "agy",
        "claude_sub",
        "codex_sub",
        "zai",
        "minimax",
        "openai_compat",
        "anthropic_compat",
        "gemini_api",
        "github",
    }
    overlay = RuntimeProviderOverlay(
        provider_id="tlmc-runtime",
        protocol="openai_chat",
        base_url="https://api.deepseek.com/v1",
        api_key="sk-test",
    )
    assert overlay.protocol == "openai_chat"

    assert Account.__table__.c.provider_id.type.length == 64
    assert "affinity_provider_id" in Task.__table__.c
    assert "affinity_coding_agent" in Task.__table__.c
    assert "pinned_profile_name" in Task.__table__.c
    assert "last_prover_provider_id" in Task.__table__.c
    assert "reviewer_agent_profile" in Round.__table__.c
    assert "reviewer_coding_agent" in Round.__table__.c
    assert "reviewer_thinking_effort" in Round.__table__.c
    assert "agent_profile" in AgentRun.__table__.c
    assert "provider_id" in AgentRun.__table__.c
    assert "model" in AgentRun.__table__.c
    assert "thinking_effort" in AgentRun.__table__.c


def test_migration_0005_module_loads_and_chains_from_0004():
    mig_path = repo_root() / "migrations" / "versions" / "0005_decouple_agent_account.py"
    assert mig_path.is_file()
    spec = importlib.util.spec_from_file_location("mig0005", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0005"
    assert mod.down_revision == "0004"
    assert callable(mod.upgrade) and callable(mod.downgrade)
