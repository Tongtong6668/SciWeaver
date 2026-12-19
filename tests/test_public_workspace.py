"""No live provider, Cloudflare or research traffic. All identities are fictional."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from sciweaver import access
from sciweaver.llm.client import LLMError
from sciweaver.rendering import publication
from sciweaver.ui import visitor


ROOT = Path(__file__).resolve().parents[1]


def _open():
    return AppTest.from_file(str(ROOT / "public_app.py"), default_timeout=15).run()


def _button(at, name):
    return next(b for b in at.button if b.label == name)


@pytest.fixture
def private(monkeypatch, tmp_path):
    path = tmp_path / "admins.txt"
    path.write_text("a@example.org\nb@example.org\n", encoding="utf-8")
    (tmp_path / "publication_credits.txt").write_text("初审｜PrivateEditor", encoding="utf-8")
    monkeypatch.setenv("SCIWEAVER_ADMIN_FILE", str(path))
    monkeypatch.setenv("SCIWEAVER_ACCESS_TEAM", "test-team")
    monkeypatch.setenv("SCIWEAVER_ACCESS_AUD", "test-audience")
    monkeypatch.setenv("SCIWEAVER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LLM_API_KEY", "host-test-sentinel")
    return tmp_path


@pytest.mark.parametrize("address, permitted", [
    ("A@Example.org", True), ("b@example.org", True),
    ("unrelated@example.org", False), ("", False),
])
def test_admin_identity(private, monkeypatch, address, permitted):
    def verify(token, issuer, audience):
        assert (token, issuer, audience) == ("fixture", "https://test-team.cloudflareaccess.com", "test-audience")
        return {"email": address}
    monkeypatch.setattr(access, "_verify", verify)
    assert access.authorized({"Cf-Access-Jwt-Assertion": "fixture"}) is permitted
    assert not access.authorized({"Cf-Access-Authenticated-User-Email": "a@example.org"})


def test_unverified_admin_cannot_open_workspace(private, monkeypatch):
    def invalid(*args):
        raise ValueError("untrusted assertion")
    monkeypatch.setattr(access, "_verify", invalid)
    assert not access.authorized({"Cf-Access-Jwt-Assertion": "fixture"})
    at = AppTest.from_file(str(ROOT / "admin_app.py"), default_timeout=15).run()
    assert not at.exception and at.error and not at.text_input


def test_key_required_and_never_falls_back(private, monkeypatch):
    calls = []
    monkeypatch.setattr(visitor, "make_client", lambda *args: calls.append(args))
    at = _open()
    assert not at.exception and not at.error
    next(t for t in at.text_input if t.label == "科普选题").input("Example").run()
    _button(at, "检索文献并生成初稿").click().run()
    assert at.warning and not calls and not at.exception and not at.error
    assert not list(private.glob("*.db"))


def test_isolated_sessions_and_layout(private):
    a = _open()
    a.text_input(key="visitor_key").input("first-test-key").run()
    a.radio(key="visitor_mode").set_value(visitor._MODES[1]).run()
    a.text_area(key="visitor_editor").input(publication.SAMPLE).run()
    assert not a.exception and not a.error
    assert a.selectbox(key="p_theme").value == publication.KEY
    assert "PrivateEditor" not in next(t for t in a.text_area if t.label == "编校署名").value
    b = _open()
    b.radio(key="visitor_mode").set_value(visitor._MODES[1]).run()
    assert not b.text_input(key="visitor_key").value and not b.text_area(key="visitor_editor").value
    a.radio(key="visitor_mode").set_value(visitor._MODES[2]).run()
    assert a.text_area(key="visitor_editor").value == publication.SAMPLE
    a.button(key="guest_proof_run").click().run()
    assert a.code and not a.exception and not a.error
    a.selectbox(key="visitor_provider").select("DeepSeek").run()
    assert not a.text_input(key="visitor_key").value
    assert a.text_area(key="visitor_editor").value == publication.SAMPLE
    _button(a, "清空本次会话").click().run()
    assert not a.exception and "_draft" not in a.session_state
    assert "_guest_proof_local" not in a.session_state
    assert not list(private.glob("*.db"))


def test_writer_injected_no_store_or_duplicate(private, monkeypatch):
    clients = []

    class Pipeline:
        def __init__(self, settings, store, client):
            assert not settings.llm.configured and not settings.tools.any_configured
            assert store is None and not client.demo
            assert settings.root != private
            clients.append(client)

        def run(self, topic, **kwargs):
            kwargs["on_step"]("plan", "sensitive message", {})
            return SimpleNamespace(markdown="Sample draft", review=None, status="未运行")

    monkeypatch.setattr(visitor, "ArticlePipeline", Pipeline)
    at = _open()
    next(t for t in at.text_input if t.label == "科普选题").input("Example")
    at.text_input(key="visitor_key").input("test-only-key").run()
    _button(at, "检索文献并生成初稿").click().run()
    assert len(clients) == 1 and not at.exception and not at.error
    with pytest.raises(LLMError):
        clients[0].think([])
    _button(at, "将初稿放入编辑器（替换当前文本）").click().run()
    assert len(clients) == 1 and at.text_area(key="visitor_editor").value == "Sample draft"
    assert not list(private.glob("*.db"))
