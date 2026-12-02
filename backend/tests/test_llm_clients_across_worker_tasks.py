"""El worker corre cada tarea en un event loop nuevo (run_async → asyncio.run).

Los clientes de IA guardados entre tareas traían conexiones del loop anterior,
ya cerrado, y la segunda tarea fallaba con "Connection error." en todos los
proveedores a la vez (producción, 2026-12-02). Aquí se reproduce con un
servidor HTTP real que mantiene la conexión abierta (keep-alive), como Groq.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.config import settings
from app.services import llm_client
from app.workers.task_helpers.common import run_async


class _FakeGroq(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive: la conexión queda en el pool del cliente
    calls = 0

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        type(self).calls += 1
        body = json.dumps({
            "id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": f"respuesta {type(self).calls}"}}],
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_groq_only(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeGroq)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "GROQ_API_KEY", "k")
    monkeypatch.setattr(settings, "GROQ_CHAT_MODEL", "m")
    monkeypatch.setattr(settings, "GROQ_CHAT_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    for name in ("CLOUDFLARE_API_TOKEN", "GEMINI_API_KEY", "MISTRAL_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setattr(settings, name, "")
    llm_client._openai_clients.clear()
    llm_client._anthropic_client = None
    yield
    server.shutdown()
    llm_client._openai_clients.clear()


def test_second_worker_task_still_reaches_the_ai(fake_groq_only):
    ask = lambda: llm_client.chat_completion([{"role": "user", "content": "hola"}], max_tokens=20)
    assert run_async(ask()) == "respuesta 1"
    # Otra tarea del worker = otro event loop. Antes: "Connection error." y
    # (sin más proveedores) la tarea tronaba.
    assert run_async(ask()) == "respuesta 2"
    assert run_async(ask()) == "respuesta 3"
    assert llm_client._openai_clients == {}  # cada tarea deja todo cerrado


# ─── Llaves muertas: se dejan de intentar unas horas ─────────────────────────

class _DeadKey(BaseHTTPRequestHandler):
    """Contesta 401 como OpenRouter ("User not found") y Anthropic ("invalid x-api-key")."""
    protocol_version = "HTTP/1.1"
    calls = 0

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        type(self).calls += 1
        body = json.dumps({"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}}).encode()
        self.send_response(401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def servers(monkeypatch):
    dead = ThreadingHTTPServer(("127.0.0.1", 0), _DeadKey)
    ok = ThreadingHTTPServer(("127.0.0.1", 0), _FakeGroq)
    for srv in (dead, ok):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    _DeadKey.calls = 0
    _FakeGroq.calls = 0
    for name in ("GROQ_API_KEY", "CLOUDFLARE_API_TOKEN", "GEMINI_API_KEY", "MISTRAL_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setattr(settings, name, "")
    llm_client._openai_clients.clear()
    llm_client._anthropic_client = None
    yield f"http://127.0.0.1:{dead.server_port}", f"http://127.0.0.1:{ok.server_port}"
    dead.shutdown()
    ok.shutdown()
    llm_client._openai_clients.clear()
    llm_client._anthropic_client = None


async def test_dead_free_key_is_skipped_after_the_first_401(servers, monkeypatch):
    dead_url, ok_url = servers
    # Groq con llave muerta, Gemini sana.
    monkeypatch.setattr(settings, "GROQ_API_KEY", "muerta")
    monkeypatch.setattr(settings, "GROQ_CHAT_MODEL", "m1,m2")
    monkeypatch.setattr(settings, "GROQ_CHAT_BASE_URL", f"{dead_url}/v1")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(settings, "GEMINI_MODEL", "g")
    monkeypatch.setattr(settings, "GEMINI_BASE_URL", f"{ok_url}/v1")

    ask = lambda: llm_client.chat_completion([{"role": "user", "content": "hola"}], max_tokens=20)
    assert await ask() == "respuesta 1"
    assert _DeadKey.calls == 1  # el 2º modelo de Groq ni se intenta: misma llave
    assert await ask() == "respuesta 2"
    assert await ask() == "respuesta 3"
    assert _DeadKey.calls == 1  # ya no se pierde tiempo con la llave muerta

    # Pasadas las horas de pausa se vuelve a intentar (por si ya la cambiaron).
    _, err = llm_client._dead_keys["Groq"]
    llm_client._dead_keys["Groq"] = (0.0, err)
    assert await ask() == "respuesta 4"
    assert _DeadKey.calls == 2


async def test_dead_anthropic_key_fails_the_same_without_calling_again(servers, monkeypatch):
    import anthropic

    dead_url, _ = servers
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "muerta")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", dead_url)

    for _ in range(3):
        # El agente del cliente atrapa anthropic.APIError: el error debe ser el mismo tipo.
        with pytest.raises(anthropic.AuthenticationError):
            await llm_client.chat_completion([{"role": "user", "content": "hola"}], max_tokens=20)
    assert _DeadKey.calls == 1
