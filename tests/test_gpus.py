from screen_translator import gpus
from screen_translator.gpus import Adapter

INTEL = Adapter(0, "Intel(R) UHD Graphics 620", 0x8086, 128)
GTX = Adapter(1, "NVIDIA GeForce GTX 1050 with Max-Q Design", 0x10DE, 4007)
RTX = Adapter(1, "NVIDIA GeForce RTX 4060 Laptop GPU", 0x10DE, 8188)


def test_auto_picks_discrete_card():
    assert gpus.resolve("auto", [INTEL, GTX]) == GTX
    assert gpus.resolve("auto", [INTEL]) == INTEL
    assert gpus.resolve("off", [INTEL, GTX]) is None
    assert gpus.resolve("gpu:Intel(R) UHD Graphics 620", [INTEL, GTX]) == INTEL
    assert gpus.resolve("gpu:Missing card", [INTEL, GTX]) is None


def test_old_values_are_migrated():
    assert gpus.normalize("on") == "auto"
    assert gpus.normalize("bogus") == "auto"
    assert gpus.normalize("off") == "off"


def test_ai_needs_enough_video_memory():
    ok, why = gpus.ai_fit(GTX, model_mb=2375)
    assert not ok and "3,9" in why and "4,3" in why
    assert not gpus.ai_fit(INTEL, model_mb=2375)[0]
    assert gpus.ai_fit(RTX, model_mb=2375)[0]


def test_vulkan_and_directx_names_match():
    assert gpus.same_card("Intel(R) UHD Graphics 620", "Intel UHD Graphics 620")
    assert not gpus.same_card("Intel(R) UHD Graphics 620", "NVIDIA GeForce GTX 1050")


def test_games_profile_keeps_ai_off_the_video_card():
    from screen_translator import config
    s = config.Settings(profile="reading", ai_gpu="auto")
    config.switch_profile(s, "games")
    assert s.ai_gpu == "off"
