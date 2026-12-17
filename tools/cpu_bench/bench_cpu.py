"""Проба перевода на процессоре: Opus-MT (CTranslate2 int8) и TranslateGemma 4B (llama.cpp, Q4_K_M).

Берёт только вымышленные строки из strings.json рядом со скриптом. Ничего не читает с экрана,
не делает OCR, не берёт кэш и историю переводов, не ходит в сеть (кроме 127.0.0.1 к своему llama-server).
Цель — прикинуть, сколько процессора и памяти нужно серверу перевода без видеокарты.

    python tools/cpu_bench/bench_cpu.py --opus <папка модели> [--gguf <файл .gguf> --llama-server <exe>]
           [--threads 1,2,4] [--clients 1,2,4] [--out result.json]

Что меряется:
  Opus-MT    — загрузка и память; задержка одной строки (надпись / предложение / абзац) при разном числе
               потоков; пропускная способность пачкой; несколько одновременных клиентов (inter_threads).
  TranslateGemma — запуск llama-server только на процессоре (-ngl 0 --device none, как в программе),
               память процесса, задержка абзаца и надписи, скорость чтения подсказки и выдачи токенов,
               одновременные клиенты (-np N).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

# Подсказка та же, что в программе: замер должен совпадать с тем, что реально считает TranslateGemma.
from screen_translator.core.llm import PROMPT, SHORT_NOTE  # noqa: E402


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def summary(xs: list[float]) -> dict:
    return {"n": len(xs), "p50_ms": round(pct(xs, .5) * 1000), "p95_ms": round(pct(xs, .95) * 1000),
            "mean_ms": round(statistics.mean(xs) * 1000) if xs else 0}


def rss_mb(pid: int | None = None) -> float:
    p = psutil.Process(pid or os.getpid())
    return round(p.memory_info().rss / 2**20)


def machine() -> dict:
    cpu = platform.processor() or ""
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
        flags = Path("/proc/cpuinfo").read_text()
        isa = [f for f in ("avx2", "avx512f", "avx512_vnni", "avx_vnni") if f" {f}" in flags]
    except OSError:
        isa = []
    return {"cpu": cpu, "logical_cpus": os.cpu_count(), "ram_gb": round(psutil.virtual_memory().total / 2**30),
            "isa": isa, "python": platform.python_version(), "os": platform.platform()}


# ---------------------------------------------------------------- Opus-MT

class Opus:
    def __init__(self, model_dir: Path, threads: int, inter: int = 1):
        import ctranslate2
        import sentencepiece as spm
        t0 = time.perf_counter()
        self.model = ctranslate2.Translator(str(model_dir), device="cpu", compute_type="int8",
                                            intra_threads=threads, inter_threads=inter)
        self.sp_src = spm.SentencePieceProcessor(model_file=str(model_dir / "source.spm"))
        self.sp_tgt = spm.SentencePieceProcessor(model_file=str(model_dir / "target.spm"))
        meta = json.loads((model_dir / "meta.json").read_text("utf-8")) if (model_dir / "meta.json").exists() else {}
        self.prefix = meta.get("src_prefix", "")
        self.load_s = time.perf_counter() - t0

    def translate(self, sents: list[str]) -> list[str]:
        toks = []
        for s in sents:
            t = self.sp_src.encode(s, out_type=str)[:400]
            toks.append(([self.prefix] if self.prefix else []) + t + ["</s>"])
        # Те же параметры, что в screen_translator/core/translator.py
        res = self.model.translate_batch(toks, beam_size=4, max_decoding_length=300,
                                         repetition_penalty=1.1, no_repeat_ngram_size=0)
        return [self.sp_tgt.decode(r.hypotheses[0]) for r in res]


def split_sentences(p: str) -> list[str]:
    import re
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", p) if s]


def _opus_threads(model_dir: Path, data: dict, th: int) -> tuple[dict, dict]:
    """Одна настройка потоков в отдельном процессе: так память меряется честно, без остатков прошлых замеров."""
    base = rss_mb()
    samples: dict[str, str] = {}
    m = Opus(model_dir, th)
    r: dict = {"load_s": round(m.load_s, 2)}
    m.translate(["Warm up."])
    for kind in ("labels", "sentences", "paragraphs"):
        lat = []
        for s in data[kind]:
            parts = split_sentences(s) if kind == "paragraphs" else [s]
            t0 = time.perf_counter()
            tr = m.translate(parts)
            lat.append(time.perf_counter() - t0)
            if len(samples) < 40:
                samples[s] = " ".join(tr)
        r[kind] = summary(lat)
    # Пачка: все предложения и все предложения абзацев сразу (как при переводе целой страницы).
    batch = data["sentences"] + [x for p in data["paragraphs"] for x in split_sentences(p)]
    chars = sum(len(x) for x in batch)
    t0 = time.perf_counter()
    m.translate(batch)
    dt = time.perf_counter() - t0
    r["batch"] = {"sentences": len(batch), "chars": chars, "s": round(dt, 2),
                  "chars_per_s": round(chars / dt), "sent_per_s": round(len(batch) / dt, 1)}
    r["rss_mb_process"] = rss_mb()
    r["rss_mb_model"] = rss_mb() - base
    return r, samples


def _opus_clients(model_dir: Path, data: dict, c: int) -> dict:
    """c одновременных клиентов: inter_threads = c, потоки процессора делятся поровну."""
    ncpu = os.cpu_count() or 4
    base = rss_mb()
    m = Opus(model_dir, max(1, ncpu // c), inter=c)
    m.translate(["Warm up."] * c)
    jobs = data["sentences"] * 2
    lat: list[float] = []
    lock = threading.Lock()

    def one(s):
        t0 = time.perf_counter()
        m.translate([s])
        with lock:
            lat.append(time.perf_counter() - t0)

    t0 = time.perf_counter()
    with ThreadPoolExecutor(c) as ex:
        list(ex.map(one, jobs))
    wall = time.perf_counter() - t0
    return {**summary(lat), "req_per_s": round(len(jobs) / wall, 1),
            "chars_per_s": round(sum(map(len, jobs)) / wall), "rss_mb_process": rss_mb(),
            "rss_mb_model": rss_mb() - base}


def bench_opus(model_dir: Path, data: dict, threads_list: list[int], clients_list: list[int]) -> dict:
    import multiprocessing as mp
    ctx = mp.get_context("spawn")
    out: dict = {"model": model_dir.name,
                 "disk_mb": round(sum(f.stat().st_size for f in model_dir.iterdir()) / 2**20)}
    for th in threads_list:
        with ctx.Pool(1) as pool:
            r, samples = pool.apply(_opus_threads, (model_dir, data, th))
        out[f"threads_{th}"] = r
        out["samples"] = samples
    conc = {}
    for c in clients_list:
        with ctx.Pool(1) as pool:
            conc[f"clients_{c}"] = pool.apply(_opus_clients, (model_dir, data, c))
    out["concurrency"] = conc
    return out


# ---------------------------------------------------------------- TranslateGemma

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Llama:
    def __init__(self, exe: Path, gguf: Path, threads: int, parallel: int, ctx_per_slot: int = 2048):
        self.port = free_port()
        args = [str(exe), "-m", str(gguf), "--host", "127.0.0.1", "--port", str(self.port),
                "-c", str(ctx_per_slot * parallel), "-np", str(parallel), "-t", str(threads),
                "--no-webui", "-ngl", "0", "--device", "none"]
        t0 = time.perf_counter()
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while True:
            if self.proc.poll() is not None:
                raise RuntimeError("llama-server не запустился: " + " ".join(args))
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except OSError:
                pass
            time.sleep(0.3)
        self.load_s = time.perf_counter() - t0

    def complete(self, text: str) -> dict:
        short = SHORT_NOTE if len(text) < 40 and "." not in text.rstrip(".") else " "
        body = PROMPT.format(hints="", text=text, short=short)
        prompt = f"<start_of_turn>user\n{body}<end_of_turn>\n<start_of_turn>model\n"
        req = json.dumps({"prompt": prompt, "n_predict": min(1024, len(text) // 2 + 64), "temperature": 0,
                          "top_k": 1, "stop": ["<end_of_turn>"], "cache_prompt": False}).encode()
        t0 = time.perf_counter()
        r = urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{self.port}/completion", data=req,
            headers={"Content-Type": "application/json"}), timeout=600)
        d = json.loads(r.read())
        d["_wall"] = time.perf_counter() - t0
        return d

    def rss(self) -> float:
        return rss_mb(self.proc.pid)

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)


def bench_llama(exe: Path, gguf: Path, data: dict, threads_list: list[int], clients_list: list[int]) -> dict:
    out: dict = {"model": gguf.name, "disk_mb": round(gguf.stat().st_size / 2**20)}
    samples = {}
    for th in threads_list:
        srv = Llama(exe, gguf, th, 1)
        r: dict = {"load_s": round(srv.load_s, 1)}
        srv.complete("Hello.")
        pp, tg = [], []
        for kind in ("labels", "sentences", "paragraphs"):
            items = data[kind][:6] if kind != "paragraphs" else data[kind]
            lat = []
            for s in items:
                d = srv.complete(s)
                lat.append(d["_wall"])
                t = d.get("timings", {})
                if t.get("prompt_per_second"):
                    pp.append(t["prompt_per_second"])
                if t.get("predicted_per_second"):
                    tg.append(t["predicted_per_second"])
                if th == threads_list[-1] and len(samples) < 40:
                    samples[s] = d.get("content", "").strip()
            r[kind] = summary(lat)
        r["prompt_tok_per_s"] = round(statistics.mean(pp), 1) if pp else None
        r["gen_tok_per_s"] = round(statistics.mean(tg), 1) if tg else None
        r["rss_mb"] = srv.rss()
        srv.stop()
        out[f"threads_{th}"] = r
    ncpu = os.cpu_count() or 4
    conc = {}
    for c in clients_list:
        srv = Llama(exe, gguf, ncpu, c)
        srv.complete("Hello.")
        jobs = data["sentences"][:8]
        lat = []

        def one(s):
            lat.append(srv.complete(s)["_wall"])

        t0 = time.perf_counter()
        with ThreadPoolExecutor(c) as ex:
            list(ex.map(one, jobs))
        wall = time.perf_counter() - t0
        conc[f"clients_{c}"] = {**summary(lat), "req_per_s": round(len(jobs) / wall, 2),
                                "chars_per_s": round(sum(map(len, jobs)) / wall), "rss_mb": srv.rss()}
        srv.stop()
    out["concurrency"] = conc
    out["samples"] = samples
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--opus", type=Path)
    ap.add_argument("--gguf", type=Path)
    ap.add_argument("--llama-server", type=Path)
    ap.add_argument("--threads", default="1,2,4")
    ap.add_argument("--clients", default="1,2,4")
    ap.add_argument("--llm-threads", default="2,4", help="потоки для TranslateGemma (1 поток слишком долго)")
    ap.add_argument("--out", type=Path, default=Path("cpu_bench_result.json"))
    a = ap.parse_args()
    data = json.loads((HERE / "strings.json").read_text("utf-8"))
    threads = [int(x) for x in a.threads.split(",")]
    clients = [int(x) for x in a.clients.split(",")]
    res: dict = {"machine": machine(), "date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}
    if a.opus:
        print("Opus-MT …", flush=True)
        res["opus_mt"] = bench_opus(a.opus, data, threads, clients)
    if a.gguf and a.llama_server:
        print("TranslateGemma …", flush=True)
        res["translategemma"] = bench_llama(a.llama_server, a.gguf, data,
                                           [int(x) for x in a.llm_threads.split(",")], clients)
    a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps({k: v for k, v in res.items()}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
