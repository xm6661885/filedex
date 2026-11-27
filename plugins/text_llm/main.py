"""LLM summary of code-like text files; full text kept by default (strict substring search)."""
import importlib.util, os

from filedex import llm  # options["llm"] = resolved provider settings (injected by discovery)

HERE = os.path.dirname(os.path.abspath(__file__))

_spec = importlib.util.spec_from_file_location("filedex_text_decode", os.path.join(os.path.dirname(HERE), "text", "main.py"))
_text = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_text)


def check(options):
    return llm.check(options.get("llm"))


def incomplete(body, options):
    """Rows stored before empty replies became errors: the summary marker with nothing after it."""
    b = (body or "").strip()
    return b.startswith("【LLM 概括】") and not b[len("【LLM 概括】"):].split("\n\n", 1)[0].strip()


def extract(path, options):
    content = _text.extract(path, {"max_bytes": 20_000_000})
    if not content:
        return content
    if len(content.strip()) < int(options.get("min_chars", 200)):
        return content  # too small to be worth an API call
    snippet = content[: int(options.get("max_input_chars", 12000))]
    summary = llm.chat(options["llm"], options["prompt"].format(path=path, content=snippet),
                       max_tokens=int(options.get("max_output_tokens") or 2000))
    if options.get("include_full_text", True):
        return f"【LLM 概括】{summary}\n\n{content}"
    return f"【LLM 概括】{summary}"
