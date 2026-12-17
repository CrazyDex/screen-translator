"""Сервер для расширения браузера без интерфейса программы — для проверки расширения на Linux и в CI.

    python tools/page_server_dev.py --model models/opus-mt-tc-big-en-ru [--ai]

С --ai запускает ИИ-переводчик (нужны ST_LLAMA_SERVER и ST_LLM_MODEL или скачанная модель).
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from screen_translator import __version__  # noqa: E402
from screen_translator.core.pageserver import PageServer  # noqa: E402
from screen_translator.core.pagetr import PageTranslator  # noqa: E402
from screen_translator.core.translator import Translator  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--threads", type=int, default=0)
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    pt = PageTranslator(Translator(a.model, device="cpu", threads=a.threads))
    if a.ai:
        from screen_translator.core import llm as L

        server = L.LlmServer(L.server_exe(), L.model_path(), gpu="off", threads=a.threads)
        server.start(timeout=600)
        pt.llm = L.LlmTranslator(server, pt.fast.glossary)

    def status():
        return {"ready": True, "sites_mode": "extension", "ai": pt.llm is not None,
                "ai_device": "процессор" if pt.llm else ""}
    srv = PageServer(status, pt.translate, __version__)
    if not srv.start():
        sys.exit(1)
    print(f"READY {srv.port}", flush=True)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
