import json
import threading
from http.server import HTTPServer, SimpleHTTPRequestHandler

from screen_translator import updater
from screen_translator.ui.hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse


def test_parse_hotkeys():
    assert parse("Ctrl+Alt+T") == (MOD_CONTROL | MOD_ALT, ord("T"))
    assert parse("Ctrl+Shift+F5") == (MOD_CONTROL | MOD_SHIFT, 0x74)
    assert parse("Alt+1") == (MOD_ALT, ord("1"))
    assert parse("Ctrl+Alt") is None
    assert parse("") is None
    assert parse("Ctrl+A+B") is None


def test_version_compare():
    assert updater.is_newer("1.0.1", "1.0.0")
    assert updater.is_newer("1.10.0", "1.9.9")
    assert not updater.is_newer("1.0.0", "1.0.0")
    assert not updater.is_newer("0.9", "1.0.0")


def test_check_and_download_from_local_server(tmp_path, monkeypatch):
    exe = tmp_path / "ScreenTranslator-Update-9.9.9.exe"
    exe.write_bytes(b"MZ" + b"x" * 5000)
    import hashlib
    (tmp_path / (exe.name + ".sha256")).write_text(hashlib.sha256(exe.read_bytes()).hexdigest() + "  " + exe.name)

    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(tmp_path), **k)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    (tmp_path / "latest.json").write_text(json.dumps({
        "tag_name": "v9.9.9", "body": "Что нового",
        "assets": [{"name": exe.name, "browser_download_url": f"{base}/{exe.name}", "size": exe.stat().st_size},
                   {"name": exe.name + ".sha256", "browser_download_url": f"{base}/{exe.name}.sha256", "size": 80}]}))
    monkeypatch.delenv("HTTP_PROXY", raising=False)
    monkeypatch.delenv("http_proxy", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    info = updater.check(f"{base}/latest.json")
    assert info and info.version == "9.9.9" and info.sha256_url
    seen = []
    p = updater.download(info, progress=seen.append)
    assert p.read_bytes() == exe.read_bytes() and seen[-1] == 100
    # повреждённый файл
    (tmp_path / (exe.name + ".sha256")).write_text("0" * 64)
    p.unlink()
    try:
        updater.download(info)
        raise AssertionError("ожидалась ошибка")
    except updater.UpdateError as e:
        assert "повреждён" in str(e)
    srv.shutdown()


def test_no_release_means_no_update(tmp_path):
    (tmp_path / "latest.json").write_text(json.dumps({"tag_name": "v0.0.1", "assets": []}))
    url = (tmp_path / "latest.json").as_uri()
    assert updater.check(url) is None
