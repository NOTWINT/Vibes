"""Unit tests for SiteResolver and direct Edge launcher."""

from vibes.config import DEFAULT_CUSTOM_BOOKMARKS, VibesConfig
from vibes.models import ActionType, VibesMode, WindowContext
from vibes.router.fast_path import FastPathRouter
from vibes.router.site_resolver import SiteResolver, normalize_site_query
from vibes.windows_control.app_launcher import AppLauncher
from vibes.windows_control.browser_launcher import open_url_in_edge


def test_normalize_site_query_and_spoken_tlds():
    assert normalize_site_query("open apple's website") == ("apple", False)
    assert normalize_site_query("open pornhub in private") == ("pornhub", True)
    assert normalize_site_query("open wikipedia dot org") == ("wikipedia.org", False)
    assert normalize_site_query("you tube") == ("youtube", False)


def test_site_resolver_bookmarks_domains_and_overrides():
    cfg = VibesConfig()
    resolver = SiteResolver(bookmarks=cfg.custom_bookmarks)

    assert resolver.resolve_fast("open apple's website") == ("https://www.apple.com", False)
    assert resolver.resolve_fast("open pornhub") == ("https://www.pornhub.org", False)
    assert resolver.resolve_fast("open pornhub in private") == ("https://www.pornhub.org", True)
    assert resolver.resolve_fast("open wikipedia dot org") == ("https://wikipedia.org", False)

    # Custom override priority
    resolver.update_bookmarks({**cfg.custom_bookmarks, "apple": "https://developer.apple.com"})
    assert resolver.resolve_fast("open apple's website") == ("https://developer.apple.com", False)


def test_bare_site_trigger_when_input_not_focused():
    cfg = VibesConfig()
    resolver = SiteResolver(bookmarks=cfg.custom_bookmarks)
    fp = FastPathRouter()

    ctx_nofocus = WindowContext(hwnd=1, process_name="explorer.exe", is_input_focused=False)
    res = fp.route("Pornhub", VibesMode.AUTO, context=ctx_nofocus, site_resolver=resolver)
    assert res is not None
    assert res.actions[0].type == ActionType.OPEN_URL
    assert res.actions[0].args["url"] == "https://www.pornhub.org"

    # When typing inside an input in AUTO mode, bare word should NOT hijack dictation
    ctx_focus = WindowContext(hwnd=2, process_name="notepad.exe", is_input_focused=True)
    res_focus = fp.route("Apple", VibesMode.AUTO, context=ctx_focus, site_resolver=resolver)
    assert res_focus is None


def test_open_url_in_edge_passes_inprivate_flag(monkeypatch):
    monkeypatch.setattr(
        "vibes.windows_control.browser_launcher.find_edge_executable",
        lambda: r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    )
    calls = []

    def fake_popen(args, **_kw):
        calls.append(args)

    assert open_url_in_edge("https://www.pornhub.org", inprivate=True, popen_fn=fake_popen) is True
    assert calls[0][1:] == ["-inprivate", "https://www.pornhub.org"]


def test_app_launcher_blocks_uninstall_and_prevents_instagram_telegram_cross_match(tmp_path):
    start_menu = tmp_path / "StartMenu"
    start_menu.mkdir()
    (start_menu / "Telegram.lnk").write_text("tg", encoding="utf-8")
    (start_menu / "Uninstall Telegram.lnk").write_text("unins", encoding="utf-8")
    (start_menu / "App Updater.lnk").write_text("upd", encoding="utf-8")

    launcher = AppLauncher()
    launcher.build_index(roots=[start_menu])

    assert "telegram" in launcher._index
    assert "uninstall telegram" not in launcher._index
    assert "app updater" not in launcher._index

    # "instagram" must NEVER fuzzy-match "Telegram" or "Uninstall Telegram"
    assert launcher.find("instagram") is None

    # Exact installed app ("open telegram") launches desktop app, while "open instagram" opens Edge URL
    fp = FastPathRouter()
    tg_res = fp.route("open telegram", VibesMode.AUTO, app_launcher=launcher)
    assert tg_res is not None
    assert tg_res.actions[0].type == ActionType.OPEN_APP
    assert tg_res.actions[0].args["name"] == "telegram"

    ig_res = fp.route("open instagram", VibesMode.AUTO, app_launcher=launcher)
    assert ig_res is not None
    assert ig_res.actions[0].type == ActionType.OPEN_URL
    assert ig_res.actions[0].args["url"] == "https://www.instagram.com"


def test_legacy_config_with_empty_custom_bookmarks_merges_defaults(tmp_path):
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text('{"custom_bookmarks": {"myblog": "https://myblog.dev"}}', encoding="utf-8")

    loaded = VibesConfig.load(cfg_path)
    assert loaded.custom_bookmarks["myblog"] == "https://myblog.dev"
    for k, v in DEFAULT_CUSTOM_BOOKMARKS.items():
        assert loaded.custom_bookmarks[k] == v

