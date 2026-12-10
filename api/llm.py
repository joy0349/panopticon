"""The one way Panopticon talks to a language model: one local OpenAI-compatible model server, a short list of models, nothing else.

Personal data goes into these prompts, so the destination is checked here and not only configured:
the address must be one of the hosts in LLM_ALLOWED_HOSTS, redirects are refused, and the key must be able
to see only the configured chat and embedding models (a wider key is refused)."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get("LLM_URL", "").rstrip("/")
# Only these hosts may ever receive a prompt. Required, with no default: unset means every call is refused.
# Deliberately not derived from LLM_URL, so a mistyped or redirected URL cannot widen it.
LOCAL_HOSTS = {h.strip() for h in os.environ.get("LLM_ALLOWED_HOSTS", "").split(",") if h.strip()}
MODEL = os.environ.get("LLM_MODEL", "qwen3-30b-a3b")        # digest, receipts, document reading
ASK_MODEL = os.environ.get("LLM_ASK_MODEL", "qwen4-35b-a3b")  # the model Ask talks to (tool calls)
EMBED_MODEL = os.environ.get("LLM_EMBED_MODEL", "bge-m3")
EMBED_SIZE = 1024  # the database columns are vector(1024); a model with another size is refused
# Optional second, faster Ask model the page may offer; empty means Ask has only ASK_MODEL.
ASK_FAST_MODEL = os.environ.get("LLM_ASK_FAST_MODEL", "")
ASK_MODELS = (ASK_MODEL, ASK_FAST_MODEL) if ASK_FAST_MODEL else (ASK_MODEL,)
# Tokens of conversation Ask lets each build up before forcing an answer (a small-context model needs far less).
ASK_CONTEXT = {ASK_MODEL: int(os.environ.get("LLM_ASK_CONTEXT", "40000"))}
if ASK_FAST_MODEL:
    ASK_CONTEXT[ASK_FAST_MODEL] = int(os.environ.get("LLM_ASK_FAST_CONTEXT", "6000"))
# Short notes shown beside each Ask model, as JSON: {"model-name": "fast, weaker"}
try:
    ASK_MODEL_NOTES = {str(k): str(v) for k, v in json.loads(os.environ.get("LLM_ASK_MODEL_NOTES", "{}")).items()}
except (ValueError, AttributeError):
    ASK_MODEL_NOTES = {}
# The key may see only these models; a wider key is refused, so a route to an outside provider is caught.
ALLOWED = {MODEL, EMBED_MODEL, *ASK_MODELS}


class Unavailable(Exception):
    """No answer from the model; the message is safe to show."""


class Rejected(Unavailable):
    """The server answered, and would not take this request."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def configured() -> bool:
    return bool(os.environ.get("LLM_API_KEY"))


def check_destination(url: str, models: list[str], wanted: str = MODEL) -> None:
    if urllib.parse.urlsplit(url).hostname not in LOCAL_HOSTS:
        raise Unavailable("refused: the model address is not the local model server")
    if not set(models) <= ALLOWED:
        raise Unavailable("refused: the key can reach other models than the local ones it is for")
    if wanted not in models:
        raise Unavailable(f"the key cannot reach {wanted}")


def _request(path: str, body: dict | None, timeout: float) -> dict:
    if not configured():
        raise Unavailable("no model key is configured")
    request = urllib.request.Request(
        URL + path, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}", "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({})).open(request, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as exc:
        kind = Rejected if exc.code in (400, 413, 500) else Unavailable
        raise kind(f"the model server answered {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
        raise Unavailable("the model server did not answer") from None


def verify(wanted: str) -> None:
    """Asked before anything personal is sent."""
    if urllib.parse.urlsplit(URL).hostname not in LOCAL_HOSTS:
        check_destination(URL, [], wanted)
    check_destination(URL, [m["id"] for m in _request("/models", None, 30)["data"]], wanted)


def embed(texts: list[str], timeout: float = 300) -> list[list[float]]:
    """Each text as numbers, for comparing meanings."""
    verify(EMBED_MODEL)
    try:
        data = _request("/embeddings", {"model": EMBED_MODEL, "input": texts}, timeout)["data"]
        out = [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]
    except (KeyError, TypeError):
        raise Unavailable("the model server sent no numbers") from None
    if len(out) != len(texts) or any(len(v) != EMBED_SIZE for v in out):
        raise Unavailable("the model server sent numbers of the wrong shape")
    return out


def chat(system: str, user: str, max_tokens: int, schema: dict | None = None, timeout: float = 600) -> str:
    verify(MODEL)
    body = {"model": MODEL, "max_tokens": max_tokens, "temperature": 0,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
    try:
        text = _request("/chat/completions", body, timeout)["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise Unavailable("the model server sent no text") from None
    return (text or "").split("</think>")[-1].strip()


def chat_messages(messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 1200, timeout: float = 600, model: str = ASK_MODEL) -> dict:
    """One step of a conversation with the Ask model: {"content": str, "tool_calls": [{"id", "name", "arguments": dict}]}.

    Sent per request because the server's own defaults hurt tool calls: no repeat/presence penalty, no thinking.
    reasoning_effort is never sent (the template answers 500 to "medium")."""
    if model not in ASK_MODELS:
        raise Unavailable("that model is not one Ask may use")
    verify(model)
    body = {"model": model, "max_tokens": max_tokens, "temperature": 0, "presence_penalty": 0,
            "chat_template_kwargs": {"enable_thinking": False}, "messages": messages}
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    try:
        message = _request("/chat/completions", body, timeout)["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise Unavailable("the model server sent no text") from None
    calls = []
    for call in message.get("tool_calls") or []:
        try:
            raw = call["function"]["arguments"]
            args = json.loads(raw) if isinstance(raw, str) else raw
            calls.append({"id": str(call.get("id") or f"call_{len(calls)}"), "name": str(call["function"]["name"]),
                          "arguments": args if isinstance(args, dict) else {}, "raw": raw if isinstance(raw, str) else json.dumps(raw)})
        except (KeyError, TypeError, ValueError):
            calls.append({"id": str(call.get("id") or f"call_{len(calls)}"), "name": "", "arguments": {}, "raw": ""})
    return {"content": (message.get("content") or "").split("</think>")[-1].strip(), "tool_calls": calls}
