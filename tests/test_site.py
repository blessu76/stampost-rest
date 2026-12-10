import hashlib
import json
import re
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch
from xml.etree import ElementTree as ET

from scripts import build_site as site


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def find(self, tag, **selectors):
        return [
            attrs for name, attrs in self.tags
            if name == tag and all(key in attrs and attrs[key] == value for key, value in selectors.items())
        ]


class SiteTests(unittest.TestCase):
    def test_locked_web_kit(self):
        pkg = site.ROOT / "vendor/ipe_web_kit"
        lines = pkg.with_suffix(".lock").read_text(encoding="utf-8").splitlines()
        lock = dict(line.split("=", 1) for line in lines)
        self.assertEqual((pkg / "KIT_VERSION").read_text().split(), [lock["tag"], lock["commit"]])
        self.assertEqual(hashlib.sha256((pkg / "MANIFEST.sha256").read_bytes()).hexdigest(), lock["manifest_sha256"])

    def test_languages_and_game_metadata(self):
        self.assertEqual(set(site.COPY), set(site.languages.SUPPORTED))
        for lang, copy in site.COPY.items():
            with self.subTest(lang=lang):
                self.assertEqual(len(copy["stamps"]), 3)
                self.assertEqual(set(copy), set(site.COPY["en"]))
                page_path = site.PUBLIC / site.route(lang).lstrip("/") / "index.html"
                page = Page(page_path)
                self.assertEqual(len(page.find("html", lang=lang)), 1)
                self.assertCountEqual(
                    [option["lang"] for option in page.find("option")],
                    site.languages.SUPPORTED,
                )
                button, = page.find("button", **{"data-store-url": site.APP_STORE})
                self.assertIn("disabled", button)
                self.assertFalse(page.find("a", href=site.APP_STORE))
                game_json = page_path.read_text(encoding="utf-8").split(
                    '<script type="application/ld+json">', 1
                )[1].split("</script>", 1)[0]
                game = json.loads(game_json)["@graph"][1]
                self.assertEqual(game["@type"], ["VideoGame", "MobileApplication"])
                self.assertEqual(game["inLanguage"], lang)
                self.assertEqual(game["name"], copy["name"])

    def test_play_page_explains_rules_in_every_language(self):
        points = (1, 3, 6, 10, 15, 21)
        self.assertEqual([site.batch_points(n) for n in range(1, 7)], list(points))
        self.assertEqual(site.BATCH_ROWS, 6)
        self.assertEqual(site.COPY["ko"]["how"], "노는 법")
        for lang in site.languages.SUPPORTED:
            copy = site.COPY[lang]
            with self.subTest(lang=lang):
                page_path = site.PUBLIC / site.route(lang, "play/").lstrip("/") / "index.html"
                self.assertTrue(page_path.is_file())
                html = page_path.read_text(encoding="utf-8")
                page = Page(page_path)
                self.assertEqual(len(page.find("html", lang=lang)), 1)
                self.assertIn(f'<h2 id="game-guide-title">{site.esc(copy["how"])}</h2>', html)
                self.assertEqual(len(copy["steps"]), 5)
                for step in copy["steps"]:
                    self.assertIn(f"<li>{site.esc(step)}</li>", html)
                # 규칙 숫자는 단계마다 제자리에 정확히 — round.dart: 45초 · 대기줄 6 · n(n+1)/2 · 오답 −2 · 0점 하한
                self.assertIn("n(n+1)/2", copy["steps"][3])
                numbers = [re.findall(r"\d+", step.replace("n(n+1)/2", "")) for step in copy["steps"]]
                expected = [{"45"}, {"6"}, set(), set(), {"2", "0"}]
                for found, facts in zip(numbers, expected):
                    self.assertLessEqual(facts, set(found))
                    self.assertLessEqual(set(found), facts | {"1"})  # ja: 「1ラウンド」
                self.assertIn(site.esc(copy["appText"]), html)
                for n, base in enumerate(points, start=1):
                    self.assertIn(f"<tr><td>{n}</td><td>+{base}</td></tr>", html)
                self.assertEqual(len(copy["rushRules"]), 3)
                for rule in copy["rushRules"]:
                    self.assertIn(f"<li>{site.esc(rule)}</li>", html)
                fever_name = site.PLAY_COPY[lang]["fever"].removesuffix(" ×2").casefold()
                for line in (copy["rushRules"][1], copy["steps"][1], copy["queueA"]):
                    self.assertIn(fever_name, line.casefold())
                fever_numbers = set(re.findall(r"\d+", copy["rushRules"][1]))
                self.assertLessEqual({"18", "6"}, fever_numbers)
                self.assertLessEqual(fever_numbers, {"18", "6", "2"})
                star_numbers = set(re.findall(r"\d+", copy["rushRules"][2]))
                self.assertLessEqual({"150", "300", "450"}, star_numbers)
                self.assertLessEqual(star_numbers, {"150", "300", "450", "1"})
                self.assertEqual(html.count("<tr><td>"), site.BATCH_ROWS)
                self.assertIn(f"<td>{site.esc(copy['wrongTap'])}</td><td>\u22122</td>", html)
                self.assertFalse(page.find("a", href=site.APP_STORE))
                self.assertNotIn("apps.apple.com", html)
                self.assertNotIn("play.google.com", html)
                home = Page(site.PUBLIC / site.route(lang).lstrip("/") / "index.html")
                self.assertEqual(len(home.find("a", href=site.route(lang, "play/"))), 1)

    def test_play_assets_and_translations(self):
        self.assertEqual(set(site.PLAY_COPY), set(site.languages.SUPPORTED))
        for lang, copy in site.PLAY_COPY.items():
            with self.subTest(lang=lang):
                self.assertEqual(set(copy), set(site.PLAY_COPY["en"]))
                page = Page(site.PUBLIC / site.route(lang, "play/").lstrip("/") / "index.html")
                for stamp in site.STAMPS:
                    self.assertEqual(len(page.find("button", **{"data-stamp": stamp})), 1)
                module, = page.find("script", type="module")
                module_path = urlsplit(module["src"]).path.lstrip("/")
                script = (site.PUBLIC / module_path).read_bytes()
                self.assertEqual(module["src"], site.asset_url(module_path.removeprefix("assets/"), script))
                rules_path = "stampost-round.mjs"
                rules = (site.PUBLIC / "assets" / rules_path).read_bytes()
                self.assertIn(f"from '{site.asset_url(rules_path, rules)}';".encode(), script)

    def test_site_links_alternates_and_cache_busting(self):
        _, ledger = site.journal_data()
        sections = (*site.SECTIONS, *site.journal_content.sections(ledger))
        for lang in site.languages.SUPPORTED:
            for section in sections:
                route = site.route(lang, section)
                with self.subTest(route=route):
                    page = Page(site.PUBLIC / route.lstrip("/") / "index.html")
                    self.assertEqual(len(page.find("link", rel="canonical", href=site.BASE + route)), 1)
                    alternates = {tag["hreflang"]: tag["href"] for tag in page.find("link", rel="alternate")}
                    self.assertEqual(alternates, {**site.alternate_urls(section), "x-default": site.BASE + site.route("en", section)})
                    self.assertTrue(page.find("a", href=site.route(lang, "privacy/")))
                    self.assertTrue(page.find("a", href=site.route(lang, "terms/")))
                    self.assertTrue(page.find("a", href=site.route(lang, "journal/")))
                    for tag, attribute in (("a", "href"), ("option", "value"), ("link", "href"), ("script", "src"), ("img", "src")):
                        for attrs in page.find(tag):
                            target = urlsplit(attrs.get(attribute, ""))
                            if not target.path.startswith("/") or target.netloc:
                                continue
                            path = site.PUBLIC / target.path.lstrip("/")
                            self.assertTrue((path / "index.html").is_file() if target.path.endswith("/") else path.is_file(), target.path)
                            if target.path.startswith("/assets/"):
                                self.assertTrue(target.query.startswith("v="), target.path)

    def test_every_language_page_has_a_favicon(self):
        icon_href = site.asset_url("design/mailbox.svg", (site.ROOT / "assets/design/mailbox.svg").read_bytes())
        icon_line = f'<link rel="icon" type="image/svg+xml" href="{icon_href}">'
        viewport = '<meta name="viewport" content="width=device-width, initial-scale=1">'
        for lang in site.languages.SUPPORTED:
            page_path = site.PUBLIC / site.route(lang).lstrip("/") / "index.html"
            with self.subTest(lang=lang):
                head = page_path.read_text(encoding="utf-8").split("</head>", 1)[0]
                self.assertIn(icon_line, head)
                self.assertEqual(head.index(icon_line), head.index(viewport) + len(viewport) + 1)
                self.assertLess(head.index(icon_line), head.index("<title>"))
                page = Page(page_path)
                icons = page.find("link", rel="icon", type="image/svg+xml")
                self.assertEqual(len(icons), 1)
                self.assertEqual(icons[0]["href"], icon_href)

    def test_every_language_page_has_a_skip_link_to_main(self):
        _, ledger = site.journal_data()
        sections = (*site.SECTIONS, *site.journal_content.sections(ledger))
        for lang in site.languages.SUPPORTED:
            for section in sections:
                route = site.route(lang, section)
                with self.subTest(route=route):
                    page_path = site.PUBLIC / route.lstrip("/") / "index.html"
                    page = Page(page_path)
                    skip_link = page.find("a", href="#main", **{"class": "skip"})
                    self.assertEqual(len(skip_link), 1)
                    self.assertEqual(len(page.find("main", id="main")), 1)
                    html = page_path.read_text(encoding="utf-8")
                    self.assertIn(
                        f'<a class="skip" href="#main">{site.esc(site.COPY[lang]["skip"])}</a>',
                        html,
                    )

    def test_layout_css(self):
        css = (site.ROOT / "assets/stampost.css").read_text(encoding="utf-8")
        rules = {
            selector.strip(): " ".join(body.split())
            for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        }
        # footer 하단 고정: body 가 세로 flex, main 이 남는 높이를 채운다
        self.assertIn("display: flex;", rules["body"])
        self.assertIn("flex-direction: column;", rules["body"])
        self.assertIn("min-height: 100dvh;", rules["body"])
        self.assertIn("flex: 1 0 auto;", rules["main"])
        # 한국어는 홈을 포함한 모든 페이지에서 낱말 단위로 줄바꿈
        self.assertIn("word-break: keep-all;", rules[":lang(ko) body"])

    def test_retired_languages_are_redirects_only(self):
        mapping = {"ru": "en", "ar": "en", "hi": "en", "zh-Hans": "zh-Hant"}
        for old, target in mapping.items():
            for section in site.SECTIONS:
                with self.subTest(lang=old, section=section):
                    page = Page(site.PUBLIC / old / section / "index.html")
                    dest = site.BASE + site.route(target, section)
                    self.assertEqual(len(page.find("meta", name="robots", content="noindex,follow")), 1)
                    self.assertEqual(len(page.find("meta", **{"http-equiv": "refresh", "content": "0; url=" + dest})), 1)
                    self.assertEqual(len(page.find("link", rel="canonical", href=dest)), 1)
                    self.assertFalse(page.find("link", rel="alternate"))

    def test_search_discovery(self):
        sitemap_file = site.PUBLIC / "sitemap.xml"
        self.assertFalse(site.redirects.sitemap_leaks(sitemap_file.read_text(), overrides=site.REDIRECT_OVERRIDES))
        tree = ET.parse(sitemap_file)
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        _, ledger = site.journal_data()
        sections = (*site.SECTIONS, *site.journal_content.sections(ledger))
        expected = [site.BASE + site.route(lang, section) for section in sections for lang in site.languages.SUPPORTED]
        self.assertCountEqual([loc.text for loc in tree.findall("s:url/s:loc", ns)], expected)
        self.assertIn(f"Sitemap: {site.BASE}/sitemap.xml", (site.PUBLIC / "robots.txt").read_text())
        self.assertEqual((site.PUBLIC / "CNAME").read_text().strip(), site.DOMAIN)
        self.assertIn(f"{site.BASE}/support/", (site.PUBLIC / "llms.txt").read_text())
        self.assertEqual(len(Page(site.PUBLIC / "404.html").find("meta", name="robots", content="noindex,follow")), 1)

    def test_localized_policy_copy(self):
        self.assertEqual(set(site.POLICIES), set(site.languages.SUPPORTED))
        self.assertEqual(set(site.JOURNAL_UI), set(site.languages.SUPPORTED))
        for lang in site.languages.SUPPORTED:
            for policy in ("privacy", "terms"):
                path = site.PUBLIC / site.route(lang, policy + "/").lstrip("/") / "index.html"
                with self.subTest(lang=lang, policy=policy):
                    page = Page(path)
                    self.assertEqual(len(page.find("html", lang=lang)), 1)
                    self.assertEqual(len(page.find("a", href="mailto:" + site.CONTACT)), 1)
                    for heading, paragraph in site.POLICIES[lang][policy]:
                        self.assertIn(f"<h2>{site.esc(heading)}</h2><p>{site.esc(paragraph)}</p>", path.read_text())
                    if lang != "en":
                        self.assertNotEqual(site.POLICIES[lang][policy], site.POLICIES["en"][policy])

    def test_journal_suppresses_unreviewed_or_incomplete_posts(self):
        slug = "review-fixture"
        today = "2026-11-26"
        editions = {
            lang: {"title": lang, "url": "/", "summary": lang, "paragraphs": [lang],
                   "copy_review": "iris", "copy_review_date": today}
            for lang in site.languages.SUPPORTED
        }
        choose = site.journal_content.next_post
        self.assertEqual(choose({slug: editions}, {}, today), slug)
        self.assertIsNone(choose({slug: editions}, {"another-post": today}, today))
        for missing in ("ko", "zh-Hant"):
            self.assertIsNone(choose({slug: {lang: ed for lang, ed in editions.items() if lang != missing}}, {}, today))
        for bad_date in ("", "2026-02-30", "2026-11-27"):
            editions["ko"]["copy_review_date"] = bad_date
            self.assertIsNone(choose({slug: editions}, {}, today))

    def test_dated_journal_renders_only_published_entries(self):
        day = "2026-11-26"
        editions = {
            lang: {"title": f"Title {lang}", "summary": f"Summary {lang}", "paragraphs": [f"Copy {lang}"],
                   "copy_review": "iris", "copy_review_date": day}
            for lang in site.languages.SUPPORTED
        }
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            for filename, slug in (("01-post.json", "dated"), ("02-post.json", "queued")):
                (directory / filename).write_text(json.dumps({"slug": slug, "editions": editions}))
            ledger = directory / site.journal_content.LEDGER
            ledger.write_text(json.dumps({"dated": day}))
            with patch.object(site.journal_content, "DIRECTORY", directory):
                files = site.expected_files()
                for lang in site.languages.SUPPORTED:
                    index = site.route(lang, "journal/").lstrip("/")
                    listing = files[index + "index.html"].decode()
                    post = files[index + "dated/index.html"].decode()
                    self.assertIn(f'<time datetime="{day}">{day}</time>', listing)
                    self.assertIn(f'<time datetime="{day}">{day}</time>', post)
                    self.assertIn(f"<h1>Title {lang}</h1>", post)
                    metadata = post.split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
                    self.assertEqual(json.loads(metadata)["@type"], "BlogPosting")
                    self.assertIn(site.route(lang, "journal/dated/"), files["sitemap.xml"].decode())
                    self.assertNotIn(index + "queued/index.html", files)
                    self.assertNotIn("queued/", listing)
                ledger.write_text(json.dumps({"dated": day, "queued": day}))
                with self.assertRaisesRegex(ValueError, "one entry per calendar day"):
                    site.expected_files()

    def test_journal_output_matches_the_publication_ledger(self):
        posts, ledger = site.journal_data()
        sections = site.journal_content.sections(ledger)
        self.assertEqual(set(sections), {f"journal/{slug}/" for slug in ledger})
        published = set(ledger)  # journal_data() 는 발행 기록의 모든 글이 소스에 있음을 이미 확인한다

        # ① 발행 기록에 없는 글의 slug·제목은 public/ 어디에도 없다
        withheld = {slug: editions for slug, editions in posts.items() if slug not in ledger}
        for slug, editions in withheld.items():
            needles = {slug, *(edition["title"] for edition in editions.values())}
            for path in sorted(path for path in site.PUBLIC.rglob("*") if path.is_file()):
                text = path.read_text(encoding="utf-8", errors="ignore")
                with self.subTest(slug=slug, file=path.relative_to(site.PUBLIC).as_posix()):
                    for needle in needles:
                        self.assertNotIn(needle, text)
                    self.assertNotIn(site.route("en", f"journal/{slug}/"), text)

        # ② 발행 기록에 있는 글은 지원 언어마다 글 페이지와 저널 목록 항목이 있다
        sitemap = (site.PUBLIC / "sitemap.xml").read_text(encoding="utf-8")
        for slug in published:
            post = sections[f"journal/{slug}/"][1]
            for lang in site.languages.SUPPORTED:
                with self.subTest(slug=slug, lang=lang):
                    page = site.PUBLIC / site.route(lang, f"journal/{slug}/").lstrip("/") / "index.html"
                    self.assertTrue(page.is_file(), page)
                    post_html = page.read_text(encoding="utf-8")
                    self.assertIn(f"<h1>{site.esc(posts[slug][lang]['title'])}</h1>", post_html)
                    self.assertIn(f'<time datetime="{post}">{post}</time>', post_html)
                    listing = (site.PUBLIC / site.route(lang, "journal/").lstrip("/") / "index.html").read_text(encoding="utf-8")
                    self.assertIn(f'href="{site.route(lang, f"journal/{slug}/")}"', listing)
                    self.assertIn(site.esc(posts[slug][lang]["title"]), listing)
                    self.assertIn(site.route(lang, f"journal/{slug}/"), sitemap)

    def test_next_post_returns_the_next_reviewed_post_not_yet_published(self):
        posts, ledger = site.journal_data()
        choose = site.journal_content.next_post
        # 발행 기록이 모든 글을 덮으면 다음 날에도 내보낼 글이 없다
        complete = {slug: posts[slug] for slug in posts}
        self.assertIsNone(choose(posts, {slug: "2026-11-26" for slug in complete}, "2026-12-31"))
        # 아직 안 나간 검수 완료 글이 있으면 그 다음 날짜에 그 중 하나를 돌려준다 (같은 날 재발행은 막는다)
        day = "2099-01-01"
        pending = {
            slug for slug in set(posts) - set(ledger)
            if not site.journal_content.review_problems(posts[slug], day)
        }
        if pending:
            slug = choose(posts, ledger, day)
            self.assertIn(slug, pending)
            self.assertEqual(choose(posts, {**ledger, slug: day}, day), None)
