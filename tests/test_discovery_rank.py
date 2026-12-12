import unittest

from vka_core.discovery_rank import rank


def result(url, title="星海", content="星海游戏", **flags):
    return dict(url="https://" + url, title=title, content=content, **flags)


class DiscoveryRankTests(unittest.TestCase):
    def test_intent_and_contract(self):
        rows = [
            result("blog.example", "星海官方公告"),
            result("game.example/news/1", content="星海开发团队发布官方公告"),
            result("tieba.baidu.com/p/1", content="星海玩了三天", private="hidden"),
        ]
        for intent, first in [
            ("experience", "community"),
            ("facts", "official"),
            ("general", "other"),
        ]:
            items = rank("星海玩家体验", intent, "zh", rows)
            self.assertEqual(items[0]["kind"], first)
            for item in items:
                self.assertEqual(
                    set(item), {"title", "url", "excerpt", "status", "reasons", "kind"}
                )
                self.assertEqual(item["status"], "keep")
                self.assertTrue(item["reasons"])
                self.assertTrue(all(isinstance(r, str) for r in item["reasons"]))

    def test_topic_and_language(self):
        rows = [
            result("a.test", "Craft", "星海玩家体验"),
            result("b.test", "RAFT", "A survival game"),
            result("c.test", "Raft", "玩家体验"),
        ]
        for lang, hosts in [("zh", "c"), ("en", "b"), ("auto", "bc")]:
            items = rank("Raft 玩家体验", "experience", lang, rows)
            self.assertEqual(
                [i["url"] for i in items if i["status"] == "keep"],
                [f"https://{host}.test" for host in hosts],
            )
            self.assertEqual(items[-1]["status"], "review")

    def test_ad_discussion_and_soft_ads(self):
        rows = [
            result("a.test", sponsored=True),
            result("b.test", ad=1),
            result("c.test", content="个人体验分享，使用优惠码立减"),
            result("d.test", content="星海广告太多，如何关闭广告？", ad="false"),
            result("e.test", "星海广告讨论", "天天弹出“立即购买”，这算软广吗？"),
            result("f.test", "其他游戏", "无关"),
        ]
        items = rank("星海", "general", "zh", rows)
        self.assertEqual([i["status"] for i in items], ["keep"] * 2 + ["review"] + ["ad"] * 3)
        self.assertEqual(items[0]["url"], "https://d.test")

    def test_duplicates_preserve_ad_and_distinct_ids(self):
        rows = [
            result("A.test:443/p/?id=1&utm_source=x#abc"),
            result("a.test/p?id=1", sponsored=True),
            result("a.test/p?id=2"),
        ]
        for batch in (rows, rows[::-1]):
            items = rank("星海", "facts", "auto", batch)
            self.assertEqual([i["status"] for i in items], ["keep", "ad"])
            self.assertTrue(items[0]["url"].endswith("id=2"))

    def test_skip_invalid_urls(self):
        self.assertEqual(
            rank(
                "星海",
                "general",
                "auto",
                [{}, {"url": "javascript:alert(1)"}, {"url": "https://["}],
            ),
            [],
        )


def test_paid_traffic_and_syndication():
    content = "星海时装玩家评测，实际游戏画面和商城宣传图有色差。" * 3
    rows = [
        result("ads.example/post?utm_medium=cpc", content=content),
        result("blog.example/news", content=content),
        result("tieba.baidu.com/p/1", content=content),
    ]
    items = rank("星海", "experience", "zh", rows)
    assert [(x["status"], x["kind"]) for x in items] == [
        ("keep", "community"),
        ("review", "other"),
        ("ad", "other"),
    ]
    assert "转载" in items[1]["reasons"][0]
